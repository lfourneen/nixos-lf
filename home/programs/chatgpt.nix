{ agentReadOnlyPaths, config, inputs, lib, pkgs, ... }:

let
  agents = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system};
  codexConfig = config.home.file.".codex/config.toml".source;

in
{
  home.packages = [ agents.chatgpt ];

  programs.codex = {
    enable = true;
    package = agents.codex;
    enableMcpIntegration = true;
    settings = {
      approval_policy = "on-request";
      approvals_reviewer = "auto_review";
      default_permissions = "development";
      permissions.development = {
        network.enabled = true;
        filesystem = lib.genAttrs agentReadOnlyPaths (_: "read") // {
          ":root" = "write";
          # Avoid bwrap creating missing mount points under the root-owned /.
          "/.git" = "write";
          "/.agents" = "write";
          "/.codex" = "write";
          "/.aws" = "write";
        };
      };

      mcp_servers = {
        mcp-nixos = {
          command = "mcp-nixos";
        };
      };
    };
  };

  # Keep project trust writable across activations (home-manager#9397).
  home.file.".codex/config.toml".enable = lib.mkForce false;

  home.activation.codex-config = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    target="$HOME/.codex/config.toml"
    base=${codexConfig}
    run mkdir -p "$HOME/.codex"
    if [ -e "$target" ] || [ -L "$target" ]; then
      if [ -z "''${DRY_RUN:-}" ]; then
        tmp=$(mktemp "$target.XXXXXX")
        ${pkgs.yq-go}/bin/yq eval-all -p toml -o toml \
          '. as $i ireduce ({}; . * $i) | del(.sandbox_mode, .sandbox_workspace_write)' \
          "$target" "$base" > "$tmp"
        mv -f "$tmp" "$target"
      fi
    else
      run cp "$base" "$target"
    fi
    run chmod 600 "$target"
  '';
}
