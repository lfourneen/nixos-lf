{ lib, pkgs, ... }:

let
  enabled = "%S/waywallen/enabled";
  systemctl = "${pkgs.systemd}/bin/systemctl --user";

  # waywallen remembers the last wallpaper as a *library item id*
  # (~/.config/waywallen/config.toml `last_wallpaper`). When that item later
  # disappears (its file was renamed or deleted), startup restore aborts with
  # "wallpaper '<id>' not found" and paints nothing -> black desktop; upstream
  # has no fallback. Repair any id that no longer maps to an existing file
  # before the daemon reads its config, so its own restore always has a valid
  # target. Valid ids are left untouched, so the last applied wallpaper is
  # preserved. Upstream display recall passes the saved ID to apply_wallpaper,
  # which returns WallpaperNotFound for a removed library item.
  waywallenFallbackWallpaper = ""; # basename to prefer; "" = any video
  waywallenFixRestore = pkgs.writeText "waywallen-fix-restore.py" ''
    import os, re, sqlite3, sys

    home = os.environ.get("HOME", "")
    cfg = os.path.join(home, ".config/waywallen/config.toml")
    db = os.path.join(home, ".local/share/waywallen/waywallen-v2.db")
    preferred = "${waywallenFallbackWallpaper}"

    if not (os.path.isfile(cfg) and os.path.isfile(db)):
        sys.exit(0)

    con = sqlite3.connect(db)
    rows = list(con.execute(
        "SELECT i.id, i.path, l.path, i.type"
        "  FROM item i JOIN library l ON i.library_id = l.id"))
    con.close()

    present = []
    for iid, ipath, lpath, itype in rows:
        if os.path.exists(os.path.join(lpath, ipath)):
            present.append((str(iid), ipath, itype))

    def pick():
        if preferred:
            for iid, ipath, itype in present:
                if itype == "video" and (os.path.basename(ipath) == preferred or ipath == preferred):
                    return iid
        for iid, ipath, itype in present:
            if itype == "video":
                return iid
        return present[0][0] if present else None

    valid = set(iid for iid, _, _ in present)
    text = open(cfg, "r", encoding="utf-8").read()
    chosen = []

    def repl(m):
        val = m.group(1)
        if val in valid:
            return m.group(0)
        if not chosen:
            chosen.append(pick())
        if chosen[0] is None:
            return m.group(0)
        return 'last_wallpaper = "' + chosen[0] + '"'

    new = re.sub(r'last_wallpaper *= *"([^"]*)"', repl, text)
    if new != text:
        with open(cfg + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(new)
        os.replace(cfg + ".tmp", cfg)
        sys.stderr.write("waywallen: stale last_wallpaper -> " + str(chosen[0]) + "\n")
  '';

in
{
  home.packages = [ pkgs.waywallen ];

  # sd-switch would restart an active legacy daemon under the new name's
  # semantics, turning the old unconditional autostart into a saved opt-in.
  home.activation.stopLegacyWaywallen = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    if [[ -v oldGenPath && -L "$oldGenPath/home-files/.config/systemd/user/graphical-session.target.wants/waywallen.service" ]]; then
      (
        export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/$UID}"
        if ${systemctl} is-active --quiet waywallen.service; then
          run ${systemctl} stop waywallen.service
        fi
      )
    fi
  '';

  # Only an explicit stop should forget the choice. Keep this process-free
  # switch out of both the session teardown and shutdown of the user manager
  # (including the stop of app.slice). The renderer shuts down normally.
  systemd.user.services.waywallen = {
    Unit = {
      Description = "Waywallen wallpaper switch";
      DefaultDependencies = false;
      Wants = [ "waywallen-daemon.service" ];
    };
    Service = {
      Type = "oneshot";
      RemainAfterExit = true;
      Slice = "-.slice";
      StateDirectory = "waywallen";
      ExecStart = "${pkgs.coreutils}/bin/touch ${enabled}";
      ExecStop = "${pkgs.coreutils}/bin/rm -f ${enabled}";
    };
  };

  # Restore the switch even for a text login, and pull the renderer back
  # in when a new graphical session starts in the same user manager.
  systemd.user.services.waywallen-restore = {
    Unit = {
      Description = "Restore the local Waywallen setting";
      ConditionPathExists = enabled;
      After = [ "graphical-session.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${systemctl} start waywallen.service";
    };
    Install.WantedBy = [ "default.target" "graphical-session.target" ];
  };

  systemd.user.services.waywallen-daemon = {
    Unit = {
      Description = "Waywallen wallpaper daemon (tray, no GUI)";
      PartOf = [ "graphical-session.target" "waywallen.service" ];
      After = [ "graphical-session.target" "waywallen.service" ];
      ConditionPathExists = enabled;
    };
    Service = {
      ExecCondition = "${systemctl} is-active --quiet graphical-session.target";
      # Best effort: a failed repair must not keep the daemon down, so the
      # leading '-' makes systemd log the exit code but continue.
      ExecStartPre = [ "-${pkgs.python3}/bin/python3 ${waywallenFixRestore}" ];
      ExecStart = "${pkgs.waywallen}/bin/waywallen --no-ui";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
