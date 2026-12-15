{ config, inputs, lib, pkgs, ... }:

let
  homeDir = config.home.homeDirectory;
  noctaliaPackage = inputs.noctalia.packages.${pkgs.stdenv.hostPlatform.system}.default;

  # Define the Noctalia config as a Nix attrset
  noctaliaConfigObj = {
    audio = { enable_sounds = true; };
    # Disabled: the blurred/tinted "noctalia-backdrop" copy would otherwise
    # show in the overview; the Wallpaper Engine wallpaper itself is the backdrop.
    backdrop = {
      enabled = false;
      blur_intensity = 0.7;
      tint_intensity = 0.5;
    };
    bar = {
      default = {
        capsule = true;
        center = [ "group:g3" ];
        end = [ "notifications" "tray" "clipboard" "netcenter" "bluetooth" "volume" "brightness" "battery" "session" ];
        padding = 16;
        start = [ "control-center" "mini-docker" "summary" "workspaces" ];
        widget_spacing = 8;
        capsule_group = [
          {
            accordion = false;
            accordion_direction = "end";
            border_width = 1.0;
            enabled = true;
            fill = "surface_container";
            id = "g3";
            members = [ "clock" "media" "audio_visualizer" ];
            opacity = 1.0;
            padding = 6.0;
          }
        ];
      };
    };
    brightness = {
      enable_ddcutil = true;
      minimum_brightness = 0.09999999776482582;
    };
    calendar = { enabled = true; };
    control_center = {
      calendar = {
        show_events_card = false;
        show_week_numbers = true;
      };
    };
    desktop_widgets = {
      schema_version = 2;
      widget_order = [ ];
      grid = {
        cell_size = 16;
        major_interval = 4;
        visible = true;
      };
      widget = { };
    };
    dock = {
      enabled = true;
      icon_size = 32;
      launcher_position = "start";
      reserve_space = false;
      show_dots = true;
      smart_auto_hide = true;
      monitor = {
        "eDP-1" = { enabled = true; };
        "HDMI-A-1" = { enabled = true; };
      };
    };
    hot_corners = { enabled = true; };
    idle = {
      behavior_order = [ "lock" "screen-off" "lock-and-suspend" ];
      behavior = {
        lock = { action = "lock"; enabled = true; timeout = 3600.0; };
        lock-and-suspend = { action = "lock_and_suspend"; enabled = false; timeout = 900.0; };
        screen-off = { action = "screen_off"; enabled = true; timeout = 3660.0; };
      };
    };
    location = { address = "Chengdu, China"; };
    lockscreen = {
      monitors = [ "eDP-1" "HDMI-A-1" ];
      blurred_desktop = false;
    };
    lockscreen_widgets = {
      enabled = true;
      schema_version = 2;
      widget_order = [
        "lockscreen-widget-0000000000000001@HDMI-A-1"
        "lockscreen-widget-0000000000000001"
        "lockscreen-login-box@eDP-1"
        "lockscreen-login-box@HDMI-A-1"
      ];
      grid = {
        cell_size = 16;
        major_interval = 4;
        visible = true;
      };
      widget = {
        "lockscreen-widget-0000000000000001" = {
          box_height = 336.0;
          box_width = 896.0;
          cx = 960.0;
          cy = 452.0;
          output = "eDP-1";
          placement_height = 1080.0;
          placement_width = 1920.0;
          rotation = 0.0;
          type = "clock";
          settings = {
            background = false;
            background_color = "shadow";
            clock_style = "digital";
            format = "{:%H:%M}";
          };
        };
        "lockscreen-widget-0000000000000001@HDMI-A-1" = {
          box_height = 336.0;
          box_width = 896.0;
          cx = 960.0;
          cy = 452.0;
          output = "HDMI-A-1";
          placement_height = 1080.0;
          placement_width = 1920.0;
          rotation = 0.0;
          type = "clock";
          settings = {
            background = false;
            background_color = "shadow";
            clock_style = "digital";
            format = "{:%H:%M}";
          };
        };
        "lockscreen-login-box@eDP-1" = {
          box_height = 196.0;
          box_width = 810.0;
          cx = 960.0;
          cy = 878.0;
          output = "eDP-1";
          placement_height = 1080.0;
          placement_width = 1920.0;
          rotation = 0.0;
          type = "login_box";
          settings = {
            background_color = "surface_container";
            background_opacity = 0.88;
            background_radius = 12.0;
            center_password_text = false;
            input_opacity = 1.0;
            input_radius = 6.0;
            layout = "regular";
            show_caps_lock = true;
            show_keyboard_layout = true;
            show_login_button = true;
            show_media = true;
            show_session_buttons = true;
            show_unlock_hint = true;
            show_weather = true;
          };
        };
        "lockscreen-login-box@HDMI-A-1" = {
          box_height = 196.0;
          box_width = 810.0;
          cx = 960.0;
          cy = 878.0;
          output = "HDMI-A-1";
          placement_height = 1080.0;
          placement_width = 1920.0;
          rotation = 0.0;
          type = "login_box";
          settings = {
            background_color = "surface_container";
            background_opacity = 0.88;
            background_radius = 12.0;
            center_password_text = false;
            input_opacity = 1.0;
            input_radius = 6.0;
            layout = "regular";
            show_caps_lock = true;
            show_keyboard_layout = true;
            show_login_button = true;
            show_media = true;
            show_session_buttons = true;
            show_unlock_hint = true;
            show_weather = true;
          };
        };
      };
    };
    nightlight = { enabled = true; };
    notification = { monitors = [ "eDP-1" "HDMI-A-1" ]; };
    osd = { monitors = [ "eDP-1" "HDMI-A-1" ]; };
    plugin_settings = {
      "8bury/mini-docker" = {
        manager_placement = "attached";
      };
      "lfourneen/waywallen-bridge" = {
        manage_daemon = false;
        yield_wallpaper = true;
      };
      "lfourneen/netcenter" = {
        include_udp = true;
        only_own_processes = false;
        hide_system_ports = false;
        panel_placement = "attached";
        panel_position = "auto";
        panel_open_near_click = true;
      };
      "noctalia/mpvpaper" = {
        video_directory = "${homeDir}/Pictures/Wallpapers";
        run_as_systemd = true;
        cpu_quota = 300;
        memory_max = "2048M";
        picker_open_near_click = true;
      };
      "noctalia/notes" = {
        panel_placement = "attached";
      };
      "rxtsel/portctl" = {
        panel_placement = "attached";
      };
    };
    plugins = {
      enabled = [
        "noctalia/notes"
        "8bury/mini-docker"
        "nightwatch75/todo"
        "lfourneen/waywallen-bridge"
        "tmelik/system-monitor"
        "lfourneen/netcenter"
      ];
      source = [
        {
          name = "official";
          kind = "git";
          location = "https://github.com/noctalia-dev/official-plugins";
        }
        {
          name = "community";
          kind = "git";
          location = "https://github.com/noctalia-dev/community-plugins";
        }
        {
          name = "lfourneen";
          kind = "git";
          location = "https://github.com/lfourneen/noctalia-plugins";
        }
      ];
    };
    shell = {
      external_ip_enabled = true;
      font_family = "Maple Mono NF CN";
      lang = "";
      # Give desktop entries their own app.slice units so the shell's memory
      # limit and restart lifecycle do not include browsers, editors or copies.
      launch_apps_as_systemd_services = true;
      umbriel_overview_type_to_launch_enabled = true;
      password_style = "random";
      polkit_agent = true;
      screen_time_enabled = true;
      launcher = { show_app_actions = true; };
      panel = {
        clipboard_placement = "attached";
        launcher_placement = "attached";
        polkit_placement = "attached";
        transparency_mode = "glass";
      };
      screen_corners = { enabled = true; };
      screenshot = { directory = "${homeDir}/Pictures/Screenshots"; };
      window_switcher.mru = true;
    };
    theme = {
      mode = "dark";
      shell_mode = "follow";
      builtin = "Noctalia";
      # Palette/templates/lockscreen follow whatever wallpaper Noctalia holds.
      # waywallen-bridge feeds the live wallpaper's still frame in through
      # `noctalia.setWallpaper()`, so this must stay "wallpaper" for the
      # colours to track the video wallpaper instead of a static image.
      source = "wallpaper";
      wallpaper_scheme = "m3-content";
      templates = {
        builtin_ids = [ "btop" "helix" "kitty" "luciole" "umbriel" ];
        community_ids = [
          "opencode"
          "discord"
          "telegram"
          "gimp"
          "vscode"
          "zed"
          "prismlauncher"
          "steam"
          "fuzzel"
          "fastfetch"
          "zellij"
          "yazi"
        ];
      };
    };
    # Noctalia draws the fallback until Waywallen has a renderer. The bridge then
    # releases each background surface and supplies a still for the palette and lock screen.
    wallpaper = {
      enabled = true;
      default = { path = "${noctaliaPackage}/share/noctalia/assets/noctalia-wallpaper.png"; };
      last = { path = "${homeDir}/.local/share/Steam/steamapps/workshop/content/431960/3408595448/preview.jpg"; };
      monitors = {
        HDMI-A-1 = { path = "${homeDir}/.local/share/Steam/steamapps/workshop/content/431960/3408595448/preview.jpg"; };
        eDP-1 = { path = "${homeDir}/.local/share/Steam/steamapps/workshop/content/431960/3408595448/preview.jpg"; };
      };
    };
    widget = {
      battery = { anchor = true; capsule = true; display_mode = "graphic"; };
      bluetooth = { anchor = true; capsule = true; show_label = false; };
      brightness = { anchor = true; capsule = true; };
      clipboard = { anchor = true; capsule = true; };
      clock = { anchor = false; capsule = true; format = "{:%Y-%m-%d %H:%M %a}"; };
      control-center = { anchor = true; glyph = "topology-star-ring-3"; };
      media = { anchor = false; hide_when_no_media = true; max_length = 40; min_length = 0; };
      mini-docker = { anchor = true; capsule = true; type = "8bury/mini-docker:mini-docker"; };
      netcenter = { type = "lfourneen/netcenter:widget"; };
      network = { capsule = true; show_vpn_label = true; vpn_status = "both"; };
      notifications = { anchor = true; capsule = true; hide_when_no_unread = true; };
      session = { anchor = true; capsule = true; };
      summary = {
        hide_unavailable = false;
        show_cpu_details_in_tooltip = true;
        show_download = false;
        show_gpu_temperature = "on";
        show_gpu_usage = "on";
        show_gpu_vram = "on";
        show_upload = false;
        type = "tmelik/system-monitor:summary";
      };
      tray = { drawer = true; drawer_columns = 5; };
      volume = { anchor = false; capsule = true; };
      wallpaper = { anchor = true; capsule = true; };
      workspaces = { focused_output_only = true; hide_when_empty = true; style = "focus_hint"; };
    };
  };

  migrationPython = pkgs.python3.withPackages (ps: [ ps.tomlkit ]);

  # Generate a read-only config directory in the Nix store
  noctaliaConfigDir = pkgs.runCommand "noctalia-config-dir" { } ''
    mkdir -p $out
    cp ${(pkgs.formats.toml {}).generate "noctalia-config.toml" noctaliaConfigObj} $out/config.toml
  '';

in
{
  # Install package
  home.packages = [
    noctaliaPackage
  ];

  # Run under systemd rather than Umbriel's autostart so a crashed or
  # OOM-killed shell is restarted automatically.
  systemd.user.services.noctalia = {
    Unit = {
      Description = "Noctalia shell";
      PartOf = [ "graphical-session.target" ];
      After = [ "graphical-session.target" ];
    };
    Service = {
      ExecStart = "${noctaliaPackage}/bin/noctalia";
      Restart = "on-failure";
      RestartSec = 3;
      # A helper's OOM exit must not stop the shell. A failure of the main
      # process still triggers Restart=on-failure.
      OOMPolicy = "continue";
      MemoryMax = "4G";
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };

  # config.toml is Nix-managed: copy the generated directory on every
  # activation. Home Manager must remove the old Kitty symlink before
  # Noctalia's template can create a writable Kitty config.
  home.activation.setupNoctaliaConfig = inputs.home-manager.lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    TARGET_DIR="$HOME/.config/noctalia"
    STATE_DIR="''${NOCTALIA_STATE_HOME:-''${XDG_STATE_HOME:-$HOME/.local/state}}/noctalia"

    # The saved settings take priority over config.toml. Migrate against the old
    # base before replacing it so later edits to the new setup are preserved.
    run ${lib.getExe migrationPython} ${./migrate-settings.py} "$TARGET_DIR/config.toml" "$STATE_DIR/settings.toml"

    $DRY_RUN_CMD mkdir -p "$TARGET_DIR"
    $DRY_RUN_CMD cp -r --no-preserve=mode "${noctaliaConfigDir}/." "$TARGET_DIR/"
    $DRY_RUN_CMD chmod 644 "$TARGET_DIR/config.toml"
  '';
}
