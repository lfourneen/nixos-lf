{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  python = pkgs.python3.withPackages (packages: [ packages.pyyaml packages.dnspython ]);
  desktopUser = config.my.machine.desktopUser;

  policy = pkgs.runCommand "mihomo-polkit-policy" { } ''
    install -Dm0444 ${./io.github.lfourneen.mihomo.policy} \
      "$out/share/polkit-1/actions/io.github.lfourneen.mihomo.policy"
  '';

  settings = pkgs.writeText "mihomo-control.json" (builtins.toJSON {
    desktop_uid = config.users.users.${desktopUser}.uid;
    source_settings = p.sourceSettings;
    control = p.controlCommand;
    pkcheck = "${lib.getBin config.security.polkit.package}/bin/pkcheck";
    loginctl = "${pkgs.systemd}/bin/loginctl";
    busctl = "${pkgs.systemd}/bin/busctl";
    libsystemd = "${lib.getLib pkgs.systemd}/lib/libsystemd.so.0";
  });

in
{
  config = lib.mkIf p.controlledSources {
    security.polkit.enable = lib.mkDefault true;
    environment.systemPackages = [ policy ];
    environment.pathsToLink = [ "/share/polkit-1/actions" ];

    systemd.sockets.mihomo-control = {
      description = "Local desktop control socket for managed Mihomo";
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/mihomo-control/control.sock";
        SocketMode = "0600";
        SocketUser = desktopUser;
        DirectoryMode = "0755";
        MaxConnections = 8;
        Accept = true;
        RemoveOnStop = true;
      };
    };

    systemd.services."mihomo-control@" = {
      description = "Dispatch one authorized desktop request for managed Mihomo";
      after = [ "mihomo-source-migration.service" "proxy-mode.service" "polkit.service" ];
      requires = [ "mihomo-source-migration.service" "proxy-mode.service" ];
      environment.LF_MANAGED_PROXY_POLICY = p.activeManagedPolicy;
      serviceConfig = {
        Type = "exec";
        ExecStart = "${lib.getExe python} -I ${./broker.py} ${settings}";
        StandardInput = "socket";
        StandardOutput = "null";
        UMask = "0077";
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        PrivateTmp = true;
        NoNewPrivileges = true;
        ReadWritePaths = [ p.sourceRoot "/run/proxy-mode" "/run/netsec" "-/run/clash-verge-rev" "-/run/dns-upstream" ];
        CapabilityBoundingSet = [
          "CAP_NET_ADMIN" "CAP_DAC_OVERRIDE" "CAP_DAC_READ_SEARCH" "CAP_CHOWN"
          "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP"
        ];
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
        RuntimeMaxSec = "350s";
        MemoryMax = "768M";
        TasksMax = 64;
      };
    };
  };
}
