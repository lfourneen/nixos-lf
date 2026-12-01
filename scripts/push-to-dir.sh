#!/usr/bin/env bash

# Copy the local flake and its build inputs into the deployment directory.

set -euo pipefail
umask 077

die() {
  echo "❌ $*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: scripts/push-to-dir.sh

Copy the local configuration to /etc/nixos.

Environment: DEST_DIR, SUDO
EOF
}

for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $arg" ;;
  esac
done

SRC_REAL="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
DEST_DIR="${DEST_DIR:-/etc/nixos}"
[[ "$DEST_DIR" = /* ]] || die "DEST_DIR must be an absolute path: $DEST_DIR"
DEST_REAL="$(realpath -m -- "$DEST_DIR")"
[[ "$DEST_REAL" = "$(realpath -ms -- "$DEST_DIR")" ]] || die "destination contains a symlink: $DEST_DIR"
[[ "$DEST_REAL" != / && "$(dirname -- "$DEST_REAL")" != / ]] \
  || die "refusing a top-level system directory as destination: $DEST_REAL"
if [[ "$DEST_REAL" = "$SRC_REAL" || "$DEST_REAL" = "$SRC_REAL/"* || "$SRC_REAL" = "$DEST_REAL/"* ]]; then
  die "destination overlaps the source ($SRC_REAL): $DEST_REAL"
fi

payload=(home overlays system tests scripts maintenance local-data flake.nix flake.lock .sops.yaml)
for input in "${payload[@]}" local-data/dns-blocklist.txt.xz; do
  [[ -e "$SRC_REAL/$input" ]] || die "$SRC_REAL/$input is missing"
done

if [[ "$DEST_REAL" = /etc/nixos ]]; then
  if (( EUID != 0 )); then
    read -r -a SUDO_CMD <<< "${SUDO-sudo}"
    (( ${#SUDO_CMD[@]} )) || die "$DEST_REAL requires root"
    exec "${SUDO_CMD[@]}" -- env DEST_DIR="$DEST_REAL" bash "$SRC_REAL/scripts/push-to-dir.sh"
  fi
  exec 9>/run/lock/nixos-lf-deploy.lock
  flock -n 9 || die "another copy or rebuild is using $DEST_REAL"
fi

command -v rsync >/dev/null 2>&1 || die "rsync is required"
install -d -m 700 -- "$DEST_REAL"
cd -- "$SRC_REAL"
echo "📂 Copying $SRC_REAL to $DEST_REAL ..."
if ! rsync -rltpx --safe-links --delete-delay --modify-window=-1 --chmod=D700,F600 \
  --exclude='.git/' --exclude='.direnv/' --exclude='.nix-cache/' \
  --exclude='result' --exclude='result-*' --exclude='__pycache__/' \
  --exclude='*.pyc' --exclude='*.swp' --exclude='*~' --exclude='*.bak' \
  --exclude='*.key' --exclude='*.agekey' --exclude='keys.txt' \
  --exclude='.DS_Store' -- "${payload[@]}" "$DEST_REAL/"; then
  die "copy failed: $DEST_REAL"
fi
echo "✅ Copied configuration to $DEST_REAL."
