{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;
  python = pkgs.python3.withPackages (p: [ p.pyyaml p.dnspython ]);
  inherit (p) stageSettings;
  refreshCommand = "${pkgs.python3}/bin/python3 ${./source_refresh.py}";

  rendererSettings = {
    forced_domains = p.tunProbeNames ++ lib.filter (name: builtins.match "[0-9.]+" name == null) (map (url:
      builtins.head (builtins.match "https?://([^/:]+).*" url)) (p.nodeProbeUrls ++ [ p.delayTestUrl ]));
    probe_domains = p.probeDomains;
    remote_only_catchall = p.remoteOnlyCatchAll;
  };

  recoveryDns = pkgs.writeText "clash-source-recovery-dns.conf" ''
    server:
      interface: 127.0.0.1@${toString m.ports.sourceRecoveryDns}
      username: ""
      chroot: ""
      directory: /var/lib/clash-source-recovery-dns
      pidfile: ""
      use-syslog: no
      auto-trust-anchor-file: /var/lib/clash-source-recovery-dns/root.key
      tls-cert-bundle: "${config.security.pki.caBundle}"
      ignore-cd-flag: yes
      harden-dnssec-stripped: yes
      do-ip6: ${if config.networking.enableIPv6 then "yes" else "no"}
      num-queries-per-thread: 16
      outgoing-range: 32
      msg-cache-size: 2m
      rrset-cache-size: 4m
      ${lib.concatMapStrings (directive:
        lib.concatMapStrings (value: "${directive}: ${value}\n")
          (config.services.unbound.settings.server.${directive} or [ ]))
        [ "local-zone" "local-data" ]}
    forward-zone:
      name: "."
      forward-first: no
      forward-tls-upstream: yes
      ${lib.concatMapStrings (endpoint:
        "forward-addr: ${endpoint.address}@${toString m.ports.dot}#${endpoint.authName}\n") m.dotEndpoints}
  '';

  settings = pkgs.writeText "mihomo-source-settings.json" (builtins.toJSON (rendererSettings // {
    root = p.sourceRoot;
    inherit stageSettings;
    policy = p.activeManagedPolicy;
    routing_state = if p.runtimeRouting then "/run/proxy-mode/routing.json" else null;
    insecure_sources = "/run/secrets/insecure_sources";
    python = "${python}/bin/python3";
    worker = ./source_worker.py;
    broker = ./source_broker.py;
    review = ./source_review.py;
    manual_refresh = ./source_refresh.py;
    launcher = p.coreLauncher;
    setpriv = "${pkgs.util-linux}/bin/setpriv";
    systemctl = "${pkgs.systemd}/bin/systemctl";
    desktop_uid = config.users.users.${config.my.machine.desktopUser}.uid;
    ca = config.security.pki.caBundle;
    resolver = { address = "127.0.0.1"; port = config.my.machine.ports.socketGuestDns; };
    recovery = if p.runtimeRouting then {
      module = ./source_recovery.py;
      nft = "${pkgs.nftables}/bin/nft";
      ip = "${pkgs.iproute2}/bin/ip";
      systemctl = "${pkgs.systemd}/bin/systemctl";
      uid = m.uids.clashFetch;
      dns_uid = m.uids.clashRecoveryDns;
      ipv6 = config.networking.enableIPv6;
      uplinks = [ m.wired.name m.wireless.name ];
      dot_port = m.ports.dot;
      dot_addresses = map (endpoint: endpoint.address) m.dotEndpoints;
      resolver = {
        address = "127.0.0.1";
        port = m.ports.sourceRecoveryDns;
        blocked = p.blockedDomains;
        exceptions = p.blockedDomainExceptions;
        blocked_file = p.dnsBlocklistFile;
      };
    } else null;
    assets = {
      "GeoIP.dat" = "${pkgs.v2ray-geoip}/share/v2ray/geoip.dat";
      "GeoSite.dat" = "${pkgs.v2ray-domain-list-community}/share/v2ray/geosite.dat";
    };
  }));

  command = pkgs.writeShellScriptBin "mihomo-source-admin" ''
    export LF_MANAGED_PROXY_POLICY=${lib.escapeShellArg p.activeManagedPolicy}
    exec ${python}/bin/python3 -I ${./source_broker.py} ${settings} "$@"
  '';

  downloadService = request: {
    description = "Fetch registered subscription and immutable provider generation";
    after = [ "mihomo-source-migration.service" "proxy-mode.service" "network-online.target" "socket-guest-dns.service" ];
    requires = [ "mihomo-source-migration.service" ];
    wants = [ "network-online.target" "socket-guest-dns.service" ];
    environment.LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${command}/bin/mihomo-source-admin automatic${lib.optionalString request " --request"}";
      UMask = "0077";
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ReadWritePaths = [ p.sourceRoot "/run/proxy-mode" ];

      # The download worker drops all capabilities and supplementary groups.
      SupplementaryGroups = [ "clash-core" ];
      CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" ];
      RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" ];
      TimeoutStartSec = "210s";
      MemoryMax = "768M";
      TasksMax = 32;
    };
  };

  sourceGuardService = description: action: {
    inherit description;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${config.my.proxy.modeScript} ${action}";
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      ReadWritePaths = [ "/run/proxy-mode" "/run/netsec" ];
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      TimeoutStartSec = "20s";
    };
  };

in
{
  options.my.proxy = {
    sourceRoot = lib.mkOption { type = lib.types.str; default = "/var/lib/mihomo-source"; internal = true; };
    sourceRendererSettings = lib.mkOption { type = lib.types.attrs; internal = true; };
    sourceCommand = lib.mkOption { type = lib.types.path; internal = true; };
  };
  config = lib.mkMerge [ {
    my.proxy.sourceSettings = settings;
    my.proxy.sourceRendererSettings = rendererSettings;
    my.proxy.sourceCommand = "${command}/bin/mihomo-source-admin";
  } (lib.mkIf p.controlledSources {
    users.groups.clash-fetch = {};
    users.users.clash-fetch = {
      isSystemUser = true;
      group = "clash-fetch";
      uid = config.my.machine.uids.clashFetch;
    };

    users.groups.clash-recovery-dns = lib.mkIf p.runtimeRouting {};
    users.users.clash-recovery-dns = lib.mkIf p.runtimeRouting {
      isSystemUser = true;
      group = "clash-recovery-dns";
      uid = m.uids.clashRecoveryDns;
    };

    assertions = [{
      assertion = config.my.machine.uids.clashFetch > 0
        && lib.count (u: u.uid == config.my.machine.uids.clashFetch) (lib.attrValues config.users.users) == 1;
      message = "Controlled source downloads require a dedicated fixed clash-fetch UID.";
    }] ++ lib.optional p.runtimeRouting {
      assertion = m.uids.clashRecoveryDns > 0 && m.ports.dot != 443
        && lib.count (u: u.uid == m.uids.clashRecoveryDns) (lib.attrValues config.users.users) == 1;
      message = "Source recovery needs a dedicated resolver UID and a DoT port distinct from HTTPS.";
    };

    environment.systemPackages = [ command (pkgs.writeShellScriptBin "mihomo-diff" ''
      export LF_MANAGED_PROXY_POLICY=${lib.escapeShellArg p.activeManagedPolicy}
      exec ${python}/bin/python3 -I ${./source_review.py} ${settings} "$@"
    '') ];

    systemd.tmpfiles.rules = [ "d ${p.sourceRoot} 0700 root root -" ];
    systemd.services.mihomo-source-migration = {
      description = "Copy and validate the local source registry for Mihomo";
      wantedBy = [ "multi-user.target" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      before = [ p.coreUnit ];
      unitConfig.RequiresMountsFor = [ p.sourceRoot "/var/lib/clash-source" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${p.sourceCommand} migrate-store /var/lib/clash-source";
        UMask = "0077";
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        PrivateTmp = true;
        ReadWritePaths = [ p.sourceRoot ];
        RestrictAddressFamilies = [ "AF_UNIX" ];
        TimeoutStartSec = "180s";
      };
    };

    systemd.services.clash-source-recovery-dns = lib.mkIf p.runtimeRouting {
      description = "DNSSEC validator for registered source recovery";
      after = [ "nftables.service" ];
      preStart = ''
        if [ ! -s /var/lib/clash-source-recovery-dns/root.key ]; then
          ${pkgs.coreutils}/bin/install -m 0600 ${pkgs.dns-root-data}/root.key /var/lib/clash-source-recovery-dns/root.key
        fi
        ${config.services.unbound.package}/bin/unbound-checkconf ${recoveryDns}
      '';
      serviceConfig = {
        Type = "notify";
        ExecStart = "${config.services.unbound.package}/bin/unbound -d -c ${recoveryDns}";
        User = "clash-recovery-dns";
        Group = "clash-recovery-dns";
        StateDirectory = "clash-source-recovery-dns";
        StateDirectoryMode = "0700";
        RuntimeMaxSec = 60;
        CapabilityBoundingSet = "";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK" ];
        MemoryMax = "128M";
        TasksMax = 8;
      };
    };

    systemd.services.clash-source-recovery-revoke = lib.mkIf p.runtimeRouting {
      description = "Revoke source recovery leases on uplink changes";
      unitConfig.ConditionPathExists = "/run/proxy-mode/source-recovery";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.python3}/bin/python3 -I ${./source_recovery.py} ${settings}";
        TimeoutStartSec = 10;
        Restart = "on-failure";
        RestartSec = 1;
        NoNewPrivileges = true;
        CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
        ProtectSystem = "strict";
        ProtectHome = true;
        ReadWritePaths = [ "/run/proxy-mode" ];
        RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      };
    };

    # Keep network policy capabilities outside the download/parser service.
    # The caller holds operator.lock and waits for this fixed C transaction
    # before it can stop the currently authorized core.
    systemd.services.clash-source-guard =
      sourceGuardService "Revoke B before activating a checked source" "--request-proxy";
    systemd.services.clash-source-revoke =
      sourceGuardService "Revoke B and the active snapshot authority" "--revoke-source";

    systemd.services.clash-source-refresh = downloadService true;
    systemd.services.clash-source-download = downloadService false;

    systemd.paths.clash-source-download = {
      wantedBy = [ "multi-user.target" ];
      pathConfig.PathExists = "/run/proxy-mode/source-refresh-ready";
    };
    systemd.paths.clash-source-apply = {
      wantedBy = [ "multi-user.target" ];
      pathConfig.PathExists = "/run/proxy-mode/source-apply.json";
    };

    systemd.services.clash-source-apply = {
      description = "Apply a downloaded subscription generation";
      environment.LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
      after = [ "mihomo-source-migration.service" ];
      requires = [ "mihomo-source-migration.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${refreshCommand} apply ${stageSettings} ${p.coreLauncher} clash-source-guard.service /run/clash-source-check";
        UMask = "0077";
        RuntimeDirectory = "clash-source-check";
        RuntimeDirectoryMode = "0755";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ReadWritePaths = [
          p.sourceRoot
          "/run/proxy-mode"
        ];

        SupplementaryGroups = [ "clash-core" ];
        CapabilityBoundingSet = [ "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" ];
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK" ];
        TimeoutStartSec = "infinity";
        MemoryMax = "768M";
        TasksMax = 32;
      };
    };

    systemd.services.clash-source-request = {
      description = "Queue a subscription refresh";
      after = [ "proxy-mode.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${refreshCommand} request ${stageSettings}";
        UMask = "0077";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ReadWritePaths = [ "/run/proxy-mode" ];
        RestrictAddressFamilies = [ "AF_UNIX" ];
      };
    };

    systemd.services.clash-source-refresh-due = {
      description = "Queue a scheduled refresh for the selected registered source";
      after = [ "mihomo-source-migration.service" "proxy-mode.service" ];
      requires = [ "mihomo-source-migration.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${command}/bin/mihomo-source-admin refresh-due";
        UMask = "0077";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ReadWritePaths = [ p.sourceRoot "/run/proxy-mode" ];
        CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
        RestrictAddressFamilies = [ "AF_UNIX" ];
      };
    };

    systemd.timers.clash-source-refresh = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        Unit = "clash-source-refresh-due.service";
        OnBootSec = "2min";
        OnUnitActiveSec = "1min";
        AccuracySec = "10s";
      };
    };
  }) ];
}
