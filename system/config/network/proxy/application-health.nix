{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  url = p.applicationProbeUrl;
  host = if url == null then null else builtins.head (builtins.match "https://([a-zA-Z0-9.-]+)(/[^[:space:]]*)?" url);
  desktop = config.users.users.${config.my.machine.desktopUser};
  settings = pkgs.writeText "proxy-application-health.json" (builtins.toJSON {
    state_tool = "${./state.py}";
    python = lib.getExe pkgs.python3;
    setpriv = "${pkgs.util-linux}/bin/setpriv";
    curl = lib.getExe pkgs.curl;
    getent = "${pkgs.glibc.getent}/bin/getent";
    uid = desktop.uid;
    gid = config.users.groups.${desktop.group}.gid;
    group_socket = "/run/mihomo-core/core/mihomo.sock";
    strict_socket = if p.strictBrowser then "/run/mihomo-strict/proxy.sock" else null;
    strict_url = p.delayTestUrl;
    max_age = p.stateMaxAgeSeconds;
    verification_max_age = p.verificationMaxAgeSeconds;
    inherit url host;
  });
  runProbe = "${lib.getExe pkgs.python3} ${./application_health.py} ${settings}";
  # Mihomo and guest policy tables can retain default routes without an uplink.
  hasUplink = pkgs.writeShellScript "proxy-application-has-uplink" ''
    ${pkgs.iproute2}/bin/ip -4 route show table main type unicast default | ${pkgs.gnugrep}/bin/grep -q . ||
      ${pkgs.iproute2}/bin/ip -6 route show table main type unicast default | ${pkgs.gnugrep}/bin/grep -q .
  '';

in
{
  options.my.proxy.applicationProbeUrl = lib.mkOption {
    type = lib.types.nullOr (lib.types.strMatching "https://[a-zA-Z0-9.-]+(/[^[:space:]]*)?");
    default = null;
    description = "Opt-in HTTPS target for advisory desktop health checks through the controlled catch-all group.";
  };

  config = lib.mkIf (url != null) {
    assertions = [{
      assertion = p.controlledSources && p.transparentApplications && p.remoteOnlyCatchAll
        && lib.elem host p.probeDomains;
      message = "Application health probes require a target in probeDomains and a controlled remote-only catch-all.";
    }];
    environment.systemPackages = [ (pkgs.writeShellScriptBin "proxy-application-check" ''
      exec ${runProbe} --manual
    '') ];

    systemd.services.proxy-application-health = {
      description = "Observe system DNS and desktop HTTPS paths after a proxy selection changes";
      after = [ "proxy-mode.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = runProbe;
        ExecCondition = hasUplink;
        RuntimeDirectory = "proxy-application-health";
        RuntimeDirectoryPreserve = true;
        TimeoutStartSec = 15;
        NoNewPrivileges = true;
        CapabilityBoundingSet = [ "CAP_SETUID" "CAP_SETGID" "CAP_DAC_READ_SEARCH" ];
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
      };
    };

    systemd.timers.proxy-application-health = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "10s";
        OnUnitInactiveSec = "15s";
        AccuracySec = "1s";
      };
    };
  };
}
