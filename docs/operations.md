# Network operations

English | [简体中文](CN/operations_CN.md) | [Documentation](README.md)

## WebUI and local authorization

Run `mihomo-ui` from an active, unlocked desktop session to start the WebUI and its tray icon, open your default browser, and print the loopback URL alongside a one-time pairing code (if the browser doesn't open on its own, copy the URL from the terminal and enter the code within two minutes). Running `mihomo-on` opens that same WebUI once administrator auth and proxy startup succeed, or pass `mihomo-on --no-ui` if you only want the terminal. Every explicit launch with either command issues a fresh code and revokes any previous code or token.

Once paired, the tray icon and local HTTP listener stay alive for six hours—even if you close the browser. Right-click **Mihomo WebUI** in the Noctalia tray and pick **Open WebUI** to jump back in with the token saved in your paired browser profile without resetting the original six-hour deadline. Because the WebUI runs as a systemd user service, closing the terminal you launched it from leaves both the tray and listener running; if `logind` is briefly unavailable, authenticated requests return a retryable error while the paired token keeps its deadline (check `journalctl --user -u 'mihomo-webui-*.service'` for service exits).

Clicking **Exit** or running `mihomo-ui --revoke` invalidates all codes and tokens and shuts down both the listener and tray icon—which also happens automatically if an unused pairing code expires, six hours pass after pairing, or the desktop session locks or goes inactive. To reconnect afterward, run `mihomo-ui` or `mihomo-on` again and re-pair; meanwhile, the proxy itself keeps running in whatever system mode is active.

Noctalia displays the authorization dialog. Enter your administrator password there. The overview displays the active node and latency for the group targeted by the last `MATCH` rule in `rules`, or the fixed exit in `proxy-only`. Click **Refresh status** to pull the current proxy mode, subscription state, active node, and latest latency from local services (reporting completion or any read errors), or **Reload interface** at the bottom of Settings to reload the page.

To change the default node for apps in single-hop `rules`, open **Routes & nodes** and look for **Default app egress**. The page opens on the manual group targeted by the overview’s `MATCH` rule. It keeps your group choice across refreshes and checks the default again when you switch sources. If the rule targets an automatic group or a single node, or the rule cannot be read, the page starts with the list of testable nodes. **Choose** and **This group only** change a single group. Existing connections may keep using the previous node, and earlier rules still take precedence. In a terminal, use `mihomo-node list` to find the original group name, then run `mihomo-node use 'GROUP' 'NODE'`.

In `rules`, this host [checks three paths independently](proxy.md). The `lf-dns` selector can switch to restore encrypted DNS. Strict Firefox (`lf-remote`) and ordinary applications (`MATCH`) have separate references. Recovery prefers the same city and accepts other cities in the same country or territory. A dual-stack reference always requires both address families. With `ready-ipv4`, only IPv4 was verified. A switch can change the public IP.

In single-hop Rules mode **C**, open **Routes & nodes** and select **Default app egress**. On a node shared with the strict inlet, **Switch & recover** selects it for the application group and then `lf-remote`. It leaves `lf-dns` alone. You can also change just `lf-remote` to repair the strict inlet. Traffic resumes automatically in **B** after full verification.

If the core stops responding, use **Retry current route** in the overview or run `mihomo-on --no-ui` to restart and recheck the current selection under protection. To return to direct mode and the portal, use `mihomo-off`.

In **C**, when the core is running and the blocking policy is verified, choose **Test current paths** under **Routes & nodes** to check all three selections, testing shared nodes once. You can also check a single node or group, or run `mihomo-node delay 'NAME' --recovery`. These checks time a session to a fixed DoH endpoint. The UI separates timeouts, authentication failures, certificate errors and unfinished batch entries. Results expire after two minutes. You can retry a single row or switch nodes during a check.

For single hops, under **Routes & nodes**, **Latency** reports milliseconds. **Test all latencies** covers the selected rule group or all reviewed exits. To the left, **Speed** estimates download and upload rates in Mbps and shows connection setup time separately. A single test starts each direction with a small transfer (256 KiB down, 128 KiB up). If time permits, it continues up to 4 MiB down and 2 MiB up. Each direction has a 20-second deadline. If the second transfer stalls or breaks, the page marks the first complete sample with its size and the reason. Incomplete bytes never count. Upload time includes waiting for the response. The page shows separate errors for each direction and keeps the results only for this session.

For single hops, **Test all speeds** queues every eligible remote node loaded from the active subscription, or every reviewed candidate in fixed-exit mode. The selected group and search filter do not narrow the queue. Each node downloads 1 MiB and uploads 0.5 MiB, so 120 nodes use up to 180 MiB of payload plus protocol overhead. Check the total before confirming. The [Cloudflare speed test](https://github.com/cloudflare/speedtest) can see each exit IP. Tests require a paired session and either ready **B** or a verified blocking policy in **C**. In **C**, only managed remote leaves qualify for Rules tests. The test worker resolves the speed site over a configured DoH service through the candidate. Ordinary apps stay blocked. Up to three nodes share bandwidth, with a six-second transfer budget per direction in a batch. A download timeout or connection failure can skip the upload. Retest one node alone for a cleaner estimate. Cancelling preserves completed results. Changing the source or replacing the core clears them.

With **Proxy chain** checked, choose a hop under **Test as** in **Chain nodes**. Entry tests use one hop. Each exit test uses the entry selected for its path. Filter by name, source, protocol or city before using **Test all latencies** or **Test all speeds**. In **B**, run **Web check** independently to compare web latency with the DoH session over the same path. Web traffic can work even if DoH fails. Use the [per-hop checks](proxy.md#two-subscription-hops) to narrow down the fault.

In Settings, choose **Valley Yellow** or **Wuling Cyan**, **light** or **dark** appearance, and **English** or **Chinese**. Under **Background**, select **Terrain** or **Space**. The initial preferences are Valley Yellow, dark, Space, and English. The background selection persists independently of the appearance. Each reload selects another of the seven space scenes.

Choose **Preview space** in the header to see the whole scene. Use the on-screen arrows or the left and right arrow keys to switch scenes. In the WebGL black hole preview, drag **Elevation** to change the viewing angle above the disk. Press **Esc** to return to the console with the current scene as your background. Your browser draws everything locally in WebGL 2 and falls back to Canvas 2D if WebGL is unavailable. Animations pause in hidden tabs and stay still when you enable reduced motion.

The WebUI stores preferences with mode `0600` in `$XDG_STATE_HOME/mihomo-ui/preferences.json`, falling back to `~/.local/state/mihomo-ui/` and then the runtime directory. **Reload interface** reads the static assets from the active system configuration. The service exits when it detects a change to `console.py`. Run `mihomo-ui` to start the updated service and replace any listener still running from an older Nix store path.

## Source registration

Subscription URLs, credentials, and accepted snapshots live in root-private `/persist/var/lib/mihomo-source`. You can add new subscription URLs through either the WebUI or the CLI.

### Add or switch a source

```sh
mihomo-source import SOURCE_ID
mihomo-source list
mihomo-source use SOURCE_ID
mihomo-source refresh
```

Importing, editing, selecting or revoking a source requires system authentication. The terminal importer reads the URL without echoing it. Refreshing the selected subscription needs no new approval. The CLI and WebUI use the same checks. In **A**, selecting prepares the source for the next startup. In **B**, the broker validates and applies the candidate under the active routing policy. In **C**, select a source and then explicitly recover. The requested and active sources can differ while validation is running.

If a candidate leaves forwarding unchanged and the current snapshot is still authorized and healthy, existing connections stay open; any real config change passes through **C** before restarting the core and requiring a fresh health proof. Failed candidates keep a verified compatible fallback if one exists, or hold traffic blocked.

### Recover a registered source

In **C**, selecting a registered source records your choice. Apply an eligible cached download to activate it. This can include a previously accepted snapshot from another source if it still passes policy checks. Fetching a fresh candidate while blocked requires administrator approval for a time-limited recovery lease. The following commands provide the same controls.

```sh
sudo proxy-control recover --cached
sudo proxy-control recover
```

### Inspect subscription changes

Use `proxy-status --json` for sanitized fetch, validation, and rollback summaries. Administrators can also compare a downloaded candidate against its local accepted baseline with `mihomo-diff`, which reads local data only and hides authentication values.

### Portal login

In **A**, run `firefox-portal 192.168.1.1` as soon as the firewall policy is verified, even if DNS is offline. A bare IP opens over HTTP. An explicit HTTPS URL keeps HTTPS. From **B** or **C**, first use `mihomo-off` to switch to **A**. If the gateway redirects to a public IPv4 login server, keep using the gateway address in the command. The relay learns the login IP anew for each session and allows only ports 80 and 443 on these two addresses for up to 15 minutes.

## Switching modes

```sh
mihomo-on
mihomo-routing proxy-only EXIT_ID
mihomo-routing rules
mihomo-off
```

After starting the proxy with `mihomo-on`, choose your routing mode in **Routes & nodes**. In `rules`, the subscription can route traffic through `DIRECT`. In `proxy-only`, all managed applications and DNS use the proxy. Both modes support [two subscription hops](proxy.md#two-subscription-hops) through the **Proxy chain** checkbox. Expand **Routing details** to compare the requested and applied policies.

Starting from **A**, authorize `mihomo-on` first before selecting `proxy-only`, and use `mihomo-node list --fixed` to look up approved exit IDs (if the source or routing changes while the list is open, refresh and pick again). To leave a single fixed exit, select **Rule routing** in **Routes & nodes** and apply the change, or run `mihomo-routing rules`.

The fixed-exit list contains approved nodes reachable from the catch-all rule of the active subscription. To use another subscription, select it on the Subscriptions page and wait for verification. Switching routing modes, enabling or disabling a chain, changing whether Firefox Identity shares either hop and running `mihomo-off` require system authentication. Changing nodes or reserves within the same route needs no administrator prompt. Switching fixed exits withdraws the current **B** authorization and waits for fresh health checks.

`proxy-status --json` reports the network mode, DNS, readiness, failed probe layer, application health, and source results; `proxy-inspect` inspects services and listeners; `proxy-policy` shows the active policy; and `proxy-application-check` tests desktop DNS, HTTPS, and strict relay paths on demand in healthy **B** (root can also run `proxy-control preflight` for a read-only check of source readiness).

## Remote desktop

Sunshine stays off at login. Run `sunshine-on` in Brush to stream the current graphical session as **Desktop**. Use `sunshine-status` to check the service and `sunshine-off` to stop streaming. The service also stops when the graphical session ends. From another shell, use `systemctl --user start sunshine.service` and replace `start` with `status` or `stop` as needed.

For first-time pairing, start Sunshine and open `https://localhost:47990` on the computer to set credentials. Sign the phone and computer into the same permitted tailnet, add the computer's Tailscale IP manually in Moonlight and approve the pairing PIN in the local web UI. The default `trustedLanCidrs` is empty, so physical LAN addresses are unavailable for streaming.

To stream while using a proxy, turn on the built-in Tailscale switch in FlClash and sign in to the same tailnet. No extension script is needed. FlClash and the official Tailscale app each have their own IPv4 and IPv6 addresses. In the Tailscale admin console, grant each client you use for streaming access only to TCP 47984, 47989 and 48010 and UDP 47998, 47999, 48000, 48002 and 48010 on the computer. Grant [Matrix HTTPS](hermes-matrix.md#switching-vpn-clients-on-one-phone) separately and keep management port 47990 local.

If Moonlight repeatedly asks for a PIN after approval, check Sunshine's logs. For `Client certificate identity is not enabled`, check for a disabled client or duplicate records for the same certificate. Verify the client before removing only its old pairings and pairing once. If the pointer sticks to the left edge of the external monitor, check the positions with `wlr-randr`. The [dual-monitor layout](../home/config/noctalia/umbriel.nix) places the left display at (0, 0) and the laptop screen immediately to its right. Reconnect the stream after changing the layout.

Sunshine has UPnP disabled, and the host firewall allows streaming on the tailnet TCP and UDP ports listed in [options.nix](../system/config/network/options.nix). Emptying a protocol's list closes all incoming services for that protocol. Removing a port cuts existing peer connections on that port while leaving other authorized services and outbound connections intact. **A** and healthy **B** allow remote desktop, whereas **C** cuts the session (including live UDP flows and decrypted tailnet input)—use `mihomo-off` locally if you want direct **A**.

[sunshine.nix](../system/programs/sunshine.nix) picks the CUDA build variant, with `https://cache.nixos-cuda.org` providing binaries matching the lockfile (verify cache hits without local builds via `nix build --max-jobs 0 --no-link .#nixosConfigurations.lfour.config.services.sunshine.package`). Credentials and pairing state live in the user's Sunshine directory, while the Desktop entry and service settings are declarative—verify hardware capture/encoding and phone streaming in the live graphical session:

```sh
systemctl --user status sunshine.service
journalctl --user -b -u sunshine.service
sudo tailscale netcheck
sudo tailscale ping <phone-tailnet-name-or-IP>
```

See [Direct egress](egress.md) for optional restricted **B** (which keeps negotiated Sunshine media), the Unbound DoT toggle, and time destination pins (**C** always cuts remote control). If Tailscale socket marking fails, **B** blocks unmarked root UDP—check service permissions and socket marks, or use `mihomo-off` locally for direct access (upgrade checks are in [maintenance](maintenance.md#validation); dedicated guest accounts keep their own boundary).

## State and diagnosis

| File | Meaning |
|---|---|
| `/run/proxy-mode/state.json` | Atomic mode, reason, policy version, revision, and update time |
| `/run/proxy-mode/routing.json`, `routing-active` | Boot-bound requested/applied submode, epoch, immutable policy digest, and phase; selected policy/health/audit artifacts |
| `/run/proxy-mode/routing-firewall.json` | Root-only expected outer firewall model and selected transport script digest |
| `/run/proxy-mode/health.json` | Probe scope, full verdict, separate HTTP/route/DNS/TUN diagnostics, proof sources, and per-layer durations |
| `/run/proxy-mode/heartbeat.json` | Last successful supervisor round |
| `/run/netsec/state.json` | Shared verification verdict, checked generation, freshness, and individual path observations in `paths` |
| `/run/dns-upstream/state.json` | DNS mode/reason, encryption policy, session, budget, deadline, and override |
| `/run/dns-policy/state.json` | Broker lease state and applied generation |
| `/run/gost-relay/state.json` | Relay observation and applied generation |
| `/run/netsec/alerts/*.json` | Per-owner alarms, summarized in `/run/netsec/failed` for shared enforcement and `/run/netsec/dns-failed` for DNS availability |
| `/run/proxy-mode/intent`, `core-seen` | Boot-scoped operator intent and crash-detection marker |
| `/run/proxy-mode/authorized-config`, `config-digest`, `authorize-window` | Root-only snapshot authority and single-use import grant |
| `/run/proxy-mode/profile-refresh.json` | Last refresh result, digests, fixed reason, audit counts, last automatic approval, and 20-entry history (mode `0644`) |
| `/run/proxy-mode/profile-refresh-pin.json` | Rejected candidate digest, health-failure marker, and one-hour TTL (mode `0644`) |
| `/run/proxy-mode/source-fetch.json` | Boot-bound download outcome, fixed failure category, and optional HTTP status (mode `0644`) |
| `/run/proxy-mode/profile-refresh-verifying.json` | Root-only pending transaction with the previous snapshot path |
| `/run/proxy-mode/profile-refresh-settled.json`, `profile-refresh-commit.json`, `profile-refresh-restart.json` | Root-only settled authority, interrupted commit recovery, and pending core recovery |
| `/run/proxy-mode/effective-config.json`, `boot-id` | Normalized effective YAML digest bound to the shared boot identity (`effective-config-sha256` is a compatibility mirror) |
| `/run/proxy-mode/health-observations.json` | Last 20 full probe outcomes in this boot, with sanitized stages, layer timings, and snapshot digests |
| `/run/proxy-mode/health-failure.json` | Last failed probe with fixed reason, optional sanitized `failure_stage`, layer timings, boot identity, and snapshot digest (preserved after recovery) |

Atomic JSON is the primary consumer interface (standalone `status`, `reason`, `version`, `result`, and `verified-version` files are compatibility mirrors). Reason-only updates bump `revision`, kernel-policy commits bump `policy_version` (`version`), and results from older generations are ignored.

`proxy-status --json` reports `paths` with independent `ready` and `reasons` values for `core`, `transparent`, `relay`, `dns`, `strict`, `loopback`, and `full`. Each path requires current, verified enforcement without a shared alarm. In **B**, remote paths also need the active kernel authorization where configured. Gost, public DNS, and the strict inlet each add their own checks. The loopback path can be ready even when **B** is pending, and the verifier reports guest DNS and relay availability separately.

`proxy-control wait` and `proxy-control status` use `full` by default, which includes Gost and public DNS. DNS requires an applied broker state and the matching upstream mode, including `proxy` in **B** and `dot` or `dot-priming` in strict **A**. Verification records `ok` when all checks pass and `degraded` when shared enforcement passes with path or observation warnings. Consumer freshness defaults to 120 seconds and verifier freshness to 420 seconds. Boot and generation bindings plus monotonic timestamps reject obsolete records.

| Reason | Where to look |
|---|---|
| `request`, `reload` | Transition awaiting core health and verification |
| `unauthorized-core`, `core-gone` | Operator intent, Mihomo launcher, and core cgroup |
| `no-tun`, `tun` | Device, managed routing table/rules, real route selection, and fake-IP HTTP path |
| `config` | Snapshot digest, managed API values, and TCP/UDP listener identity |
| `route` | Actual logged leaf is `DIRECT`/`REJECT` or inconsistent with the selected graph |
| `obs`, `obs:1/3`, `obs:2/3`, `obs:3/3` | HTTP completion, exact source-port log, and selection observations |
| `mixed-request`, `validator-dns` | Check `last_proxy_health.data_plane_ok` for mixed HTTP and `last_proxy_health.managed_dns_ok` for a real address from the managed validator |
| `dns_recovery` | `no-session` means no alternative established a DoH session. With `cold-validator`, **C** has selected a responsive replacement and is waiting for actual resolution. Check `dns_candidates_ok` for DNS alternatives alone |
| `operator authorization required` | See `profile_refresh.selection_issues` for the affected group and reason, or `source_fetch.selection_issues` for deferred live updates. A successful download can leave the old snapshot active |
| `chain_recovery` | Check the last observation (`at`), role and `next_retry`. Dual-stack exits in different cities within the same country or territory can still be `ready` |
| `resolver-error`, `split-error` | DNS listener identity or approved Wi-Fi profile and lease |
| DNS `proxy-priming`, `degraded-proxy` | **B** is confirming the selected core resolver or its probes failed; check the core DNS listener and selected DoH path |
| DNS `degraded-dot-only` | Check **A**'s authenticated DoT upstreams and DNSSEC probe result |

```sh
journalctl -b -u proxy-mode -u dns-upstream -u gost-relay -u mihomo
cat /run/proxy-mode/health.json
cat /run/dns-upstream/state.json
cat /var/lib/dns-upstream/history.log
```

Some logs and authority files require `sudo`—never share snapshots or subscription-bearing configs in diagnostic output.

### Drop counters

Run `sudo proxy-inspect --drops` for a focused JSON view of existing refusal counters in `inet lf_filter` (`proxy-inspect` includes the same under `drops`), reading local state and `nftables` without modifying rules, resetting counters, or sending probes:

```sh
sudo proxy-inspect --drops | jq '{available,error,policy,state_consistent,groups:[.groups[] | select((.packets // 0) > 0)]}'
```

Each group reports a stable `reason`, `role` (routed guests use configured interface names), `chain`, and packet/byte counts alongside the observed policy mode, reason, and generation (`state_consistent=false` means state was unreadable or changed mid-collection; this view doesn't prove readiness).

| Reason | Counted refusal |
|---|---|
| `mode-c-output`, `mode-c-input` | **C** output or reply/input guards |
| `guest-source-policy` | Guest source outside its declared scope, including an undeclared address family |
| `guest-target-policy` | Routed guest protected or unsupported target |
| `dns-client-policy` | Application access to an internal resolver inlet |
| `dns-listener-identity`, `proxy-listener-identity` | Replies from an unauthorized local socket UID |
| `proxy-inlet-access` | Attempts to connect directly to protected local proxy ports |

Counts only cover drops with counters in those chains (`uncounted_rules` reports selected drops without counters; `installed=false` with `null` counts means the chain is missing, and zero counts don't prove an inlet is enabled or healthy). Read/parse errors return `available=false`, a fixed error category (`permission-denied` if lacking `nftables` privileges), empty groups, and exit `1`. Counters start from each rule's last install or flush—reload, repair, and mode changes can reset parts of them—and historical totals never attribute a specific connection or original/NAT destination to the current mode. Output group count is fixed by configured roles with no packet logs, target addresses, or raw rules.

### Refresh status

`proxy-status` splits update info across `Auto update` (schedule), `Profile refresh`/`Update result` (latest refresh), and `Profile vs runtime` (legacy import digest, when configured), while `proxy-policy` includes `profile_refresh` and `proxy-inspect` exposes up to 20 sanitized history entries.

For controlled subscriptions, check **Auto refresh** on the console overview or `auto_update.schedule` in `proxy-status --json`. The scheduler pauses during chaining (`paused-chain`) and resumes on a single hop. With no queued download, the schedule reads `scheduled`. A pending request can be `queued`, waiting for a stable proxy (`waiting-stable`), waiting for health checks (`waiting-health`), or waiting for network protection to clear (`waiting-protection`).

The latest download record in `source_fetch` can still show a `deferred` event from an earlier route. This means network protection postponed that attempt without triggering a failure alert. The terminal shows download results under `Subscription download`, labeled `Last download` while chaining is enabled.

Automatic downloads make up to three attempts, 15 seconds apart. `retrying` indicates another attempt is pending. Only the final failure triggers a download alert. `pin-addresses` means fetching succeeded but resolving or validating node addresses failed. A `discarded` request after a protection change can re-enter scheduling after at least a minute, subject to the same health checks.

After a download succeeds, check the import result. `Content audit` covers content approval only, `verifying` means health checks are pending, and `restored` means startup reused an accepted snapshot. If a candidate fails, `fallback` keeps the prior snapshot. With `rolled_back`, the supervisor has restored authorization and requested a core swap. Check readiness to confirm recovery.

The last acceptance time remains visible when the latest update fails. Subscription age comes from the accepted source record, since differing digests alone cannot establish which file is newer. Switching subscriptions keeps the same root policy and `subscriptionAuditAllowedHosts`. If protected routes remain indeterminate, `enforce` keeps the old snapshot so you can inspect the audit category before adjusting policy.

Every five minutes, the user notification timer reads local files and combines update/health failures into one message per round—deduplicating refresh failures by result and full digest, download failures by attempt time, and health failures by state transition (storing state privately in `$XDG_STATE_HOME/mihomo/refresh-notified.json` only after delivery succeeds, and never fetching subscriptions or popping up on success, recovery, audit warnings, or subscription age). The timer skips the first transient node, resolver or observation failure. It still reports definite configuration and route faults at the next notification check.

### Subscription reachability

Use `mihomo-source refresh` to request a refresh and `proxy-status --json` to inspect the download phase, HTTP status, and validation result.

## Coordination and firewall repair

Socket-directory events, TUN link monitoring, `nft` policy changes, NetworkManager dispatch, and `dhcpcd` hooks wake the supervisors. Adaptive polling backs them up (2 s during transitions, up to 5 s in enforced modes, and 60 s in direct mode), and the mode supervisor has a 90-second watchdog. A wake schedules another pass. A changed authority binding or a confirmed failure invalidates the running probe. Exit-measurement lease updates leave the supervisor on its current schedule.

Build-time [expected rules](../system/config/network/proxy/coordinator.nix) are generated with the same `nft` binary inside an LKL userspace kernel. The verifier compares owned tables, hooks, priorities, policies, and full ordered expressions (normalizing handles, counters, set-element order, and tightly bounded DNS leases; read/parse errors fail, and a properly installed **C** passes even with no core). `nftables-verify` publishes failures/alarms while exiting `0` so repair/rebuild jobs can continue—always check the JSON verdict, not just the unit exit code (each component clears only its own alarm, and queued verification requests survive busy rounds).

```sh
sudo systemctl restart nftables.service
sudo systemctl start nftables-verify.service
```

Restart/reload reinstalls the owned static policy plus the safety mode atomically (proxy intent passes through **C** before health reopens **B**, and `inet lf_policy_guard` keeps proxy-intended traffic blocked if the main table vanishes—before a live rollback to a generation predating `inet lf_policy_guard`, switch to **A** with `mihomo-off` first to clear its per-packet checks). Stopping `nftables` leaves its policy active; `nftables-verify-repair.service` explicitly repairs and rechecks, while `nftables-recover` retries a failed `nftables` unit and resumes enabled network/time services whose boot jobs were cancelled by the firewall dependency. Never flush the global ruleset.

## Core namespace recovery

The host `Mihomo` interface is a managed `veth`. Check the [MicroVM deployment](proxy.md#isolation-backend) with `proxy-status --json` and full readiness with `proxy-control status proxy --check`. Use `sudo ip -n lf-mihomo-core link` to inspect the host TAPs. The TUN and `auto-redirect` table live inside the exit guest.

`mihomo-on` restarts the managed core and rebuilds its private namespace when a new runtime is required. The restart preserves source authorization and drops existing core connections. The supervisor repairs missing managed host rules and routes in either address family. A conflicting external entry produces a diagnostic in the journal and keeps the affected proxy policy blocked until the conflict clears. An effective uplink change or resume can also trigger automatic restart and reauthorization. [Core network namespace](network.md#core-network-namespace)

If a LAN or VPN overlaps the internal link, assign an unused private `/30` and `/64` via `my.proxy.coreLink`, adjusting each subnet and its host and core endpoints together. Internal MACs are distinct local unicast addresses independent of physical MAC randomization. Keep a working previous generation before activating changes.

To roll back to an older generation that uses a host-owned TUN:

1. Run `sudo proxy-control off` and wait for **A**.
2. Stop `mihomo-core-network.service` to clean up its own namespace, `veth`, and recorded host routing entries.
3. Activate the chosen generation and start it with `mihomo-on`.

## Configuration

| Source | Settings |
|---|---|
| [machine.nix](../system/config/machine.nix) | User, interfaces/match keys, UIDs, ports, mark, address ranges, and upstream endpoints |
| [options.nix](../system/config/network/proxy/options.nix) | TUN, route table 2022, fake-IP pool, probe URLs, boot intent, `proxyOnly`, `dnsEncryption`, shared domain filtering, `localTargetCidrs`, `remoteTargetGrants`, `nat64Prefixes`, guests, split DNS, and freshness |
| [profile.nix](../system/config/network/proxy/profile.nix) | Root-owned managed DNS/TUN/profile contract |
| [routing.nix](../system/config/network/proxy/routing.nix) | `runtimeRouting`, immutable rules/proxy-only policies, and `proxyOnlyDnsUpstreams` |
| [options.nix](../system/config/network/options.nix) | Host/guest private access, per-interface guest trust/sources, dedicated socket guest accounts, host-service ports, hotspot, tailnet, and Wi-Fi MAC policy |
| [source_worker.py](../system/programs/mihomo/service/source_worker.py) | Controlled source download, validation, and rendering |
| [firefox.nix](../home/programs/firefox/firefox.nix), [options.nix](../home/programs/firefox/options.nix) | Native browser, `networkPath`, `nvidiaAcceleration`, privacy, policy, fonts, and outer sandbox |

TUN defaults (`Mihomo`, table 2022, rule priority 9000, internal marks 8227/8228, fallback priority 32768, file descriptor 0) are shared across parser, template, and health checks; `tunMode=false` selects HTTP-only/`redir-host` without a TUN, and the fake-IP network is derived from `fakeIpRange` (don't edit consumers separately).

`runtimeRouting` defaults to `false` in the module and is enabled here—requiring controlled sources, local DNSSEC, strict encrypted DNS, an isolated TUN, kernel authorization leases, and `proxyOnly=false` as the `rules` boot default (legacy `proxyOnly` remains a build-time option without runtime switching). `proxyOnlyDnsUpstreams` takes authenticated literal-address HTTPS resolvers always routed through the remote group. Accepted snapshots are kept separately under `approved/rules` and `approved/proxy-only` with the raw `Rule` data and pinned nodes needed for local re-rendering when probe settings change. If source data is missing, refresh the registered source and import the new download.

Core access to internal services is handled separately by [target authorization](proxy.md#domain-targets) (`localTargetCidrs` for local `DIRECT`, `remoteTargetGrants` for remote leaves, and `nat64Prefixes` for translation prefixes; internal suffixes only permit locally resolved private answers without granting node-side lookup or dialing; Gost `CONNECT` arrives as `HTTPS`, and policy changes need a rebuild plus deliberate core restart; **A** keeps literal portals, **C** stays blocked, and native [direct-egress grants](egress.md) remain independent).

For separate guest trust classes, mark a development bridge explicitly and grant other guests only the private services they need; host-socket backends need their own dedicated account with a free UID and non-overlapping subordinate ranges:

```nix
my.hardening = {
  guestNetworks.virbr0.trust = "trusted";
  guestPrivateExceptions = [{
    interface = "waydroid0";
    cidr = "192.168.1.20/32";
    tcpPorts = [ 443 ];
  }];
  socketGuestUsers = [ "guestnet" ];
  socketGuestPrivateExceptions = [{
    user = "guestnet";
    interface = "ens1";
    cidr = "192.168.1.20/32";
    tcpPorts = [ 443 ];
  }];
};
users.users.guestnet = {
  isNormalUser = true;
  uid = 1100;
};
```

Replace the placeholder addresses above. Built-in bridge sources/gateways come from `my.machine`, extra `guestInterfaces` need canonical, disjoint `guestNetworks` source CIDRs, add `hostTcpPorts`/`hostUdpPorts` only when a service should listen on its declared gateway, IPv6 requires explicit ULA sources/gateways (public guest IPv6 stays refused), and hotspots stay restricted unless their own trust is changed. Install the full `nft` policy before starting `pasta` or rootless Docker under `guestnet` (the Docker user unit strips inherited explicit proxy variables for restricted accounts and uses the declared rootless package/settings), stop running backends before changing identities or delegated UID mappings, and to revoke private access for a running backend, keep the identity declared, remove its grants, and reload the firewall (cutting both tracked directions). Changing `socketGuestUsers` alone won't migrate desktop containers; those accounts use the separate real-address DNS path with no plaintext/split-DNS fallback (see [guest boundaries](network.md#guests-and-containers)).

Wi-Fi profiles with an explicit cloned MAC override `my.hardening.wifi.clonedMacAddress` (which otherwise defaults to `stable-ssid`, keeping the same MAC per SSID; `permanent` uses hardware MAC, `preserve` keeps the current one). For coordinated changes, declare `my.hardening.wifi.identities`, run `network-identity plan UUID`, disable autoconnect, and disconnect before `apply` or `restore` (see [Link identity](identity.md) for full steps, wired policy, and DHCP state setup).

## Hermes containers

[`system/programs/hermes/`](../system/programs/hermes) holds the agent config, skills, mail CLI, and container backend. The backend runs `hermes-docker.service` in the dedicated account's user manager, while `hermes-containers.socket`/`.service` expose a fixed Unix stream to Hermes with the account's private runtime and data directories isolated.

| Resource | Default location |
|---|---|
| Hermes agent data and workspace | `/var/lib/hermes` |
| Restricted backend home / Docker data | `/var/lib/hermes-containers` / `/var/lib/hermes-containers/docker` |
| Hermes Docker API | `unix:///run/hermes-containers/docker.sock` |

The gateway and Hermes login shells point `DOCKER_HOST` at that `0660` socket (restricted to the backend account and `hermes-container-clients`), while the desktop keeps its own Docker endpoint and local terminal/MCP/browser tools running directly as Hermes keep the host proxy policy. The backend clears inherited proxy variables and uses filtered real-address DNS. **A** allows public IPv4 directly, **B** routes public traffic through the managed core, **C** cuts application traffic, private/metadata/fake-IP targets and host proxy inlets have no default grant, and the default Docker bridge has no external IPv6 path (other supported native backend paths keep the UID guard's dual-stack checks).

```sh
sudo systemctl status hermes-containers.socket hermes-containers.service
sudo systemctl --user --machine=hermes-containers@.host status hermes-docker.service
sudo -u hermes env DOCKER_HOST=unix:///run/hermes-containers/docker.sock docker info --format '{{.DockerRootDir}}'
```

The global Docker user service excludes Hermes and its dedicated backend account. The backend inherits the reserved port restrictions from `user.slice`.

## Hermes browser and terminal

Hermes uses the Playwright MCP for web automation. The `hermes-playwright.socket` unit accepts connections from the `hermes` account and starts a separate `hermes-playwright@.service` instance for each connection. Each instance uses a temporary browser profile with Chromium's sandbox enabled. Bubblewrap exposes `/var/lib/hermes/workspace` as the only writable persistent directory. The browser follows host network policy and has no direct access to gateway credentials, sessions, skills or the Matrix device store.

Ask Hermes to copy selected phone attachments to the workspace before uploading them to a website. Screenshots and other results can go back to the phone from the same workspace. Automatic page snapshots and other artifacts under `.playwright-mcp` in the workspace survive the end of the browser session.

The terminal runs on the host as `hermes` and can use `nix-shell -p` to load tools temporarily. The services default to the repository's pinned nixpkgs. Programs launched separately from the terminal, including browsers, run outside the Playwright sandbox. Matrix transfers and local tools such as Pandoc work independently of the browser.

At startup, systemd clears inherited proxy and CA overrides for the gateway and supplies the system CA bundle. Compatibility mode restores the managed Gost proxy for the gateway. Networked MCP and browser tools use their own settings. `proxy-inspect --posture` reports the startup environment. Hermes can apply additional overrides from its profile’s `.env` after startup.

## Hermes time MCP

The `time` MCP keeps its stdio interface using the configured NixOS timezone: the stdio bridge clears its environment and connects to `/run/hermes-time/mcp.sock` (accessible to root and `hermes-time-clients`), where each connection spawns a `hermes-time@.service` instance in `untrusted.slice` under `hermes-time` with a read-only Nix store, temporary `/work`, and a private network namespace limited to Unix sockets.

```sh
systemctl status hermes-time.socket
systemctl list-units 'hermes-time@*.service'
```

## Offline recovery

If you intentionally want direct access, run `mihomo-off`. For portal or DNS recovery in **A** under the default `dnsEncryption="opportunistic"`, check DNS state/history and enable the bounded-renewal override only if needed:

```sh
sudo touch /run/dns-upstream/force-plaintext
# Remove after recovery; reboot also clears it.
sudo rm /run/dns-upstream/force-plaintext
```

This allows plaintext DNS while still billing the session budget, and never overrides **C**'s egress guard (see [DNS](dns.md)). Under `my.proxy.dnsEncryption="strict"`, the override is ignored and no plaintext fallback is granted (`mihomo-off` still selects **A** with encrypted DNS)—try a literal HTTP portal IP, switch uplinks, or fix the declared DoT upstreams (if a portal depends on broken public DNS, boot into a pre-built `opportunistic` generation, so keep one handy before travelling; private split DNS and MagicDNS still follow their normal approvals and mode rules).

If a system generation itself won't boot or is broken:

1. Pick an older entry from the `systemd-boot` menu (it keeps eight entries).
2. If the generation you need isn't in the menu, check `/nix/var/nix/profiles/system-*-link` and install its boot entry as root:

   ```sh
   nix-env -p /nix/var/nix/profiles/system --set /nix/store/<nixos-system-path>
   /nix/var/nix/profiles/system/bin/switch-to-configuration boot
   ```

3. If nothing installed boots, boot a NixOS ISO, unlock and mount root and the ESP, and enter the system with `nixos-enter --root /mnt`.

## Configuration checks

See [Patch maintenance](maintenance.md#validation) for the checks covering configuration and dependency changes.
