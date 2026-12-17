{ lib, osConfig, pkgs, ... }:

let
  proxy = import ../../../system/config/network/proxy/env.nix { inherit lib; };
  gostHttp = proxy.gostHttp osConfig.my.machine.ports.gostHttp;
  umbriel = lib.getExe osConfig.programs.umbriel.package;
  brightnessctl = lib.getExe pkgs.brightnessctl;

  workspaceKeys = chord: action: lib.listToAttrs (map (n:
    lib.nameValuePair "${chord}+${toString n}" "${action} --index ${toString n}"
  ) (lib.range 1 9));
  locked = command: { action = "spawn ${command}"; allow_when_locked = true; };
  wheel = action: { inherit action; cooldown_ms = 150; };

  # Expel and reset-height apply only to stacks. With one window, the combined
  # consume-or-expel action would pull a window in from the next column.
  columnAction = pkgs.writeShellScript "umbriel-column-action" ''
    set -eo pipefail
    rows=$(${umbriel} windows --json | ${lib.getExe pkgs.jq} -er '
      first(.[] | select(.active and .column >= 0)) as $focus |
      map(select(.workspace == $focus.workspace and .column == $focus.column)) | length
    ')
    (( rows > 1 )) || exit 0
    case "$1" in
      expel) exec ${umbriel} msg window-consume-or-expel-right ;;
      reset-height)
        share=$(${lib.getExe pkgs.jq} -n --argjson rows "$rows" '[0.1, 1 / $rows] | max')
        exec ${umbriel} msg window-set-secondary-extent "$share"
        ;;
    esac
  '';

  settings = {
    include.optional.files = [ "noctalia.toml" ];
    general = {
      autostart = [ ];
      show_cheatsheet = false;
      attach_modal_dialogs = false;
    };
    environment = {
      CLUTTER_BACKEND = "wayland";
      GDK_BACKEND = "wayland";
      MOZ_ENABLE_WAYLAND = "1";
      NIXOS_OZONE_WL = "1";
      QT_QPA_PLATFORM = "wayland";
      QT_WAYLAND_DISABLE_WINDOWDECORATION = "1";
      ELECTRON_OZONE_PLATFORM_HINT = "wayland";
      _JAVA_AWT_WM_NONREPARENTING = "1";
    } // lib.optionalAttrs (!osConfig.my.proxy.transparentApplications) {
      http_proxy = gostHttp;
      https_proxy = gostHttp;
      all_proxy = gostHttp;
    };

    input = {
      keyboard = { layout = "us"; numlock_toggle = true; };
      touchpad = { tap = true; natural_scroll = true; };
      cursor = {
        theme = "Iochi Mari (Gym ver.)";
        size = 48;
        hide_when_typing = true;
        hide_timeout_ms = 5000;
      };
    };
    output = {
      # Sunshine clamps horizontal pointer input on a display left of x = 0.
      HDMI-A-1 = { mode = "1920x1080@99.999001"; position = [ 0 0 ]; scale = 1; };
      eDP-1 = { mode = "1920x1080@144.001007"; position = [ 1920 0 ]; scale = 1; };
    };
    layout = {
      mode = "scrolling";
      gap = 8;
      struts = { left = 5; right = 5; top = 5; bottom = 5; };
      extent_presets = [ 0.33333 0.5 0.66667 1.0 ];
      scrolling = { default_extent_fraction = 0.5; center_focused = "on_overflow"; };
    };
    appearance = {
      corner_radius = 16;
      border_width = 1;
      outer_border_width = 0;
      shadow = { enabled = true; softness = 30; offset_x = 0; offset_y = 5; };
    };
    colors.shadow = "#00000077";
    overview = { background_blur = false; workspace_wallpaper = false; };
    hot_corners.top_left = { enabled = true; delay_ms = 150; action = "overview-open"; };
    colors.overview = { background_tint = "#00000000"; workspace_background = "#00000000"; };
    animation = {
      windows_in = { duration_ms = 200; curve = "easeoutquad"; };
      windows_out = { duration_ms = 200; curve = "easeoutcubic"; };
      windows_move.curve = "spring:1,800";
      windows_resize.curve = "spring:1,1000";
      workspaces.curve = "spring:1,1000";
      overview.curve = "spring:1,900";
    };

    window_rule = import ./window-rules.nix { inherit lib; };

    keybinds = {
      "Mod+Shift+Slash" = "cheatsheet-toggle";
      "Mod+Z" = { action = "spawn kitty"; repeat = false; };
      "Mod+Space" = { action = "spawn noctalia msg panel-toggle launcher"; repeat = false; };
      "Alt+Tab" = { action = "spawn noctalia msg window-switcher hold"; repeat = false; };
      "Alt+Shift+Tab" = { action = "spawn noctalia msg window-switcher hold reverse"; repeat = false; };
      "Super+Alt+L" = "spawn noctalia msg session lock";
      "Super+Alt+S" = (locked "pkill orca || exec orca") // { repeat = false; };
      "XF86AudioRaiseVolume" = locked "wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.1+";
      "XF86AudioLowerVolume" = locked "wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.1-";
      "XF86AudioMute" = (locked "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle") // { repeat = false; };
      "XF86AudioMicMute" = (locked "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle") // { repeat = false; };
      "XF86MonBrightnessUp" = locked "${brightnessctl} --class=backlight set +10%";
      "XF86MonBrightnessDown" = locked "${brightnessctl} --class=backlight set 10%-";

      "Mod+A" = { action = "overview-toggle"; repeat = false; };
      "Mod+X" = { action = "window-close"; repeat = false; };
      "Mod+Left" = "window-focus-left";
      "Mod+Down" = "window-focus-down";
      "Mod+Up" = "window-focus-up";
      "Mod+Right" = "window-focus-right";
      "Mod+Ctrl+Left" = "column-move-left";
      "Mod+Ctrl+Down" = "window-move-down";
      "Mod+Ctrl+Up" = "window-move-up";
      "Mod+Ctrl+Right" = "column-move-right";
      "Mod+J" = "window-focus-or-workspace-down";
      "Mod+K" = "window-focus-or-workspace-up";
      "Mod+Ctrl+J" = "window-move-or-workspace-down";
      "Mod+Ctrl+K" = "window-move-or-workspace-up";
      "Mod+Home" = "column-focus-first";
      "Mod+End" = "column-focus-last";
      "Mod+Ctrl+Home" = "column-move-to-first";
      "Mod+Ctrl+End" = "column-move-to-last";
      "Mod+Shift+Left" = "output-focus-left";
      "Mod+Shift+Down" = "output-focus-down";
      "Mod+Shift+Up" = "output-focus-up";
      "Mod+Shift+Right" = "output-focus-right";
      "Mod+Ctrl+Shift+Left" = "column-move-to-output-left";
      "Mod+Ctrl+Shift+Down" = "column-move-to-output-down";
      "Mod+Ctrl+Shift+Up" = "column-move-to-output-up";
      "Mod+Ctrl+Shift+Right" = "column-move-to-output-right";

      "Mod+Page_Down" = "workspace-next";
      "Mod+Page_Up" = "workspace-previous";
      "Mod+U" = "workspace-next";
      "Mod+I" = "workspace-previous";
      "Mod+Ctrl+Page_Down" = "column-move-to-workspace-next";
      "Mod+Ctrl+Page_Up" = "column-move-to-workspace-previous";
      "Mod+Ctrl+U" = "column-move-to-workspace-next";
      "Mod+Ctrl+I" = "column-move-to-workspace-previous";
      "Mod+Shift+Page_Down" = "workspace-move-down";
      "Mod+Shift+Page_Up" = "workspace-move-up";
      "Mod+Shift+U" = "workspace-move-down";
      "Mod+Shift+I" = "workspace-move-up";
      "Mod+WheelDown" = wheel "workspace-next";
      "Mod+WheelUp" = wheel "workspace-previous";
      "Mod+Ctrl+WheelDown" = wheel "column-move-to-workspace-next";
      "Mod+Ctrl+WheelUp" = wheel "column-move-to-workspace-previous";
      "Mod+WheelRight" = "window-focus-right";
      "Mod+WheelLeft" = "window-focus-left";
      "Mod+Ctrl+WheelRight" = "column-move-right";
      "Mod+Ctrl+WheelLeft" = "column-move-left";
      "Mod+Shift+WheelDown" = "window-focus-right";
      "Mod+Shift+WheelUp" = "window-focus-left";
      "Mod+Ctrl+Shift+WheelDown" = "column-move-right";
      "Mod+Ctrl+Shift+WheelUp" = "column-move-left";

      "Mod+BracketLeft" = "window-consume-or-expel-left";
      "Mod+BracketRight" = "window-consume-or-expel-right";
      "Mod+Comma" = "window-consume-from-right";
      "Mod+Period" = "spawn ${columnAction} expel";
      "Mod+R" = "window-cycle-primary-extent";
      "Mod+Shift+R" = "window-cycle-secondary-extent";
      "Mod+Ctrl+R" = "spawn ${columnAction} reset-height";
      "Mod+F" = "window-toggle-maximize";
      "Mod+Shift+F" = "window-toggle-fullscreen";

      # Umbriel sizes columns as a fraction of the viewport.
      "Mod+Ctrl+F" = "window-set-primary-extent 1.0";
      "Mod+C" = "column-center";

      "Mod+Minus" = "window-modify-primary-extent -0.1";
      "Mod+Equal" = "window-modify-primary-extent 0.1";
      "Mod+Shift+Minus" = "window-modify-secondary-extent -0.1";
      "Mod+Shift+Equal" = "window-modify-secondary-extent 0.1";
      "Mod+V" = "window-toggle-floating";
      "Mod+Shift+V" = "window-focus-switch-floating";
      "Mod+W" = "column-toggle-tabbed";

      "Print" = "spawn noctalia msg screenshot-region";
      "Ctrl+Print" = "spawn noctalia msg screenshot-fullscreen";
      "Alt+Print" = "spawn noctalia msg screenshot-window";
      "Mod+Escape" = { action = "shortcuts-inhibit-toggle"; allow_when_inhibited = true; repeat = false; };
      "Mod+Shift+E" = "session-quit";
      "Ctrl+Alt+Delete" = "session-quit";
      "Mod+Shift+P" = "dpms-off";
    } // workspaceKeys "Mod" "workspace-switch" // workspaceKeys "Mod+Ctrl" "column-move-to-workspace";
  };
  configFile = (pkgs.formats.toml { }).generate "umbriel-config.toml" settings;

in
{
  # Install a writable base config on activation. Noctalia writes its own theme alongside it.
  home.activation.setupUmbrielConfig = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run install -Dm644 ${configFile} "$HOME/.config/umbriel/config.toml"
  '';
}
