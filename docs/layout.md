# Source layout

English | [简体中文](CN/layout_CN.md) | [Documentation](README.md)

System services and policy live under `system/`, while Home Manager modules under `home/` configure the desktop and user applications. Each module directory uses `default.nix` to list its imports, keeping actual packages, service definitions, and settings inside the imported modules. The overlay entry uses a direct import to expose the package overlay function.

## System and desktop responsibilities

| Directory | Responsibility |
|---|---|
| [`system/config/network/`](../system/config/network) | Network declarations and their runtime helpers, imported through `default.nix` |
| [`system/programs/mihomo/`](../system/programs/mihomo) | Managed Mihomo package, systemd service, source broker, and local WebUI |
| [`system/programs/gost/`](../system/programs/gost) | Gost packaging, HTTP patch, and relay service |
| [`system/programs/hermes/`](../system/programs/hermes) | Agent configuration, `hermes-skills/`, mail CLI, and restricted rootless Docker integration |
| [`system/config/desktop.nix`](../system/config/desktop.nix) | Noctalia Greeter, Umbriel session, file chooser portals and Secret Service |
| [`home/config/noctalia/`](../home/config/noctalia) | Noctalia Shell, Umbriel input and layout, window rules, and wallpaper bridge |
| [`home/programs/waywallen.nix`](../home/programs/waywallen.nix) | Waywallen user services and local switch, recorded in `~/.local/state/waywallen/enabled` while on |
| [`home/config/mihomo/`](../home/config/mihomo) | User refresh notifications and terminal status rendering |
| [`home/programs/brush.nix`](../home/programs/brush.nix) | Desktop user's interactive Brush commands and environment |
| [`home/programs/firefox/`](../home/programs/firefox) | Managed browser preferences, launcher, and desktop sandbox |
| [`system/programs/systemd/`](../system/programs/systemd) | Global journald and coredump settings |
| [`system/hardware/`](../system/hardware) | Device configuration and associated boot, CPU, and NVIDIA service settings |

The status renderer in `home/config/mihomo/status.py` reads the shared readiness contract in `system/config/network/proxy/state.py`. The system provides the CLI and owns source registration, snapshot authorization, and core lifecycle.

### Home file guard

`home-guard.service` applies the immutable flag to the configured user's SSH identity files, SSH config, `authorized_keys`, and age key file by default. Use `sudo home-guard status` to inspect the matches, `sudo home-guard unlock` before editing, and `sudo home-guard lock` when finished. The guard skips missing paths and unmatched globs, so the default list works on accounts that have yet to create these files.

`my.homeGuard.home` defaults to the account's declared home. Entries in `my.homeGuard.paths` are absolute paths and can also name an explicitly configured persistent location. The guard walks directories by file descriptor without following symbolic links and applies flags to the opened object. It accepts directories and single-link regular files owned by `my.homeGuard.user`. For a symlinked location, configure the real path or mount it at the declared path. [Home guard module](../system/config/home-guard.nix)

## Network feature

`system/config/network/default.nix` ties the network stack together. Host and guest access options are defined in `options.nix`, managed proxy options in `proxy/options.nix`, and machine-specific identities—interface names, UIDs, and ports—all come from `system/config/machine.nix`.

| Subdirectory | Contents |
|---|---|
| `dns/` | DNS upstream coordination, leases and budgets, DNSSEC probes, blocklist, and NetworkManager/resolved integration |
| `proxy/` | Root profile, A/B/C coordinator, health checks, shared readiness, listener checks, TUN observations, fixed core namespace/veth, and localhost broker |
| `firewall/` | Bootstrap rules, ordered-rule verification, alerts, recovery, and direct-egress checks |
| `guests/` | Routed and host-socket guest policy |
| `identity/` | Link monitoring, profile identity preparation, and restore |
| `tailscale/` | Transport source contract |
| `diagnostics/` | Status/inspection command integration and passive resource collection |
| `maintenance/` | Selected-source inventory and component check planning |
| `lib/` | Shared address classes |

## Mihomo and Gost build inputs

Under `system/programs/mihomo/`, `service/` holds the native systemd unit, core launcher and snapshot handling, `control/` holds the desktop IPC broker and Polkit policy, `webui/` holds the local dashboard and CLI, and `mihomo/` contains the core patch inputs. The package fileset collects those payloads for the build-time patchers.

Gost keeps its own `patches/`, `src/`, and `tests/` inside `system/programs/gost/`. [package.nix](../system/programs/gost/package.nix) builds the patched Gost binary that [relay.nix](../system/programs/gost/relay.nix) runs. See [patch maintenance](maintenance.md) for source entrypoints and validation commands.

## Tests

| Directory | Scope |
|---|---|
| [`tests/network/`](../tests/network) | Proxy, DNS, firewall, guest, identity, Tailscale, time, integration, unit, and maintenance checks |
| [`tests/home/mihomo/`](../tests/home/mihomo) | Subscription refresh notifications |
| [`tests/home/firefox/`](../tests/home/firefox) | Browser policy, runtime, sandbox, and ECH fixtures |
| [`tests/deployment/`](../tests/deployment) | Deployment-copy checks |

[tests/checks.nix](../tests/checks.nix) exposes these checks under `checks.x86_64-linux.*`. See [maintenance](maintenance.md#validation) for which checks to run and the exact commands.
