# scripts

English | [简体中文](README_CN.md)

These helper scripts maintain the repository—syncing and rebuilding the flake, refreshing DNS data, running network checks, benchmarking, validating the maintenance ledger, migrating VM ownership, enrolling TPM2 keyslots, and managing the root-only Age identity.

Run them from the repository root. They rely on Bash, coreutils, findutils, `rsync`, `util-linux` (`flock`), Nix, and Python 3 (standard library only). Note that `/etc/nixos/scripts` is just a `0600` build-input snapshot, so always invoke scripts from your working checkout instead.

| Script | Purpose |
| --- | --- |
| `rebuild-deployed.sh` | Rebuild the deployed flake under the deployment lock |
| `push-to-dir.sh` | Sync local build inputs to `/etc/nixos` |
| `sync-to-git.sh` | Copy `/etc/nixos` into a private Git checkout without overwriting it |
| `refresh-dns-blocklist.py` | Fetch, validate, and publish the DNS blocklist snapshot and manifest |
| `verify-network.py` | Run component checks and archive exact inputs and outputs |
| `network-benchmark.py` | Measure controlled HTTP throughput and network latency by layer |
| `check-maintenance.py` | Validate the maintenance ledger against files, `flake.lock`, and network sources |
| `libvirt-qemu-migrate.sh` | Hand ownership of VM images and state to the unprivileged QEMU user |
| `system-age-key.py` | Create or adopt the root-only Age identity for system secrets |
| `tpm2-enroll.sh` | Rebind the root and swap LUKS2 TPM2 keyslots (no PCR binding by default) |
| `usbguard-policy-migrate.py` | Copy an existing USBGuard policy into private persistent storage |

## push-to-dir.sh

Run from the repository root:

```sh
./scripts/push-to-dir.sh
sudo bash scripts/rebuild-deployed.sh switch
```

The first command uses local `rsync` to copy the flake files, `.sops.yaml`, and `home/`, `overlays/`, `system/`, `tests/`, `scripts/`, `maintenance/`, and `local-data/`—cleaning up stale files inside those trees while leaving `/etc/nixos`'s mount and other top-level entries intact. The second evaluates, builds, and activates the system under the same deployment lock.

Set `DEST_DIR` to another absolute path if you want a disposable copy, or set `SUDO` to use a different privilege wrapper instead of `sudo` when writing to `/etc/nixos`.

## USBGuard policy

USBGuard reads device rules from root-owned `/persist/usbguard/rules.conf` (mode `0600`, inside a `0700` directory). Nix declares the service settings and policy path, while hardware identifiers stay in that private file—keep a private backup outside Git.

### Migrate an existing policy

If an older NixOS setup already supplies store-backed USBGuard rules, copy them over before the first switch:

```sh
sudo python3 scripts/usbguard-policy-migrate.py
```

The helper finds the daemon config via `usbguard.service`'s `-c` flag and copies its `RuleFile` without printing any rules (the service can be stopped, as long as its unit is installed, and an existing private policy is left untouched; activation runs this adoption before replacing `/etc`). If USBGuard hasn't been configured yet, follow the fresh setup below instead.

### Enable USBGuard for the first time

1. Plug in the trusted keyboard, mouse, hubs, and dev devices you need right away, and unplug anything that shouldn't make the initial allowlist (`generate-policy` captures every connected device, so review its output before enabling the service).
2. Create the private directory and generate the initial policy using this flake's USBGuard package (no running daemon or global CLI needed; it refuses to overwrite an existing file):

   ```sh
   sudo install -d -m 0700 -o root -g root /persist/usbguard
   sudo nix shell .#nixosConfigurations.lfour.pkgs.usbguard --command sh -c 'set -euC; umask 077; usbguard generate-policy > /persist/usbguard/rules.conf'
   sudoedit /persist/usbguard/rules.conf
   ```

   Keep only the devices you actually want. Generated rules include descriptor hashes and interface constraints—avoid replacing them with broad vendor-only or unconditional `allow` rules (keep in mind that descriptor matching doesn't authenticate the physical device; check the [upstream rule language](https://usbguard.github.io/documentation/rule-language) when editing attributes).
3. Deploy, build, and switch using the [push-to-dir.sh](#push-to-dirsh) commands. The USBGuard module is already imported, so make sure you have a local console and your input devices covered in the reviewed policy on first switch.
4. Confirm the service is running and your devices are allowed:

   ```sh
   sudo systemctl status usbguard.service
   sudo usbguard list-devices
   ```

The module allows devices already attached when the daemon starts and applies the policy to anything plugged in afterward, blocking unmatched new devices. Use the commands below for future additions rather than regenerating the initial policy (which would wipe earlier choices).

### Add a device or a custom rule

Because the CLI uses raw IPC restricted to administrators here, the commands below need `sudo` (active local users can still query over desktop D-Bus, while D-Bus changes prompt for admin auth).

1. Plug in the device and grab its ID:

   ```sh
   sudo usbguard list-devices --blocked
   ```

   Verify vendor/product, serial, hash, and interfaces against your hardware (`42` below is just an example).
2. Allow it temporarily and test that it works:

   ```sh
   sudo usbguard allow-device 42
   ```

3. Once verified, save the device authorization permanently:

   ```sh
   sudo usbguard allow-device --permanent 42
   sudo usbguard list-rules
   ```

   This updates both the live policy and `/persist/usbguard/rules.conf` with no rebuild or daemon restart required. Unplug and replug the device to confirm the rule still matches (device IDs can change on reconnect or daemon restart).

For a custom rule, swap the example attributes for your device's actual values (`equals` requires an exact match of the full interface set):

```sh
sudo usbguard append-rule 'allow id 1234:5678 serial "DEVICE_SERIAL" with-interface equals { ff:00:00 }'
```

`append-rule` persists by default (`--temporary` keeps it in memory). Because rules are evaluated top-to-bottom on first match, an earlier `block`, `reject`, or broader `allow` rule will shadow later rules—check the order with `list-rules` first.

### Revoke an authorization

Device IDs (`list-devices`) and rule IDs (`list-rules`) are separate numbers. Find and remove the matching rule, then block the connected device too (`17` and `42` are examples):

```sh
sudo usbguard list-rules
sudo usbguard remove-rule 17
sudo usbguard block-device 42
```

Removing the rule updates the saved policy, and blocking cuts current access (check for any other matching allow rules as well). Keep device identifiers in the private policy rather than `services.usbguard.rules` so they don't end up in the Nix store.

## tpm2-enroll.sh

Rebinds the TPM2 keyslots on the root and swap LUKS2 containers (`/dev/disk/by-partlabel/disk-main-nixos` and `/dev/disk/by-partlabel/disk-main-swap` by default, or pass custom device paths as arguments). By default it binds to no PCRs so auto-unlock survives kernel, initrd, firmware, and BIOS updates; run as root and enter each container's existing LUKS passphrase when prompted:

```sh
sudo ./scripts/tpm2-enroll.sh
```

Set `TPM2_PCRS=7` if you want to bind to PCR 7 instead. PCR 7 tracks the Secure Boot policy and stays stable across NixOS upgrades (changing only on Secure Boot policy or firmware changes), whereas PCRs 0 and 1 track firmware code/config and break auto-unlock after firmware or BIOS updates. Without PCR binding, the TPM still ties the disk to this machine, though any OS booted on it can unseal the volume—enable Secure Boot with PCR 7 or a measured UKI if you need boot-chain verification.

## sync-to-git.sh

Copies `SRC_DIR` (normally `/etc/nixos`) into a private checkout—defaulting to `~/Projects/Nix/nixos-<timestamp>` with mode `0700`—while preserving permissions, symlinks, and timestamps so secrets stay private and executables stay executable. If the destination already exists and isn't empty, it refuses unless `--force` is passed (which moves the old directory to `<destination>.backup-<timestamp>` first; it never deletes a Git repository):

```sh
./scripts/sync-to-git.sh
./scripts/sync-to-git.sh --force
```

| Variable | Meaning |
| --- | --- |
| `SRC_DIR` | Source tree; default `/etc/nixos` |
| `DEST_BASE` | Parent for the timestamped destination; default `$HOME/Projects/Nix` |
| `DEST_DIR` | Explicit destination instead of a timestamped name |
| `SUDO` | Privilege prefix; empty copies unprivileged |

## refresh-dns-blocklist.py

Fetches the configured upstream lists, validates every name, deduplicates them, and writes the compressed snapshot, manifest, and generated header in `system/config/network/dns/blocklist.nix`. Builds validate the snapshot against the manifest so malformed or mismatched data fails the build instead of producing a partial filter.

```sh
./scripts/refresh-dns-blocklist.py
./scripts/refresh-dns-blocklist.py --check
./scripts/refresh-dns-blocklist.py --check --fetch
./scripts/refresh-dns-blocklist.py --offline
```

| Option | Behavior |
| --- | --- |
| no option | Fetch, validate, and publish the new data, manifest, and header |
| `--check` | Verify the committed data, manifest, and header; write nothing |
| `--check --fetch` | Also compare the committed data with the upstream sources |
| `--offline` | Rebuild the manifest and header from the committed snapshot |
| `--accept-large-change` | Publish a change above the review thresholds |
| `--json` | Print the result as JSON |

Exit codes are `0` for consistent or published data, `1` for drift or a refused large change, and `2` for invalid input. Downloads enforce HTTPS across redirects, a host allowlist, a per-attempt wall-clock deadline, and a size cap; transient transport failures and truncated bodies are retried up to three times before the refresh is refused. Publication uses a writer lock and rollback journal (subsequent refreshes recover interrupted writes, and verification rejects unfinished publications), and protected infrastructure domains are blocked from entering the snapshot.

## verify-network.py

Runs the checks for selected network components from `system/config/network/maintenance/sources.json` (`browser-isolation`, `mihomo-service`, `controlled-source`, `dns`, `firefox`, `firewall`, `gost`, `link-identity`, `mihomo`, `sing-tun`, `socks`, and `tailscale`) and archives exact inputs and outputs:

```sh
./scripts/verify-network.py --plan --component dns
./scripts/verify-network.py --component dns --component firewall
./scripts/verify-network.py --all
./scripts/verify-network.py --component dns --frozen
```

Evidence defaults to `audit/validation/<timestamp>` (mode `0700`), containing `results.json`, per-check logs, the lockfile, and a manifest recording commit, working-tree diff, build inputs (failing if untracked build inputs exist unless `--allow-untracked` is passed), lock hash, package versions, and every check's derivation and output.

The tool evaluates the selected checks together and builds the recorded derivations, with input checks around evaluation and at the end of the run. Small regression checks use up to two workers when available memory and CPU allow it. Each worker limits Nix to a single build job, and VM and other heavy checks run one at a time. The archive retains each check's verdict, build kind, and log in either case.

| Option | Meaning |
| --- | --- |
| `--component NAME` | Select a component; repeat for more than one |
| `--all` | Select every component |
| `--plan` | Print the selected components and checks without running them |
| `--archive DIR` | Write evidence to a specific directory |
| `--online` | Allow checks that need the network |
| `--timeout SECONDS` | Per-check timeout |
| `--allow-untracked` | Include untracked build inputs by running from a private copy when they are present |
| `--runtime-verification` | Also require fresh successful `nftables` JSON for the active boot and policy |
| `--frozen` | Copy the exact input to a private temporary directory and run from it |

## network-benchmark.py

Measures controlled network workloads under the active policy:

```sh
./scripts/network-benchmark.py serve --bind 127.0.0.1 --port 18094
./scripts/network-benchmark.py measure --url http://127.0.0.1:18094 --samples 20
./scripts/network-benchmark.py layers --name origin.example.test --address 192.0.2.10 --samples 20
./scripts/network-benchmark.py snapshot --tool system/programs/mihomo/service/mihomo-stage.py
```

`serve` starts a loopback HTTP fixture, and `measure` reports P50/P95 time-to-first-byte and total time, connections per second, bulk throughput, and client CPU/RSS over a native or explicit-proxy path.

`layers` requires `dig`, `ping`, and a controlled HTTPS origin (swap in the origin's real DNS name and IPv4/IPv6 address, and pass `--ca-file` for a private CA or `--proxy` if authorized to use a controlled HTTP `CONNECT` listener). It queries DNS for the matching family (recording rcode, records, and TTL) and independently runs ICMP echo and HTTPS against the supplied address using the name for TLS/HTTP identity, outputting per-sample data plus P50/P95/max by phase and outcome (TCP times the client socket handshake, which may terminate in TUN or a relay; HTTPS requires verified TLS and an HTTP 200 body byte, with `--timeout` bounding the full HTTPS sample as well as DNS and echo). `snapshot` benchmarks full and fast verification on a synthetic 32 MiB snapshot, while `blocklist` benchmarks decompressing and building the Python set for the committed domain list.

## check-maintenance.py

Validates `maintenance/inventory.json`—checking schema, unique IDs, literal pins against repo files, root flake input revisions against `flake.lock`, and `network_ref` entries against `system/config/network/maintenance/sources.json` (which inherit shared review instructions from `network_defaults`), plus reading versions and expected SHA-256 hash counts from Nix files for `nix_release` entries (exposed under `nix_releases` with `--json`; default runs make no network requests):

```sh
python3 scripts/check-maintenance.py
python3 scripts/check-maintenance.py --json
python3 scripts/check-maintenance.py --online --json
```

`--plan-pins` shows version/hash diffs and affected network checks, while `--sync-pins` shows the same diffs and prompts `[y/N]` before updating changed JSON files (both read `flake.lock` and evaluate fingerprints for selected network packages).

`--online` queries the official Mozilla addon API for current version, permissions, and file digest without installing updates or verifying XPI signatures. `--snapshot FILE` saves private installed metadata for Firefox, Flatpak, Docker, and plugins (recording unavailable runtimes explicitly and Docker digests without verifying publisher signatures), while `--baseline FILE` fails if those observations drift; the ledger also verifies the full flake lock graph against `lock_graph_sha256`:

```sh
python3 scripts/check-maintenance.py --snapshot /private/path/runtime.json
python3 scripts/check-maintenance.py --baseline /private/path/runtime.json --json
```

## libvirt-qemu-migrate.sh

Transfers ownership of libvirt disk images and persistent QEMU state (`<root>/images` and `<root>/qemu` only, defaulting to `/var/lib/libvirt`) to the unprivileged `qemu-libvirtd` user. Stop `libvirtd` and its guests, preview the changes (which modifies nothing and prints the rollback command), then apply as root:

```sh
sudo ./scripts/libvirt-qemu-migrate.sh
sudo ./scripts/libvirt-qemu-migrate.sh --apply
```

The script refuses symlinked or unsafe root paths (`LIBVIRT_QEMU_MIGRATE_*` overrides exist strictly for tests).

## system-age-key.py

Creates or adopts the root-only Age identity for system secrets (default `/persist/secrets/age/system.key`, owned by root, mode `0600`). It creates missing subdirectories under `/persist` with mode `0700`, refuses to create `/persist` itself or write when `/persist` isn't mounted, and never prints the private key, copies it to the Nix store, or passes it on a command line—reporting only the public recipient.

### Move the current identity

To turn your existing desktop identity into the root-only key, adopt it (or point `--adopt PATH` at another file):

```sh
sudo ./scripts/system-age-key.py --adopt-desktop
```

```sh
sudo ./scripts/system-age-key.py --adopt /path/to/age.txt
```

Pass an absolute path—if quoting causes the shell to pass a literal `~` or `$HOME`, the script stops and asks for the expanded path. The source must be a regular file with no group/other permissions (`chmod 600` first if needed). Because the recipient stays the same, `.sops.yaml` and existing ciphertext need no edits or `sops updatekeys`. This option is enabled by default, so adopt the key before your next rebuild (activation errors on a missing key or wrong ownership/permissions); once you've rebuilt and confirmed services start, delete the old desktop copy so the desktop identity can no longer read it.

You can copy it manually instead, though the script validates permissions, refuses symlinks and existing targets, and prints the recipient:

```sh
sudo install -D -m 600 -o root -g root \
  "$HOME/.config/sops/age/keys.txt" /persist/secrets/age/system.key
```

### Create a new identity

Without `--adopt`, the script generates a fresh identity; on a new install, add its recipient to matching `creation_rules` in `.sops.yaml` in the same step:

```sh
sudo ./scripts/system-age-key.py --generate --write-sops-config
```

`--write-sops-config` inserts `- "age1..."` only into matching `creation_rules`, preserves the rest of the file, ownership, and mode, and writes a private `.sops.yaml.bak-<timestamp>` backup (use `--sops-config PATH` for another config; if no rule matches `system/secrets/*.yaml`, it stops and asks for a manual edit). Since this option is on by default, finish this before rebuilding; if existing ciphertext is encrypted to an older key, re-encrypt it while that key still decrypts:

```sh
for f in system/secrets/{secrets,soul,skill,proxy}.yaml; do
  sudo SOPS_AGE_KEY_FILE=<old-key> sops updatekeys "$f"
done
```

A fresh install has no such ciphertext. Without `--write-sops-config`, add the printed recipient manually (`--print-recipient` prints an existing key's recipient). `--directory` and `--key-name` pick another location, while `--allow-unprivileged` is strictly for throwaway test directories—never use it for a real key. Keep in mind that moving an identity doesn't revoke prior access, so rotate any exposed credentials separately.
