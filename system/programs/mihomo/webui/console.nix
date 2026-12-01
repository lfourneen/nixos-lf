{ config, lib, pkgs, ... }:

let
  settings = pkgs.writeText "mihomo-console.json" (builtins.toJSON {
    desktop_uid = config.users.users.${config.my.machine.desktopUser}.uid;
    assets = "${./static}";
    console = "${./console.py}";
    status = "/run/current-system/sw/bin/proxy-status";
    loginctl = "${pkgs.systemd}/bin/loginctl";
    pkttyagent = "${pkgs.polkit}/bin/pkttyagent";
    browser = "${pkgs.xdg-utils}/bin/xdg-open";
    delay_url = config.my.proxy.delayTestUrl;
  });

  command = name: pkgs.writeShellScriptBin "mihomo-${name}" ''
    exec ${lib.getExe pkgs.python3} -I ${./console.py} ${settings} ${lib.escapeShellArg name} "$@"
  '';

in
{
  # A running WebUI server compares this pointer with its own settings and
  # exits after a rebuild instead of serving the previous store's assets.
  environment.etc."mihomo-console/settings.json".source = settings;

  environment.systemPackages = map command [ "ui" "on" "off" "source" "node" "routing" "recover" ];
}
