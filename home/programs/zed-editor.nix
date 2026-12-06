{ config, lib, osConfig, pkgs, ... }:

let
  # The extension list and settings below are only a starting reference.
  # They are used once, when Zed's settings.json does not exist yet.
  extensions = [
    # Languages & Frameworks
    "assembly"
    "csharp"
    "lua"
    "nix"
    "qml"
    "verilog"
    "vhdl"

    # Web
    "html"
    "xml"

    # Build & Tooling
    "dockerfile"
    "make"
    "meson"
    "neocmake"

    # Docs, Data & Markup
    "asciidoc"
    "latex"
    "markdown-oxide"
    "matlab"
    "toml"

    # Snippets
    "csharp-snippets"
    "go-snippets"
    "html-snippets"
    "javascript-snippets"
    "latex-snippets"
    "python-snippets"
    "react-typescript-snippets"
    "rust-snippets"
    "typescript-snippets"

    # Git
    "git-firefly"

    # Themes & Icons
    "github-dark-default"
    "material-icon-theme"

    # MCP servers
    "mcp-server-context7"
    "mcp-server-github"
    "mcp-server-playwright"
  ];

  settings = {
    vim_mode = true;

    calls = {
      mute_on_join = true;
    };

    agent_ui_font_family = "Maple Mono NF CN";
    buffer_font_family = "Maple Mono NF CN";

    terminal = {
      font_family = "Maple Mono NF CN";
    };

    collaboration_panel = {
      dock = "left";
    };

    agent = {
      default_model = {
        provider = "deepseek";
        model = "deepseek-flash";
        enable_thinking = true;
        effort = "max";
      };
      sidebar_side = "right";
      dock = "right";
      favorite_models = [ ];
      model_parameters = [ ];
    };

    git_panel = {
      dock = "left";
      entry_primary_click_action = "file_diff";
    };

    project_panel = {
      dock = "left";
    };

    bottom_dock_layout = "left_aligned";

    icon_theme = "Material Icon Theme";

    telemetry = {
      diagnostics = false;
      metrics = false;
      anthropic_retention = false;
    };

    theme = {
      mode = "dark";
      light = "Ayu Light";
      dark = "GitHub Dark Default";
    };

    languages = {
      Nix = {
        # Use nixd only; the nix extension also probes for `nil` otherwise.
        language_servers = [
          "nixd"
          "!nil"
        ];
      };
    };
  } // lib.optionalAttrs (!osConfig.my.proxy.transparentApplications) {
    proxy = "127.0.0.1:${toString osConfig.my.machine.ports.gostHttp}";
  };

  initialSettings = settings // {
    auto_install_extensions = lib.genAttrs extensions (_: true);
  };

  initialSettingsFile =
    (pkgs.formats.json { }).generate "zed-initial-settings.json" initialSettings;

  zedConfigDir = "${config.xdg.configHome}/zed";

in
{
  programs.zed-editor = {
    enable = true;
    package = pkgs.unstable.zed-editor;

    # Intentionally no userSettings/extensions here: the module would merge
    # them into settings.json on every activation and override user edits.
  };

  # Seed a writable settings.json on first install. Once the file exists it is
  # the source of truth and Home Manager leaves it untouched.
  home.activation.zed-settings-init = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    target=${lib.escapeShellArg "${zedConfigDir}/settings.json"}
    if [[ ! -e "$target" ]]; then
      run mkdir -p ${lib.escapeShellArg zedConfigDir}
      run install -m 600 ${lib.escapeShellArg initialSettingsFile} "$target"
    fi
  '';

  # Nix language server (nixd) required by Zed's Nix extension.
  home.packages = [ pkgs.nixd ];
}
