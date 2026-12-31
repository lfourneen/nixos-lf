{ config, ... }:

{
  _module.args.agentReadOnlyPaths = map (path: "${config.home.homeDirectory}/${path}") [
    ".ssh"
    ".gnupg"
    ".aws"
    ".config/sops"
    ".agents"
    ".codex"
    ".config/opencode/skills"
  ];

  imports = [
    # Folders
    ./firefox

    # Files
    #./antigravity.nix
    ./brush.nix
    ./chatgpt.nix
    ./easyeda-bridge.nix
    ./llm.nix
    ./opencode.nix
    ./onlyoffice.nix
    #./vscode.nix
    ./waywallen.nix
    #./zed-editor.nix
  ];
}
