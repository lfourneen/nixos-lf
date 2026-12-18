{ config, inputs, pkgs, ... }:

let
  agents = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system};

in
{
  programs.opencode = {
    enable = true;
    package = agents.opencode;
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
      ExecStart = "${config.programs.opencode.package}/bin/opencode serve --service --hostname 127.0.0.1";
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
}
