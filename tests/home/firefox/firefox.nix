{ pkgs, config, compatConfig, windowsConfig }:

let
  manifest = config: expectVideoCompat: let
    home = config.home-manager.users.${config.my.machine.desktopUser};
    firefox = home.programs.firefox.finalPackage;
    isolated = pkgs.lib.genAttrs [ "identity" "portal" ] (name:
      let launcher = pkgs.lib.findFirst (pkg: pkgs.lib.getName pkg == "firefox-${name}")
        (throw "Missing firefox-${name} launcher") home.home.packages;
      in launcher.netsec);
  in pkgs.writeText "firefox-test.json" (builtins.toJSON {
    package = firefox;
    isolatedBrowsers = pkgs.lib.mapAttrs (_: browser: browser.package) isolated;
    isolatedSettings = pkgs.lib.mapAttrs (_: browser: browser.settings) isolated;
    driver = ./firefox_driver.py;
    inherit (firefox.netsec) settings prefs;
    rootHealthSettings = config.my.proxy.healthSettings;
    routingHealthSettings = config.my.proxy.routingHealthSettings;
    desktopHealthSettings = config.my.proxy.desktopHealthSettings;
    inherit (config.my.proxy) listenerCheck listenerSettings;
    observerCommand = if config.my.proxy.residentChecks
      then config.systemd.services.proxy-host-checks.serviceConfig.ExecStart else null;
    desktopUid = config.users.users.${config.my.machine.desktopUser}.uid;
    inherit expectVideoCompat;
    policies = home.programs.firefox.policies;
    relayPort = if home.my.firefox.dailyRequireProxy then 18080 else config.my.machine.ports.gostHttp;
    windowsUserAgentDomains = home.my.firefox.windowsUserAgentDomains;
    tlsDirectory = import ./tls-fixture.nix {
      inherit pkgs;
      extraDnsNames = home.my.firefox.windowsUserAgentDomains;
    };
    certutil = "${pkgs.nssTools}/bin/certutil";
    desktop = home.xdg.dataFile."applications/firefox.desktop".source;

    aliases = map (id: home.xdg.dataFile."applications/${id}.desktop".source)
      [ "app.zen_browser.zen" "com.google.Chrome" ];
      
    # System-level defaults; values are single strings, the runtime test expects lists.
    mime = builtins.mapAttrs (_: app: [ app ]) (import ../../../system/config/mimeapps.nix);
    flatpaks = config.services.flatpak.packages;
  });

in
pkgs.runCommand "firefox-privacy-checks" {
  nativeBuildInputs = [ pkgs.python3 ];
} ''
  export PYTHONDONTWRITEBYTECODE=1
  export FIREFOX_GUARD=${../../../home/programs/firefox/guard.py}
  export FIREFOX_SANDBOX=${../../../home/programs/firefox/sandbox.py}
  export FIREFOX_HEALTH=${../../../system/config/network/proxy/health.py}
  export FIREFOX_STATE=${../../../system/config/network/proxy/state.py}
  export XDG_CACHE_HOME="$TMPDIR/firefox-cache"
  mkdir -p "$XDG_CACHE_HOME"
  python3 ${./test_firefox.py}
  mkdir -p "$out/video-compat" "$out/windows-ua"
  python3 ${./test_firefox_runtime.py} ${manifest config false} "$out"
  python3 ${./test_firefox_runtime.py} ${manifest compatConfig true} "$out/video-compat"
  python3 ${./test_firefox_runtime.py} ${manifest windowsConfig false} "$out/windows-ua"
''
