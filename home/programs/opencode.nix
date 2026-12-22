{ agentReadOnlyPaths, config, inputs, lib, pkgs, ... }:

let
  agents = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system};
  allow = action: { inherit action; resource = "*"; effect = "allow"; };
  protect = path: map (resource: { action = "edit"; inherit resource; effect = "deny"; })
    [ path "${path}/*" ];

in
{
  programs.opencode = {
    enable = true;
    package = agents.opencode;
    mutableSettings = true;
    settings.permissions = map allow [ "shell" "external_directory" "edit" ]
      ++ lib.concatMap protect agentReadOnlyPaths;
  };

  home.packages = [ agents.opencode-desktop ];

  # Desktop discovers the matching CLI through its service state file.
  # Start the same server at login so the first window can reuse it.
  systemd.user.services.opencode = {
    Unit = {
      Description = "OpenCode background service";
      PartOf = [ "graphical-session.target" ];
      After = [ "graphical-session.target" ];
    };
    Service = {
      Environment = "OPENCODE_CONFIG=${config.home.sessionVariables.OPENCODE_CONFIG}";
      ReadOnlyPaths = map (path: "-${path}") agentReadOnlyPaths;
      ExecStart = "${config.programs.opencode.package}/bin/opencode serve --service --hostname 127.0.0.1";
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
}
