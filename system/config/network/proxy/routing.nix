{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;
  python = pkgs.python3.withPackages (packages: [ packages.pyyaml packages.maxminddb ]);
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

  chainPolicy = strict: let
    base = if strict then strictPolicy else p.managedProfile;
    transport = strictPolicy.lf-dns-transport;
  in builtins.removeAttrs base [ "lf-ip-tunnel" ] // {
    lf-private-targets = strictPolicy.lf-private-targets // {
      chain = true;
      proxy-only = strict;
      single-egress = false;
      wireguard-relay = null;
      strict-inlets = [ "lf-strict" "lf-identity" ];
      identity-dnssec = "127.0.0.1:${toString m.ports.identityValidator}";
      validator-ports = base.lf-private-targets.validator-ports ++ [ m.ports.identityValidator m.ports.identityTransport ];
    };
    listeners = base.listeners ++ lib.optional p.strictBrowser {
      name = "lf-identity"; type = "mixed"; listen = "127.0.0.1";
      port = m.ports.mihomoIdentity; udp = false;
    };
    lf-dns-transport = transport // {
      identity-listen = "127.0.0.1:${toString m.ports.identityTransport}";
      dns = transport.dns // lib.optionalAttrs (!strict) {
        inherit (p.managedDnsTransport.dns) nameserver-policy;
      };
    };
    "profile.store-selected" = false;
  };
  policyValues = {
    rules = p.managedProfile;
    proxy-only = strictPolicy;
    chain-rules = chainPolicy false;
    chain-proxy-only = chainPolicy true;
  };
  policies = lib.mapAttrs (name: value:
    pkgs.writeText "routing-${name}-policy.json" (builtins.toJSON value)) policyValues;

  auditSettings = mode: pkgs.writeText "routing-${mode}-audit.json" (builtins.toJSON {
    strict_semantics = true;
    subscription_trust = p.subscriptionTrust;
    sensitive_domains = p.sensitiveDomains;
    allowed_hosts = p.subscriptionAuditAllowedHosts;
    allowed_server_cidrs = p.subscriptionAuditServerCidrs;
    protected_routes = if mode == "proxy-only"
      then lib.mapAttrs (_: _: "proxy") p.subscriptionAuditProtectedRoutes
      else p.subscriptionAuditProtectedRoutes;
  });

  artifacts = lib.genAttrs (lib.attrNames policies) (mode: pkgs.linkFarm "routing-${mode}" [
    { name = "policy.json"; path = policies.${mode}; }
    { name = "health.json"; path = p.routingHealthSettings.${mode}; }
    { name = "audit.json"; path = auditSettings (lib.removePrefix "chain-" mode); }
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
    isolation_backend = p.isolationBackend;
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
    chain = {
      tool = ./chain.py;
      network = if p.microvmEnabled then p.coreNetworkSettings else null;
      watch = ./chain_watch.py;
      city_db = pkgs.dbip-city-lite.mmdb;
      resolvers = p.proxyOnlyDnsUpstreams;
      nsenter = "${pkgs.util-linux}/bin/nsenter";
      unshare = "${pkgs.util-linux}/bin/unshare";
      runtime = "/run/proxy-mode/chain-entry";
      uid = m.uids.mihomoEntry;
      core_uid = m.uids.mihomoCore;
      mark = m.mihomoMark;
      ip = "${pkgs.iproute2}/bin/ip";
    };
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
    users.groups.mihomo-entry = lib.mkIf p.runtimeRouting { gid = m.uids.mihomoEntry; };
    users.users.mihomo-entry = lib.mkIf p.runtimeRouting {
      uid = m.uids.mihomoEntry;
      isSystemUser = true;
      group = "mihomo-entry";
    };

    # Only the authenticated broker can ask this worker to enter a namespace.
    # No namespace capability is added to the desktop-facing service.
    systemd.sockets.mihomo-chain-measure = lib.mkIf p.runtimeRouting {
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/mihomo-chain-measure.sock";
        SocketMode = "0600";
        Accept = true;
        RemoveOnStop = true;
        MaxConnections = 2;
      };
    };
    systemd.services."mihomo-chain-measure@" = lib.mkIf p.runtimeRouting {
      description = "Measure one reviewed Mihomo path";
      serviceConfig = {
        ExecStart = "${command} probe-chain";
        StandardInput = "socket";
        StandardOutput = "socket";
        StandardError = "journal";
        UMask = "0077";
        RuntimeMaxSec = "38s";
        LimitCORE = 0;
        TasksMax = 96;
        MemoryMax = "512M";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ReadWritePaths = [ p.sourceRoot "/run/proxy-mode" ];
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
        CapabilityBoundingSet = [
          "CAP_SYS_ADMIN" "CAP_NET_ADMIN" "CAP_DAC_OVERRIDE" "CAP_SETUID" "CAP_SETGID"
        ];
      };
    };
    systemd.services.mihomo-chain-watch = lib.mkIf p.runtimeRouting {
      description = "Compare approved chain hops before automatic recovery";
      after = [ "proxy-mode.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        ExecStart = "${command} chain-watch ${p.controlCommand}";
        StandardOutput = "journal";
        SyslogIdentifier = "mihomo-chain-watch";
        Restart = "on-failure";
        RestartSec = 5;
        LimitCORE = 0;
        UMask = "0077";
        NoNewPrivileges = true;
        ProtectHome = true;
        PrivateTmp = true;
        TimeoutStopSec = 8;
      };
    };

    systemd.services.mihomo-entry-network = lib.mkIf p.runtimeRouting {
      description = "Private TCP link and dedicated physical uplink for the chain entry";
      after = [ "mihomo-core-network.service" ];
      bindsTo = [ "mihomo-core-network.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${command} entry-up";
        ExecStopPost = "${command} entry-down";
      };
    };
    systemd.services.mihomo-entry = lib.mkIf p.runtimeRouting {
      description = "Mihomo fixed-target TCP entry";
      after = [ "mihomo-entry-network.service" ];
      bindsTo = [ "mihomo-entry-network.service" ];
      before = [ "mihomo.service" ];
      environment.SKIP_SYSTEM_IPV6_CHECK = "1";
      serviceConfig = {
        Type = "exec";
        NetworkNamespacePath = "/run/netns/lf-mihomo-entry";
        User = "mihomo-entry";
        Slice = "untrusted.slice";
        Group = "mihomo-entry";
        RuntimeDirectory = "mihomo-entry-cache";
        RuntimeDirectoryMode = "0700";
        UMask = "0077";
        SupplementaryGroups = lib.optional p.microvmEnabled "kvm";
        DevicePolicy = lib.mkIf p.microvmEnabled "closed";
        DeviceAllow = lib.mkIf p.microvmEnabled [ "/dev/kvm rw" ];
        LimitCORE = 0;
        ExecStart = if p.microvmEnabled then "${p.microvmLauncher} entry"
          else "${lib.getExe p.managedCore} -d /run/mihomo-entry-cache -f /run/proxy-mode/chain-entry/mihomo.yaml";
        ExecStartPost = "${command} entry-ready";
        TimeoutStartSec = "12s";
        TimeoutStopSec = "5s";
        StandardOutput = "null";
        StandardError = "null";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectProc = "invisible";
        PrivateTmp = true;
        PrivateDevices = !p.microvmEnabled;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
        MemoryMax = if p.microvmEnabled then "768M" else "256M";
        TasksMax = 64;
      };
    };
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
    my.proxy.routingPolicyValues = policyValues;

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
