# gio-view - run imv/mpv on files that arrive as GVfs URIs.
#
# Luciole's administrator mode exposes folders as admin:/// URIs and passes
# those URIs to external applications. imv and mpv only accept filesystem
# paths, so stage a private local copy of the file, run the viewer on it, and
# remove the copy when the viewer exits.

set -u

viewer=${1:-}
if [ "$#" -gt 0 ]; then
  shift
fi

case $viewer in
  imv)
    command=(imv)
    ;;
  mpv)
    command=(mpv --player-operation-mode=pseudo-gui --)
    ;;
  *)
    printf 'gio-view: unsupported viewer: %s\n' "${viewer:-<none>}" >&2
    exit 2
    ;;
esac

if [ "$#" -eq 0 ]; then
  printf 'gio-view: no file given\n' >&2
  exit 2
fi

cache=${XDG_CACHE_HOME:-"$HOME/.cache"}/gio-view
if ! mkdir -p -- "$cache" 2>/dev/null; then
  cache=${TMPDIR:-/tmp}/gio-view-$UID
  mkdir -p -- "$cache" || exit 1
fi
chmod 700 -- "$cache" 2>/dev/null || true
logfile=$cache/gio-view.log
if [ -f "$logfile" ] && [ "$(stat -c %s -- "$logfile" 2>/dev/null || echo 0)" -gt 262144 ]; then
  : >"$logfile"
fi
log() {
  printf '%s %s\n' "$(date '+%F %T')" "$*" >>"$logfile" 2>/dev/null || true
}
log "start viewer=$viewer"
find "$cache" -mindepth 1 -maxdepth 1 -type d -name 'run.*' -mmin +1440 -exec rm -rf -- {} + 2>/dev/null || true

stage=
cleanup() {
  if [ -n "$stage" ]; then
    rm -rf -- "$stage"
  fi
}
trap cleanup EXIT HUP INT TERM

fail() {
  log "fail: $1"
  printf 'gio-view: %s\n' "$1" >&2
  if command -v noctalia >/dev/null 2>&1; then
    noctalia msg notification-show 'Cannot open file' "$1" >/dev/null 2>&1 || true
  fi
  exit 1
}

gjs=$(command -v gjs 2>/dev/null || true)
[ -n "$gjs" ] || fail 'gjs is not installed'
helper="@HELPER@"

decode() {
  # Decode percent escapes; URI path segments never contain literal backslashes.
  printf '%b' "${1//%/\\x}"
}

paths=()
for target in "$@"; do
  case $target in
    admin://*)
      if [ -z "$stage" ]; then
        stage=$(mktemp -d "$cache/run.XXXXXX") || fail 'Could not create a temporary folder'
      fi
      raw=${target%%[?#]*}
      raw=${raw##*/}
      name=$(decode "$raw")
      name=${name//\//_}
      if [ -z "$name" ] || [ "$name" = . ] || [ "$name" = .. ]; then
        name=file
      fi
      dir=$(mktemp -d "$stage/file.XXXXXX") || fail 'Could not create a temporary folder'
      dest=$dir/$name
      if ! output=$("$gjs" "$helper" "$target" "$dest" 2>&1); then
        log "copy failed: $output"
        fail "Could not copy the file out of the administrator location. ($output)"
      fi
      chmod u+rw -- "$dest" 2>/dev/null || true
      paths+=("$dest")
      ;;
    file://*)
      paths+=("$(decode "${target#file://}")")
      ;;
    *)
      paths+=("$target")
      ;;
  esac
done

if [ "${#paths[@]}" -eq 0 ]; then
  fail 'No files to open'
fi

log "run ${command[0]}"
"${command[@]}" "${paths[@]}"
status=$?
log "viewer exit=$status"
exit $status