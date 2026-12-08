{ config, lib, pkgs, ... }:

let
  cfg = config.my.homeGuard;

  settings = pkgs.writeText "home-guard.json" (builtins.toJSON {
    inherit (cfg) user home paths;
  });

  homeGuard = pkgs.writeShellScriptBin "home-guard" ''
    if [ "$(${pkgs.coreutils}/bin/id -u)" -ne 0 ]; then
      exec sudo -- "$0" "$@"
    fi
    exec ${pkgs.python3}/bin/python3 -I ${./home_guard.py} ${settings} "$@"
  '';

in
{
  options.my.homeGuard = {
    # On by default: this is the one layer that also covers agents started
    # outside the DSH desktop launcher (codex/opencode CLI, plain shells).
    enable = lib.mkEnableOption "immutable-flag guard for the home directory" // {
      default = true;
    };

    user = lib.mkOption {
      type = lib.types.str;
      default = config.my.machine.desktopUser;
      description = "Owner the protected paths belong to; the flags are set by root, this only names who is protected.";
    };

    home = lib.mkOption {
      type = lib.types.str;
      default = config.users.users.${cfg.user}.home;
      description = "Home directory the default path list is built from.";
    };

    paths = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        # Irreplaceable data. A directory-level immutable flag makes `rm -rf`
        # fail on every entry instead of unlinking it; it also blocks creating
        # new files there, so `sudo home-guard unlock` before saving something.
        # Deliberately absent: ~/Pictures (Noctalia writes screenshots there),
        # ~/Desktop, ~/Downloads, ~/Projects (high churn, agent workspace).
        #"${cfg.home}/Documents"
        #"${cfg.home}/Videos"
        #"${cfg.home}/Music"

        # Credentials. Lock the files rather than ~/.ssh itself: ssh rewrites
        # known_hosts with temp-file + rename, which a locked directory would
        # block, while a locked key file can still be read by ssh.
        "${cfg.home}/.ssh/id_*"
        "${cfg.home}/.ssh/config"
        "${cfg.home}/.ssh/authorized_keys"
        "${cfg.home}/.config/sops/age/keys.txt"
      ];
      description = ''
        Absolute home or explicit persistent paths to keep immutable. Globs
        match within each directory, and missing paths are skipped.
        Directories stop accepting new entries while locked; lock files instead
        when that matters.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ homeGuard ];

    systemd.services.home-guard = {
      description = "Apply immutable flags to protected paths under ${cfg.home}";
      wantedBy = [ "multi-user.target" ];
      after = [ "local-fs.target" ];
      requires = [ "local-fs.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = "${homeGuard}/bin/home-guard lock";
    };
  };
}
