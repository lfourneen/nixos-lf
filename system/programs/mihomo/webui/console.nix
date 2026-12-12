{ config, lib, pkgs, ... }:

let
  trayPython = pkgs.python3.withPackages (python: [ python.pygobject3 ]);
  server = pkgs.stdenvNoCC.mkDerivation {
    name = "mihomo-console-server";
    dontUnpack = true;
    nativeBuildInputs = [ pkgs.gobject-introspection pkgs.wrapGAppsHook3 ];
    buildInputs = [ pkgs.gtk3 pkgs.libayatana-appindicator pkgs.adwaita-icon-theme ];
    installPhase = let
      entry = pkgs.writeShellScript "mihomo-console-server" ''
        exec ${lib.getExe trayPython} -I ${./console.py} "$@"
      '';
    in ''
      install -Dm755 ${entry} "$out/bin/mihomo-console-server"
    '';
  };

  settings = pkgs.writeText "mihomo-console.json" (builtins.toJSON {
    desktop_uid = config.users.users.${config.my.machine.desktopUser}.uid;
    assets = "${./static}";
    console = "${./console.py}";
    server = "${server}/bin/mihomo-console-server";
    status = "/run/current-system/sw/bin/proxy-status";
    authorization = "${../../../config/network/proxy/authorization.py}";
    loginctl = "${pkgs.systemd}/bin/loginctl";
    systemd_run = "${pkgs.systemd}/bin/systemd-run";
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
