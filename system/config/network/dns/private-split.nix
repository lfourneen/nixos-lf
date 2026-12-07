{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;
  suffixes = lib.attrNames p.privateSplitDns;
  port = m.ports.privateSplitDns;
  python = pkgs.python3.withPackages (packages: [ packages.dnspython ]);
  settings = pkgs.writeText "private-split-dns.json" (builtins.toJSON {
    inherit port;
    scopes = p.privateSplitDns;
    wireless = m.wireless.name;
    proxy_only = p.proxyOnly;
    core_uid = m.uids.mihomoCore;
  });
  gateway = "127.0.0.1";
  validSuffix = name: builtins.stringLength name <= 253
    && builtins.match "[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+" name != null
    && name != "ts.net" && !lib.hasSuffix ".ts.net" name;

in
{
  config = lib.mkIf (suffixes != [ ]) {
    assertions = [{
      assertion = lib.length suffixes <= 64 && lib.all validSuffix suffixes;
      message = "Private split DNS needs up to 64 lowercase, multi-label suffixes outside MagicDNS.";
    } {
      assertion = config.my.hardening.directEgress.privateRoutes
        && lib.all (scope: lib.elem scope.profileUuid p.splitDnsProfileUuids && scope.resolver != m.magicDns)
          (lib.attrValues p.privateSplitDns)
        && port >= 1024;
      message = "Private split DNS needs an approved Wi-Fi profile, a distinct private resolver and an unprivileged gateway port.";
    }];

    # A permanent forwarding rule owns the suffix before a lease exists. The
    # gateway refuses unavailable names locally and never falls back.
    services.dnsmasq.settings.server = map (suffix: "/${suffix}/${gateway}#${toString port}") suffixes;
    services.unbound.settings = {
      server = {
        do-not-query-localhost = false;
        domain-insecure = suffixes;
        private-domain = suffixes;
        local-zone = map (suffix: ''"${suffix}." transparent'') suffixes;
      };
      # Unbound can initiate a second query when a public name is a CNAME.
      # Keep those lookups on the scoped gateway as well.
      forward-zone = map (suffix: {
        name = "${suffix}.";
        forward-addr = "${gateway}@${toString port}";
        forward-first = false;
        forward-no-cache = true;
        forward-tcp-upstream = true;
      }) suffixes;
    };

    systemd.services.dns-private-split = {
      description = "Lease-gated resolver for declared private DNS suffixes";
      wantedBy = [ "nftables.service" ];
      after = [ "nftables.service" ];
      requires = [ "nftables.service" ];
      serviceConfig = {
        ExecStart = "${python}/bin/python3 -I ${./private_split.py} ${settings}";
        User = "dnsmasq";
        Group = if p.managedCoreEnabled then "mihomo-core" else "dnsmasq";
        RuntimeDirectory = "dns-private-split";
        RuntimeDirectoryMode = "0750";
        UMask = "0077";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
        MemoryMax = "96M";
        TasksMax = 48;
        Restart = "on-failure";
        RestartSec = 2;
      };
    };
  };
}
