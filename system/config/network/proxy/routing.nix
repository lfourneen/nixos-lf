{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;
  python = pkgs.python3.withPackages (packages: [ packages.pyyaml ]);
  remoteDns = map (url: url + "#lf-remote") p.proxyOnlyDnsUpstreams;

  strictPolicy = p.managedProfile // {
    lf-private-targets = p.managedProfile.lf-private-targets // {
      proxy-only = true;
      single-egress = true;
      local-target-cidrs = [ ];
      allowed-domains = [ ];
      remote-target-grants = [ ];
      allow-dynamic-remote-grants = false;
      magic-dns-suffix-file = "";
    };

    lf-dns-transport = p.managedDnsTransport // {
      dns = p.managedDnsTransport.dns // {
        nameserver = remoteDns;
        nameserver-policy = { };
        proxy-server-nameserver = remoteDns;
        proxy-server-nameserver-policy = { };
        default-nameserver = remoteDns;
      };
      # Runtime proxy-only keeps every DNS role on the fixed remote leaf.
      validation-nameserver = [ ];
    };
    "dns.nameserver-policy" = { };
  } // lib.optionalAttrs (p.ipTunnel != null) { lf-ip-tunnel = p.ipTunnelPolicy; };

  policies = {
    rules = pkgs.writeText "routing-rules-policy.json" (builtins.toJSON p.managedProfile);
    proxy-only = pkgs.writeText "routing-proxy-only-policy.json" (builtins.toJSON strictPolicy);
  };

  auditSettings = mode: pkgs.writeText "routing-${mode}-audit.json" (builtins.toJSON {
    strict_semantics = true;
    insecure_exceptions = p.insecureProxyExceptions;
    subscription_trust = p.subscriptionTrust;
    sensitive_domains = p.sensitiveDomains;
    allowed_hosts = p.subscriptionAuditAllowedHosts;
    allowed_server_cidrs = p.subscriptionAuditServerCidrs;
    protected_routes = if mode == "proxy-only"
      then lib.mapAttrs (_: _: "proxy") p.subscriptionAuditProtectedRoutes
      else p.subscriptionAuditProtectedRoutes;
  });

  artifacts = lib.genAttrs [ "rules" "proxy-only" ] (mode: pkgs.linkFarm "routing-${mode}" [
    { name = "policy.json"; path = policies.${mode}; }
    { name = "health.json"; path = p.routingHealthSettings.${mode}; }
    { name = "audit.json"; path = auditSettings mode; }
  ]);

  # Require LKL at load time so the reference compiler always uses its own kernel.
  referenceNft = pkgs.runCommand "routing-reference-nft" { nativeBuildInputs = [ pkgs.patchelf ]; } ''
    install -Dm755 ${pkgs.nftables}/bin/nft "$out/bin/nft"
    patchelf --add-needed ${pkgs.lklWithFirewall.lib}/lib/liblkl-hijack.so "$out/bin/nft"
  '';

  settings = pkgs.writeText "proxy-routing.json" (builtins.toJSON (if p.runtimeRouting then {
    state = "/run/proxy-mode";
    runtime = "/run/mihomo-core";
    inherit policies artifacts;
    enabled = p.runtimeRouting;
    stage_settings = config.my.proxy.stageSettings;
    source_settings = p.sourceSettings;
    stage_tool = ../../../programs/mihomo/service/mihomo-stage.py;
    authorization_tool = ./authorization.py;
    source_tool = ../../../programs/mihomo/service/source_broker.py;
    rules_tool = ../firewall/rules.py;
    state_tool = ./state.py;
    nft = "${pkgs.nftables}/bin/nft";
    reference_nft = "${referenceNft}/bin/nft";
    topology = p.coreTopology;
    source_recovery_connmark = p.firewallMarks.sourceRecoveryConnmark;
    exit_probe_connmark = p.firewallMarks.exitProbeConnmark;
    exit_probe = {
      tool = ./exit_probe.py;
      core = lib.getExe p.managedCore;
      uid = m.uids.mihomoExitProbe;
      gid = config.users.groups.mihomo-exit-probe.gid;
    };
    core_link_connmark_bit = p.coreLinkConnmarkBit;
    interface = p.tunDev;
    uplinks = [ m.wired.name m.wireless.name ];
    guests = map (name: { interface = name; sources = config.my.hardening.guestNetworks.${name}.sourceCidrs; }) p.transparentGuestInterfaces;
    guest_interfaces = p.guestInterfaces;
    source_uid = m.uids.mihomoFetch;
    dhcp_uid = m.uids.dhcpcd;
    dnsmasq_uid = config.users.users.dnsmasq.uid;
    real_dns_port = m.ports.coreRealDns;
    infrastructure_dns_port = m.ports.coreInfrastructureDns;
    infrastructure_validator_port = m.ports.unboundInfrastructure;
    validator_port = m.ports.unbound;
    ipv6 = config.networking.enableIPv6;
    observer = p.coreTopology.observer;
    ip_tunnel = p.ipTunnelSettings;
    ip_tunnel_cleanup = {
      module = ./ip_tunnel.py;
      rpdbModule = ./rpdb.py;
      ip = "${pkgs.iproute2}/bin/ip";
      ownership = "/run/proxy-mode/ip-tunnel-owner.json";
    };
    fake = p.fakeIpNet;
    nat64 = p.nat64Prefixes;
    icmp_excluded = import ../lib/private-addresses.nix { inherit config lib; };
  } else { enabled = false; }));

  command = pkgs.writeShellScript "proxy-routing" ''
    exec ${python}/bin/python3 -I ${./routing.py} ${settings} "$@"
  '';

in
{
  options.my.proxy = {
    runtimeRouting = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Enable root-controlled rules/proxy-only transactions with registered sources, local DNSSEC and kernel authorization expiry.";
    };

    proxyOnlyDnsUpstreams = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      default = [ "https://1.1.1.1/dns-query" "https://8.8.8.8/dns-query" ];
      description = "Literal-address authenticated DoH endpoints for proxy-only application and infrastructure DNS. Transport always uses the managed remote group.";
    };

    activeManagedPolicy = lib.mkOption { type = lib.types.str; internal = true; };
    routingCommand = lib.mkOption { type = lib.types.path; internal = true; };
    routingSettings = lib.mkOption { type = lib.types.path; internal = true; };
    routingPolicies = lib.mkOption { type = lib.types.attrsOf lib.types.path; internal = true; };
    routingPolicyValues = lib.mkOption { type = lib.types.attrs; internal = true; };
    routingHealthSettings = lib.mkOption { type = lib.types.attrsOf lib.types.path; internal = true; };
    sourceSettings = lib.mkOption { type = lib.types.path; internal = true; };
  };

  config = {
    users.groups.mihomo-exit-probe = lib.mkIf p.runtimeRouting { gid = m.uids.mihomoExitProbe; };
    users.users.mihomo-exit-probe = lib.mkIf p.runtimeRouting {
      uid = m.uids.mihomoExitProbe;
      isSystemUser = true;
      group = "mihomo-exit-probe";
    };

    my.proxy.activeManagedPolicy = if p.runtimeRouting then "/run/proxy-mode/routing-active/policy.json"
      else toString (pkgs.writeText "mihomo-managed-policy.json" (builtins.toJSON p.managedProfile));
    my.proxy.routingCommand = command;
    my.proxy.routingSettings = settings;
    my.proxy.routingPolicies = policies;
    my.proxy.routingPolicyValues = { rules = p.managedProfile; proxy-only = strictPolicy; };

    assertions = lib.optionals p.runtimeRouting [
      {
        assertion = p.controlledSources && p.localDnssec && p.coreNetns && p.tunMode
          && p.dnsEncryption == "strict" && !p.proxyOnly && p.authorizationLeaseSeconds != null
          && lib.all (url: builtins.match "https://([[][0-9a-fA-F:]+[]]|[0-9.]+)(:[0-9]+)?/[^#[:space:]]*" url != null) p.proxyOnlyDnsUpstreams;
        message = "Runtime routing requires controlled sources, local DNSSEC, strict encrypted DNS, isolated TUN, kernel leases and proxyOnly=false for the rules boot default.";
      }
      {
        assertion = m.uids.mihomoExitProbe > 0
          && lib.count (u: u.uid == m.uids.mihomoExitProbe) (lib.attrValues config.users.users) == 1;
        message = "The fixed-exit probe requires a dedicated unprivileged UID.";
      }
    ];

    systemd.services.proxy-real-dns = lib.mkIf p.runtimeRouting {
      description = "Separate application and infrastructure real-address DNS gateways";
      wantedBy = [ "multi-user.target" ];
      after = [ "proxy-mode.service" ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 -I ${../dns/real_proxy.py} ${settings}";
        User = "socket-guest-dns";
        Group = "socket-guest-dns";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
        MemoryMax = "128M";
        TasksMax = 48;
        Restart = "on-failure";
        RestartSec = 2;
      };
    };

    systemd.services.mihomo-real-dns = lib.mkIf p.runtimeRouting {
      description = "Fixed local DNSSEC validator bridge in the core namespace";
      requires = [ "mihomo-core-network.service" ];
      after = [ "mihomo-core-network.service" ];
      bindsTo = [ "mihomo-core-network.service" ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 -I ${../dns/real_proxy.py} ${settings} --backend";
        NetworkNamespacePath = p.coreTopology.namespacePath;
        Group = "socket-guest-dns";
        RuntimeDirectory = "mihomo-real-dns";
        RuntimeDirectoryMode = "0750";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" ];
        MemoryMax = "128M";
        TasksMax = 32;
        Restart = "on-failure";
        RestartSec = 2;
      };
    };

    systemd.services.mihomo.requires = lib.mkIf p.runtimeRouting [ "mihomo-real-dns.service" ];
    systemd.services.mihomo.after = lib.mkIf p.runtimeRouting [ "mihomo-real-dns.service" ];
  };
}
