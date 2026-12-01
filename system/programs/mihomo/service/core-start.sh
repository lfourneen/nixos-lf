set -eu
umask 077

runtime=/run/clash-verge-rev
state=/run/proxy-mode
core_dir="$runtime/core"
core_sock="$core_dir/mihomo.sock"
data_dir=/var/lib/clash-core

# The coordinator grants a snapshot through its boot-scoped proxy intent. The
# service can only use that snapshot and only in the fixed core namespace.
if ! @python@ -c 'import os,sys; sys.exit(os.stat("/proc/self/ns/net").st_ino != os.stat(sys.argv[1]).st_ino)' @namespacePath@; then
  echo "Mihomo must start inside the managed network namespace" >&2
  exit 78
fi
if [ "$(cat "$state/intent" 2>/dev/null || true)" != proxy ]; then
  echo "Mihomo requires current proxy intent" >&2
  exit 78
fi

install -d -m 0750 -o clash-core -g clash-core "$core_dir" "$data_dir"
# Handle writable cache paths as their eventual owner so that no
# cache-controlled path is opened with the privileges used for staging.
setpriv --reuid=clash-core --regid=clash-core --clear-groups \
  --bounding-set=-all --inh-caps=-all --ambient-caps=-all --no-new-privs \
  sh -c 'umask 077; mkdir -p "$1/proxies"; touch "$1/cache.db"' sh "$data_dir"

@python@ @stageTool@ stage @stageSettings@
LF_CONTROLLER_SNAPSHOT=$(cat "$state/authorized-config")
export LF_CONTROLLER_SNAPSHOT

exec setpriv --reuid=clash-core --regid=clash-core --clear-groups \
  --inh-caps=+net_admin,+net_raw --ambient-caps=+net_admin,+net_raw \
  --bounding-set=-all,+net_admin,+net_raw --no-new-privs \
  @core@ -d "$runtime/effective" -f "$runtime/effective/clash-verge.yaml" -ext-ctl-unix "$core_sock"
