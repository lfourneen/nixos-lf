{ inputs, config, pkgs, lib, ... }:

let
  defaultApplications = import ./mimeapps.nix;
  system = pkgs.stdenv.hostPlatform.system;

  kittyLauncher = pkgs.writeShellScript "kitty" ''
    font='font_family=family="Maple Mono NF CN" style="Medium Italic"'
    case "''${1:-}" in
      +open)
        shift
        set -- +open --override "$font" "$@"
        ;;
      [+@]*|icat|list-fonts) ;;
      *) set -- --override "$font" "$@" ;;
    esac
    exec ${lib.getExe pkgs.kitty} "$@"
  '';

  kittyWithFont = pkgs.symlinkJoin {
    name = "${pkgs.kitty.name}-maple";
    inherit (pkgs.kitty) meta;
    paths = [ pkgs.kitty ];
    postBuild = ''ln -sfn ${kittyLauncher} "$out/bin/kitty"'';
  };

in
{
  # Dconf
  programs.dconf.enable = true;

  # Default applications live at the system level so ~/.config/mimeapps.list
  # stays a writable file the desktop can rewrite ("set as default").
  # See system/config/mimeapps.nix for why home-manager's xdg.mimeApps broke it.
  environment.etc."xdg/mimeapps.list".text =
    "[Default Applications]\n"
    + lib.concatStrings (lib.mapAttrsToList (type: app: "${type}=${app}\n") defaultApplications);

  services = {
    gnome.gnome-keyring.enable = true;

    displayManager = {
      defaultSession = "umbriel";
      noctalia-greeter = {
        enable = true;
        package = inputs.noctalia-greeter.packages.${system}.default;
        settings = {
          session.default = "Umbriel";
          user.default = config.my.machine.desktopUser;
        };
      };
    };
  };

  environment.pathsToLink = [ "/share/wayland-sessions" ];
  environment.sessionVariables = {
    # Route native GTK 3 and Qt file dialogs through the selected FileChooser portal.
    GTK_USE_PORTAL = "1";

    QT_QPA_PLATFORMTHEME = "xdgdesktopportal";

    # Desktop clients still need the proxy settings schema outside a GNOME session.
    XDG_DATA_DIRS = [
      "${pkgs.gsettings-desktop-schemas}/share/gsettings-schemas/${pkgs.gsettings-desktop-schemas.name}"
    ];
  };

  # DBUS
  services.dbus = {
    enable = true;
    implementation = "broker";
  };

  # XDG
  xdg.portal = {
    enable = true;
    config.umbriel = {
      default = [ "umbriel" "gtk" ];
      "org.freedesktop.impl.portal.FileChooser" = [ "luciole" "gtk" ];
      "org.freedesktop.impl.portal.Secret" = "gnome-keyring";
    };

    extraPortals = [
      pkgs.xdg-desktop-portal-gtk

      # Luciole ships the file manager and its D-Bus file chooser together.
      inputs.luciole.packages.${system}.default
    ];
  };

  # Logind
  services.logind = {
    settings = {
      Login = {
        HandleLidSwitch = "lock";
        HandleLidSwitchExternalPower = "lock";
        HandleLidSwitchDocked = "ignore";
      };
    };
  };

  # Colord
  services.colord.enable = true;

  # Indusrial I/O
  hardware.sensor.iio.enable = true;

  programs.xwayland.enable = true;

  programs.umbriel = {
    enable = true;
    package = inputs.umbriel.packages.${system}.default;
    portalPackage = inputs.xdg-desktop-portal-umbriel.packages.${system}.default;
  };

  environment.systemPackages = with pkgs; [
    # GNOME icon theme
    pkgs.adwaita-icon-theme

    # Applications
    dconf-editor
    ddcutil
    gnome-software
    ptyxis

    # Wayland utilities
    kittyWithFont
    lswt
    pkgs.unstable.linux-wallpaperengine
    pkgs.unstable.mpvpaper
    wl-clipboard
    clipman
    wayland-utils
    wlr-randr
  ];
}
