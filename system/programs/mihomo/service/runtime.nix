{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  desktop = p.desktopIdentity;
  desktopRuntime = "/run/user/${toString desktop.uid}";
  desktopRuntimeUnit = "user-runtime-dir@${toString desktop.uid}.service";
  frontDir = "${desktopRuntime}/mihomo";
  coreSocket = "/run/mihomo-core/core/mihomo.sock";

  observerService = "mihomo-network-observer.service";
  topologyServices = [
    "mihomo-core-network.service"
    "mihomo-core-loopback.service" "mihomo-core-localhost.service"
  ];

  stageTool = "${./mihomo-stage.py}";
  stage = "${pkgs.python3}/bin/python3 ${stageTool}";

  coreStart = pkgs.writeShellScript "managed-mihomo-start" ''
    export PATH=${lib.makeBinPath [ pkgs.bash pkgs.coreutils pkgs.util-linux ]}:$PATH
    ${builtins.replaceStrings
      [ "@python@" "@namespacePath@" "@stageTool@" "@stageSettings@" ]
      (map lib.escapeShellArg [
        "${pkgs.python3}/bin/python3" p.coreTopology.namespacePath
        stageTool (toString p.stageSettings)
      ])
      (builtins.readFile ./core-start.sh)}

    exec setpriv --reuid=mihomo-core --regid=mihomo-core --no-new-privs \
      ${if p.runtimeRouting then ''
        --groups=kvm --bounding-set=-all --inh-caps=-all --ambient-caps=-all \
        ${p.microvmLauncher} exit
      '' else ''
        --clear-groups --inh-caps=+net_admin,+net_raw --ambient-caps=+net_admin,+net_raw \
        --bounding-set=-all,+net_admin,+net_raw \
        ${p.coreExecutable} -d "$runtime/effective" -f "$runtime/effective/mihomo.yaml" -ext-ctl-unix "$core_dir/mihomo.sock"
      ''}
  '';

in
{
  imports = [
    ./identity.nix
    ./source.nix
    ./strict-browser.nix
  ];

  systemd.services.mihomo = {
    description = "Managed Mihomo proxy";
    requires = topologyServices;
    # The observer can restart independently while the kernel lease is active.
    wants = [ observerService ];
    after = [ "proxy-mode.service" observerService ] ++ topologyServices;
    bindsTo = [ "mihomo-core-network.service" ];

    # The coordinator starts the unit after installing Mode C and granting a
    # snapshot. It must remain stopped during ordinary Mode A boot.
    environment = lib.optionalAttrs (config.networking.enableIPv6 && p.tunMode) {
      SKIP_SYSTEM_IPV6_CHECK = "1";
    } // {
      LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
      LF_CONTROLLER_DNS_TARGETS = builtins.toJSON (p.nodeProbeUrls ++ p.tunProbeNames ++ [ p.tunProbeName p.delayTestUrl ]);
    };
    serviceConfig = {
      Type = "exec";
      ExecStart = coreStart;
      ExecStartPost = "${stage} wait-controller ${p.stageSettings}";
      Restart = "always";
      RestartPreventExitStatus = [ 78 ];
      RestartSec = "1s";
      TimeoutStartSec = "35s";
      DevicePolicy = lib.mkIf p.runtimeRouting "closed";
      DeviceAllow = lib.mkIf p.runtimeRouting [ "/dev/kvm rw" "/dev/net/tun rw" ];
      LimitCORE = lib.mkIf p.runtimeRouting 0;
      MemoryMax = lib.mkIf p.runtimeRouting "1280M";
      TimeoutStopSec = "10s";
      NetworkNamespacePath = p.coreTopology.namespacePath;
      UMask = "0077";
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = if p.legacyProfileDirectory == null then true else "read-only";
      ProtectHostname = true;
      ProtectClock = true;
      ProtectProc = "invisible";
      ProcSubset = "pid";
      SystemCallArchitectures = "native";
      PrivateTmp = true;
      PrivateMounts = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      LockPersonality = true;
      RestrictRealtime = true;
      MemoryDenyWriteExecute = true;
      RestrictSUIDSGID = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" "AF_PACKET" ];
      RestrictNamespaces = true;
      ReadWritePaths = [ "/var/lib/mihomo-core" "/run/mihomo-core" "/run/proxy-mode" ]
        ++ lib.optional p.controlledSources p.sourceRoot;

      # Staging needs file ownership and privilege transition operations. The
      # main process drops that entire set before it can open a network socket.
      CapabilityBoundingSet = [
        "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" "CAP_CHOWN" "CAP_FOWNER"
        "CAP_KILL" "CAP_DAC_OVERRIDE"
      ] ++ lib.optionals (!p.runtimeRouting) [ "CAP_NET_ADMIN" "CAP_NET_RAW" ];
      SystemCallFilter = [
        "~@aio${lib.optionalString p.runtimeRouting ":EPERM"} @clock @cpu-emulation @debug @keyring @memlock @module @mount @obsolete @pkey @raw-io @reboot ${lib.optionalString (!p.runtimeRouting) "@sandbox"} @swap ${lib.optionalString (!p.runtimeRouting) "@timer"}"
      ];
    };
  };

  # Keep the top-level runtime group for rollback. Avoid RuntimeDirectory
  # recursively changing the ownership of published core-group snapshots.
  users.groups.mihomo-core-control = { };
  systemd.tmpfiles.rules = [
    "d /var/lib/mihomo-core 0750 mihomo-core mihomo-core -"
    "d /run/mihomo-core 0755 root mihomo-core-control -"
  ];

  systemd.services.mihomo-controller = {
    description = "Desktop Unix byte stream to the managed Mihomo controller";
    wantedBy = [ p.coreUnit desktopRuntimeUnit ];
    after = [ p.coreUnit desktopRuntimeUnit ];

    # Follow login and logout without pulling in a desktop runtime directory
    # when Mihomo is started from a root console with no desktop session.
    partOf = [ p.coreUnit desktopRuntimeUnit ];
    unitConfig.ConditionPathExists = [ desktopRuntime coreSocket ];
    serviceConfig = {
      Type = "exec";
      User = desktop.name;
      Group = "mihomo-core";
      Slice = "untrusted.slice";
      UMask = "0077";
      ExecStartPre = "${pkgs.coreutils}/bin/mkdir -m 0700 -p -- ${frontDir}";
      ExecStart = "${pkgs.socat}/bin/socat UNIX-LISTEN:${frontDir}/controller.sock,mode=0600,fork,unlink-early,max-children=24 UNIX-CONNECT:${coreSocket}";
      SuccessExitStatus = [ 143 ];
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      RestrictAddressFamilies = [ "AF_UNIX" ];
      RestrictNamespaces = true;
      ProtectSystem = "strict";
      ProtectHome = "read-only";
      ReadWritePaths = [ desktopRuntime ];
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      MemoryMax = "64M";
      TasksMax = 128;
    };
  };

  systemd.services.profile-refresh-verify = {
    description = "Settle validated profile refreshes or restore the previous snapshot";
    after = [ "proxy-mode.service" ];
    environment.LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${stage} verify-refresh ${p.stageSettings}";
      UMask = "0077";
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      ReadWritePaths = [ "/run/proxy-mode" "-/run/mihomo-core" ]
        ++ lib.optional p.controlledSources p.sourceRoot;
      RestrictAddressFamilies = [ "AF_UNIX" ];
      TimeoutStartSec = "105s";
    };
  };

  systemd.timers.profile-refresh-verify = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "10s";
      OnUnitActiveSec = "10s";
      AccuracySec = "1s";
    };
  };
}
