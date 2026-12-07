# local-data — generated build inputs

This directory holds generated build inputs produced by helper scripts in `scripts/`. The DNS blocklist snapshot is tracked in Git so flake evaluation gets the exact same input as the working tree, while other generated files are ignored unless listed in `.gitignore`.

## What lives here

| File | Produced by | Used by |
| --- | --- | --- |
| `dns-blocklist.txt.xz` | `scripts/refresh-dns-blocklist.py` | `system/config/network/dns/blocklist.nix` (one immutable domain file for `dnsmasq` rules and the managed core's DNS/dial filter) |

`dns-blocklist.txt.xz` is the merged, deduplicated domain list behind the DNS blocklist—one lowercase name per line, combining every upstream listed in the header of `system/config/network/dns/blocklist.nix` (so its size tracks those upstreams). Every system build uses this checked-in snapshot directly.

## Regenerating

From the repository root:

```sh
./scripts/refresh-dns-blocklist.py          # fetch upstreams, rewrite data + header
./scripts/refresh-dns-blocklist.py --check  # report drift, write nothing
```

Refreshes are manual by design: nothing is fetched during builds or at runtime, guaranteeing that every build uses the exact list you reviewed and committed. Re-run the refresh whenever `--check` reports drift.

## Why the file must exist on the build host

Because `system/config/network/dns/blocklist.nix` reads this file directly, `scripts/push-to-dir.sh` copies `local-data/` into `/etc/nixos` alongside `home/`, `overlays/`, and `system/`—otherwise `nixos-rebuild --flake /etc/nixos#lfour` would fail evaluation with a pointer back here. Run `scripts/push-to-dir.sh` from your checkout before rebuilding `/etc/nixos#lfour`; the script refuses to start if the snapshot is missing, so an incomplete tree can't reach the evaluator.

Git-backed flake evaluation only sees tracked files, so after refreshing the snapshot, stage both the updated file and its header before running flake checks or committing—that way `.#lfour` and `.#checks` both pick up the new list.
