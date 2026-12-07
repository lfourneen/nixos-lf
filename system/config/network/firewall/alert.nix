{ pkgs, ... }:

{
  # Report a failed owner. The alarm files distinguish enforcement health from
  # DNS availability; repair stays a separate opt-in unit.
  #
  # `%i` is only expanded by systemd on the ExecStart command line, not inside a
  # `script` file (NixOS writes `script` to a standalone script), so the instance
  # is passed as an argument and read back as `$1`.
  systemd.services."netsec-alert@" = {
    description = "Report a network health failure in %i";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.writeShellScript "netsec-alert" ''
        set -eu
        unit="$1"
        ${pkgs.python3}/bin/python3 ${./alerts.py} set "$unit" 'systemd unit failed'
        if ${pkgs.gnugrep}/bin/grep -Fxq "$unit" /run/netsec/dns-failed 2>/dev/null; then
          ${pkgs.systemd}/bin/systemd-cat -t netsec-alert -p warning ${pkgs.coreutils}/bin/echo \
            "netsec-alert: DNS unit $unit failed (journalctl -u $unit)"
          exit 0
        fi
        ${pkgs.systemd}/bin/systemd-cat -t netsec-alert -p err ${pkgs.coreutils}/bin/echo \
          "netsec-alert: unit $unit failed -- network enforcement may be off (journalctl -u $unit)"
        ${pkgs.util-linux}/bin/wall "NETSEC ALERT: $unit failed -- the network may be unenforced (journalctl -u netsec-alert)" || true
      ''} %i";
    };
  };
}

