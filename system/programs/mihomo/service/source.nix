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

  recoveryDns = pkgs.writeText "mihomo-source-recovery-dns.conf" ''
    server:
      interface: 127.0.0.1@${toString m.ports.sourceRecoveryDns}
      username: ""
      chroot: ""
      directory: /var/lib/mihomo-source-recovery-dns
      pidfile: ""
      use-syslog: no
      auto-trust-anchor-file: /var/lib/mihomo-source-recovery-dns/root.key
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
      ${lib.optionalString (p.privateSplitDns != { }) "do-not-query-localhost: no"}
    forward-zone:
      name: "."
      forward-first: no
      forward-tls-upstream: yes
      ${lib.concatMapStrings (endpoint:
        "forward-addr: ${endpoint.address}@${toString m.ports.dot}#${endpoint.authName}\n") m.dotEndpoints}
    ${lib.concatMapStrings (suffix: ''
      forward-zone:
        name: "${suffix}."
        forward-tcp-upstream: yes
        forward-first: no
        forward-no-cache: yes
        forward-addr: 127.0.0.1@${toString m.ports.privateSplitDns}
    '') (lib.attrNames p.privateSplitDns)}
  '';

  settings = pkgs.writeText "mihomo-source-settings.json" (builtins.toJSON (rendererSettings // {
    root = p.sourceRoot;
    inherit stageSettings;
    policy = p.activeManagedPolicy;
    inherit (p) microvmEnabled;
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
      uid = m.uids.mihomoFetch;
      dns_uid = m.uids.mihomoRecoveryDns;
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
    after = [ "proxy-mode.service" "network-online.target" "socket-guest-dns.service" ];
    requires = [ "proxy-mode.service" ];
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
      SupplementaryGroups = [ "mihomo-core" ];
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
    users.groups.mihomo-fetch = {};
    users.users.mihomo-fetch = {
      isSystemUser = true;
      group = "mihomo-fetch";
      uid = config.my.machine.uids.mihomoFetch;
    };

    users.groups.mihomo-recovery-dns = lib.mkIf p.runtimeRouting {};
    users.users.mihomo-recovery-dns = lib.mkIf p.runtimeRouting {
      isSystemUser = true;
      group = "mihomo-recovery-dns";
      uid = m.uids.mihomoRecoveryDns;
    };

    assertions = [{
      assertion = config.my.machine.uids.mihomoFetch > 0
        && lib.count (u: u.uid == config.my.machine.uids.mihomoFetch) (lib.attrValues config.users.users) == 1;
      message = "Controlled source downloads require a dedicated fixed mihomo-fetch UID.";
    }] ++ lib.optional p.runtimeRouting {
      assertion = m.uids.mihomoRecoveryDns > 0 && m.ports.dot != 443
        && lib.count (u: u.uid == m.uids.mihomoRecoveryDns) (lib.attrValues config.users.users) == 1;
      message = "Source recovery needs a dedicated resolver UID and a DoT port distinct from HTTPS.";
    };

    environment.systemPackages = [ command (pkgs.writeShellScriptBin "mihomo-diff" ''
      export LF_MANAGED_PROXY_POLICY=${lib.escapeShellArg p.activeManagedPolicy}
      exec ${python}/bin/python3 -I ${./source_review.py} ${settings} "$@"
    '') ];

    systemd.tmpfiles.rules = [ "d ${p.sourceRoot} 0700 root root -" ];

    systemd.services.mihomo-source-recovery-dns = lib.mkIf p.runtimeRouting {
      description = "DNSSEC validator for registered source recovery";
      after = [ "nftables.service" ];
      preStart = ''
        if [ ! -s /var/lib/mihomo-source-recovery-dns/root.key ]; then
          ${pkgs.coreutils}/bin/install -m 0600 ${pkgs.dns-root-data}/root.key /var/lib/mihomo-source-recovery-dns/root.key
        fi
        ${config.services.unbound.package}/bin/unbound-checkconf ${recoveryDns}
      '';
      serviceConfig = {
        Type = "notify";
        ExecStart = "${config.services.unbound.package}/bin/unbound -d -c ${recoveryDns}";
        User = "mihomo-recovery-dns";
        Group = "mihomo-recovery-dns";
        StateDirectory = "mihomo-source-recovery-dns";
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

    systemd.services.mihomo-source-recovery-revoke = lib.mkIf p.runtimeRouting {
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
    # Activation releases operator.lock before this C transaction. Check
    # intent under the policy lock so an intervening off takes precedence.
    systemd.services.mihomo-source-guard =
      sourceGuardService "Revoke B before activating a checked source" "--activate-proxy";
    systemd.services.mihomo-source-revoke =
      sourceGuardService "Revoke B and the active snapshot authority" "--revoke-source";

    systemd.services.mihomo-source-refresh = downloadService true;
    systemd.services.mihomo-source-download = downloadService false;

    systemd.paths.mihomo-source-download = {
      wantedBy = [ "multi-user.target" ];
      pathConfig.PathExists = "/run/proxy-mode/source-refresh-ready";
    };
    systemd.paths.mihomo-source-apply = {
      wantedBy = [ "multi-user.target" ];
      pathConfig.PathExists = "/run/proxy-mode/source-apply.json";
    };

    systemd.services.mihomo-source-apply = {
      description = "Apply a downloaded subscription generation";
      environment.LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
      after = [ "proxy-mode.service" ];
      requires = [ "proxy-mode.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${refreshCommand} apply ${stageSettings} ${p.coreLauncher} mihomo-source-guard.service /run/mihomo-source-check";
        UMask = "0077";
        RuntimeDirectory = "mihomo-source-check";
        RuntimeDirectoryMode = "0755";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ReadWritePaths = [
          p.sourceRoot
          "/run/proxy-mode"
        ];

        SupplementaryGroups = [ "mihomo-core" ];
        CapabilityBoundingSet = [ "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" ];
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK" ];
        TimeoutStartSec = "infinity";
        MemoryMax = "768M";
        TasksMax = 32;
      };
    };

    systemd.services.mihomo-source-request = {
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

    systemd.services.mihomo-source-refresh-due = {
      description = "Queue a scheduled refresh for the selected registered source";
      after = [ "proxy-mode.service" ];
      requires = [ "proxy-mode.service" ];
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

    systemd.timers.mihomo-source-refresh = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        Unit = "mihomo-source-refresh-due.service";
        OnBootSec = "2min";
        OnUnitActiveSec = "1min";
        AccuracySec = "10s";
      };
    };
  }) ];
}
