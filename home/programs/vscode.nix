{ config, lib, pkgs, ... }:

let
  vscode = pkgs.unstable.vscode;
in
{
  # Use the same launcher when ~/.local/bin precedes the system profile.
  home.file.".local/bin/code".source = lib.getExe config.programs.vscode.package;

  programs.vscode = {
    enable = true;
    mutableExtensionsDir = false;

    # Let Electron choose its graphics backend. Forcing Vulkan can produce
    # transparent windows on NVIDIA Wayland even when WebGPU reports success.
    package = pkgs.runCommand "vscode-launcher-${vscode.version}" {
      inherit (vscode) meta version;
      nativeBuildInputs = [ pkgs.makeWrapper ];
    } ''
      mkdir -p "$out"
      ln -s ${vscode}/share "$out/share"
      ln -s ${vscode}/lib "$out/lib"
      # Electron already selects Wayland and text-input-v3 on this desktop.
      # Skip nixpkgs' extra Chromium switches, which the Code CLI warns about.
      makeWrapper ${lib.getExe vscode} "$out/bin/code" \
        --unset NIXOS_OZONE_WL \
        --add-flags "--disable-telemetry" \
        --add-flags "--disable-extension=GitHub.copilot" \
        --add-flags "--disable-extension=GitHub.copilot-chat" \
        --add-flags "--disable-extension=TypeScriptTeam.jsts-chat-features"
    '';

    argvSettings = {
      enable-crash-reporter = false;
      password-store = "gnome-libsecret";
    };

    profiles.default = {
      enableUpdateCheck = false;
      enableExtensionUpdateCheck = false;

      userSettings = {
        "chat.disableAIFeatures" = true;
        "chat.agent.enabled" = false;
        "chat.agentsControl.enabled" = "hidden";
        "chat.viewSessions.enabled" = false;
        "chat.mcp.access" = "none";
        "chat.plugins.enabled" = false;
        "chat.customizations.marketplace.enabled" = false;
        "chat.copilotCliCommand.enabled" = false;
        "chat.customizations.copilotConnectors.enabled" = false;
        "chat.editor.preferCopilotHarness" = false;
        "chat.agentHost.experimental.prewarmSessions" = false;
        "chat.agentHost.ahpJsonlLoggingEnabled" = false;
        "workbench.settings.showAISearchToggle" = false;

        "telemetry.telemetryLevel" = "off";
        "telemetry.feedback.enabled" = false;
        "workbench.enableExperiments" = false;
        "workbench.settings.enableNaturalLanguageSearch" = false;
        "workbench.cloudChanges.autoResume" = "off";
        "workbench.experimental.cloudChanges.autoStore" = "off";
        "extensions.autoUpdate" = "off";
        "extensions.ignoreRecommendations" = true;
        "update.showReleaseNotes" = false;

        # Avoid background network requests and tool downloads.
        "npm.fetchOnlinePackageInfo" = false;
        "js/ts.tsserver.automaticTypeAcquisition.enabled" = false;
        "json.schemaDownload.enable" = false;
        "go.toolsManagement.autoUpdate" = false;
        "go.toolsManagement.checkForUpdates" = "off";
        "go.survey.prompt" = false;
        "python.experiments.enabled" = false;

        # Keep Wasm highlighting independent of the experimental GPU renderer.
        "editor.experimentalGpuAcceleration" = "off";
        "editor.textMateWebAssembly" = true;
        "editor.minimap.enabled" = false;
        "workbench.startupEditor" = "none";
        "window.restoreWindows" = "none";
        "workbench.secondarySideBar.defaultVisibility" = "hidden";
        "cmake.configureOnOpen" = false;
        "files.watcherExclude" = {
          "**/.nix-cache/**" = true;
          "**/.direnv/**" = true;
          "**/.venv/**" = true;
          "**/__pycache__/**" = true;
          "**/target/debug/**" = true;
          "**/target/release/**" = true;
          "**/CMakeFiles/**" = true;
        };

        "editor.fontFamily" = "'Maple Mono NF CN', medium";
        "editor.fontSize" = 16;
        "workbench.colorTheme" = "Tokyo Night";
        "markdown-preview-enhanced.previewTheme" = "github-dark.css";
        "git.enableSmartCommit" = true;
        "git.suggestSmartCommit" = true;
      };

      extensions = with pkgs.vscode-extensions; [
        # C/C++ & Build
        mesonbuild.mesonbuild
        ms-vscode.cmake-tools
        ms-vscode.cpptools
        ms-vscode.makefile-tools

        # Python
        ms-python.debugpy
        ms-python.python
        ms-python.vscode-pylance

        golang.go
        jnoortheen.nix-ide
        james-yu.latex-workshop
        mhutchie.git-graph
        shd101wyy.markdown-preview-enhanced
        enkia.tokyo-night
      ];
    };
  };
}
