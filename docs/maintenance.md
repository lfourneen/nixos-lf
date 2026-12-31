# Network patch and customization maintenance

English | [简体中文](CN/maintenance_CN.md) | [Documentation](README.md)

For Matrix, see [renewing device keys and replacing a phone](hermes-matrix.md#renewing-device-keys-and-replacing-a-phone). The same guide covers proxy gating, paired database recovery and bot credential rotation.

The network stack carries local patches for Mihomo, `sing-tun`, Gost, and `dnsmasq`, along with a managed Firefox wrapper. This guide maps out where those customizations live and what to check before bumping dependencies.

## Build integration

[flake.lock](../flake.lock) pins Stable Nixpkgs for Gost, `dnsmasq`, Unbound, and Firefox. The [Mihomo overlay](../system/programs/mihomo/overlay.nix) pins a MetaCubeX release and its Go dependencies directly. Unstable supplies the Go builder. The service, validator, exit guest and tests use the patched `my.proxy.managedCore`. The IP tunnel VM uses the unpatched `pkgs.mihomo` from the same release for its remote relay.

[managed-core.nix](../system/programs/mihomo/managed-core.nix) builds the managed core and [package.nix](../system/programs/gost/package.nix) builds the relay, with Go patches applied during their respective build phases—remember to include any new patches or tests in the corresponding fileset so the builder picks them up.

## Customization inventory

| Target | Repository entry | Purpose / upgrade focus |
|---|---|---|
| Mihomo parser | [patch_mihomo.py](../system/programs/mihomo/mihomo/patches/patch_mihomo.py), [managed_profile.go](../system/programs/mihomo/mihomo/config/managed_profile.go) | Final managed-policy enforcement, policy digest, no unconditional `DIRECT` catch-all |
| Mihomo controller | [managed_route.go](../system/programs/mihomo/mihomo/controller/managed_route.go), [policy_middleware.go](../system/programs/mihomo/mihomo/controller/policy_middleware.go) | Silent mode/TUN/reload discard and a narrow runtime write allowlist |
| Mihomo egress / DNS / logs | [target_guard.go](../system/programs/mihomo/mihomo/guard/target_guard.go), `patch_mihomo.py` | Checked/pinned targets, local/remote leaf authorization, optional direct-dial refusal, rule-DNS metadata, actual global-mode route chain, and snapshot-only geodata |
| Vendored `sing-tun` | [patch_sing_tun.py](../system/programs/mihomo/mihomo/patches/patch_sing_tun.py) | TUN-bound OUTPUT TCP DNAT and guest TPROXY socket preservation |
| Vendored Gost HTTP handler | [patch_gost.py](../system/programs/gost/patches/patch_gost.py), [gost_http.go](../system/programs/gost/src/gost_http.go) | Bare numeric IPv6 `CONNECT` compatibility with upstream Go HTTP parsing |
| Managed Mihomo | [runtime.nix](../system/programs/mihomo/service/runtime.nix) | Lifecycle, authorized snapshots, and private control |
| `dnsmasq` | [network.nix](../system/config/network/network.nix), inline `src/forward.c` replacement | Return terminal strict-order UDP `SERVFAIL`/`REFUSED`, including DNSSEC EDE |
| Firefox package | [firefox.nix](../home/programs/firefox/firefox.nix), [guard.py](../home/programs/firefox/guard.py), [sandbox.py](../home/programs/firefox/sandbox.py), [scope.c](../home/programs/firefox/scope.c) | Immutable policy/AutoConfig/fonts, preflight, outer namespaces, filtered bus, portal identity, and Landlock/seccomp (no Gecko source patch) |
| Unbound / Chrony / networking | [network.nix](../system/config/network/network.nix), [time.nix](../system/config/network/time.nix), [network modules](../system/config/network) | Declarative policy and repository-owned coordinators (no local Unbound/Chrony source patch) |
| Link identity | [link-identity.nix](../system/config/network/identity/link-identity.nix), [wired.nix](../system/config/network/identity/wired.nix), [link_identity.py](../system/config/network/identity/link_identity.py), [partition.nix](../system/hardware/partition.nix) | Coordinated profile identities, private migration/restore, native wired lifecycle, and DHCPv6 coexistence (no upstream source patch) |
| Firewall lifecycle | [network.nix](../system/config/network/network.nix), [coordinator.nix](../system/config/network/proxy/coordinator.nix), [bootstrap.nix](../system/config/network/firewall/bootstrap.nix) | Exact table ownership, locked atomic replacement, and failure retention |
| Tailscale transport | [transport.nix](../system/config/network/tailscale/transport.nix), [tailscale_contract.py](../system/config/network/tailscale/tailscale_contract.py) | Upstream socket-mark contract enforced by normal system builds; check mark/fallback/socket behavior and run the real CLI VM on upgrades (no Tailscale source patch) |
| Direct egress | [options.nix](../system/config/network/options.nix), [network.nix](../system/config/network/network.nix), [egress_policy.py](../system/config/network/firewall/egress_policy.py) | Actor/socket identity, pre-NAT grants, canonical CIDR validation, scoped time/DoT, and shared root/desktop private exclusions (compare compatibility and restricted modes) |
| Guest trust | [policy.nix](../system/config/network/guests/policy.nix), [guest_policy.py](../system/config/network/guests/guest_policy.py), [socket-guest.nix](../system/config/network/dns/socket-guest.nix), [docker.nix](../system/programs/virtualisation/docker.nix) | Interface/source roles, canonical grants, primary/delegated UID ownership, pre-NAT real-address DNS, bidirectional revocation, and rootless launcher |
| Sunshine | [sunshine.nix](../system/programs/sunshine.nix) | On-demand Desktop service, local administration, no UPnP; retain CUDA and verify the exact package in the configured CUDA cache with local builds disabled |

## Mihomo

### Updating the upstream release

1. Review the [MetaCubeX releases](https://github.com/MetaCubeX/mihomo/releases) and compare each tag since the current pin. Check the hook points below and the vendored `sing-tun` diff. For a core-only update, keep `flake.lock` unchanged.
2. Set `version` in [overlay.nix](../system/programs/mihomo/overlay.nix). Fetch the unpacked source hash for that tag, then set `hash` to the reported value.

   ```sh
   version=$(nix eval --raw .#nixosConfigurations.lfour.pkgs.mihomo.version)
   nix store prefetch-file --unpack --name source --json \
     "https://github.com/MetaCubeX/mihomo/archive/refs/tags/v$version.tar.gz"
   ```

3. Set `vendorHash = lib.fakeHash;` temporarily and run `nix build --no-link .#nixosConfigurations.lfour.pkgs.mihomo.goModules`. Review the dependency changes and replace the placeholder with the reported `got` hash. Run `nix build --no-link .#checks.x86_64-linux.proxy-core` with the final hashes.
4. Run `python3 scripts/maintainer.py --plan-pins` and review the four Mihomo fingerprint fields. Sync with `python3 scripts/maintainer.py`, then run `proxy-upgrade-review` and the [selected checks](#source-compatibility-checks). Keep the overlay, patch changes and fingerprint together.

### Maintaining local patches

The shared domain filter lives in [dns_filter.go](../system/programs/mihomo/mihomo/guard/dns_filter.go), [target_guard.go](../system/programs/mihomo/mihomo/guard/target_guard.go), and [blocklist.nix](../system/config/network/dns/blocklist.nix). Its hooks in `dns.newHandler` and `Resolver.ExchangeContext` must sit ahead of hosts, fake-IP, cached replies, and bootstrap upstream queries (including non-address RR types), and application targets must pass the suffix filter before private-domain exemptions. Keep `dnsmasq`'s longest-suffix and tie-breaking exception semantics intact, reject unreadable/invalid immutable list data, include filter payloads/tests in the package fileset, and keep the `./dns` Go tests passing.

`patch_mihomo.py` wires policy into the final `ParseRawConfig`, controller router/`PATCH` handler, direct adapter, DNS metadata/dialer, TCP dial, actual adapter leaf, UDP mapping, geodata downloader, and global route log—check **all** of these hook points on any version bump, as the integration checks test policy enforcement at real dial and controller write paths.

The root policy comes from [profile.nix](../system/config/network/proxy/profile.nix). The source renderer, controller output, and [health.py](../system/config/network/proxy/health.py) must stay aligned with it. Any new upstream `RawTun` fields must be explicitly classified in the schema-coverage tests (check listener/tunnel fields, defaults, aliases, and `GET /configs` output, while keeping duplicate/noncanonical `PATCH` rejection and validating/applying on the same decoded schema).

Target checks run after routing/sniffing and right before the real TCP/UDP dial: checked IPs stay pinned through remote proxies, internal suffixes and literals still need leaf authorization, and checks must run on the actual selected child rather than checking `Unwrap` and re-dialing a group. Reused UDP associations preserve the real leaf and checked target provenance, validate new mappings, and recheck inlet/port/grants on cached mappings per packet without re-resolving.

With `localDnssec` on, [validated_answers.go](../system/programs/mihomo/mihomo/guard/validated_answers.go) bounds and shares public dial-target lookups: reuse must stay within validator TTLs, caches and in-flight work stay isolated per policy (a replacement policy retires old work while single-caller cancellation doesn't abort shared lookups), and distinct-name limits plus the shared A/AAAA deadline must keep regression coverage for expiry, zero TTLs, failed families, and policy replacement. Keep mapped-IP, metadata, all RFC 6052 prefix lengths, custom fake-IP, and infrastructure-scope tests intact (`LFRuleDNS` separates rule-routed DNS from internal bootstrap so `proxyOnly` can't exempt app DNS; check metadata, adapter names, and group leaves against direct-dial tests). Managed mode relies on `LF_MANAGED_PROXY_POLICY` (leaving it unset keeps upstream behavior for dev fixtures, while the production helper must supply it), keeps policy hashing separate from the root snapshot digest, and gates geodata downloads along with parser validation and missing/corrupt DB replacement.

Managed fake-IP must forward HTTPS/SVCB records with parameters intact while preserving address synthesis and the shared filter. Keep sniffing disabled in both `Rule` and uniform modes, and ensure cached profiles inherit root policy so an ECH public name never replaces the requested target. For the optional guest TPROXY listener (`listener/listener.go` and `listener/tproxy`), keep loopback mixed/DNS/controller behavior under `allow-lan=false`, passive TPROXY ownership checks, and real TCP/UDP guest tests intact.

## sing-tun inside Mihomo

This patch targets Mihomo's vendored `vendor/github.com/metacubex/sing-tun` rather than a standalone `sing-tun` package, so a Mihomo bump can change it even if no `sing-tun` setting changed—inspect Mihomo's `go.mod`, replace directives, and vendor tree. The patch has two parts in `redirect_nftables_rules.go`:

1. In managed non-mark `auto-redirect` mode, local `OUTPUT` TCP DNAT uses the TUN's own address instead of loopback so `SO_BINDTODEVICE(TUN)` sockets work with `route_localnet=0` (other redirect modes stay upstream).
2. `PREROUTING` excludes packets marked `0x233` by the B-only guest TPROXY rules so their transparent socket and original target survive `auto-redirect` lookup (a shared contract with `network.nix`, since ordinary guests can't send a host packet mark over the wire).

Verify both IP families, exclusions, hook conditions, the guest mark, redirect-port selection, and the priority-100 guest-mark lookup ahead of TUN rules—**C**'s self-test reply exceptions and health probes depend on this, and the control/network VMs cover kernel rerouting.

## Gost

The patch targets vendored `github.com/go-gost/x/handler/http` inside `pkgs.gost`—check both Gost and `go-gost/x` versions on upgrades. `lfReadRequest` rewrites only bare numeric IPv6 `CONNECT` targets with nonzero decimal ports while `net/http.ReadRequest` keeps HTTP validation and the returned reader preserves buffered tunnel bytes. Keep bracketed IPv6, ordinary requests, invalid port/framing, and immediate-payload cases in [gost_http_test.go](../system/programs/gost/tests/gost_http_test.go), keep relay single-owner checks, reaping, and resource limits intact, and make sure the service uses `my.proxy.gostPackage` rather than an unpatched `gost` from `PATH`.

## Managed service and local control

The repository builds the managed Mihomo package and starts it on demand via `mihomo.service`, which stages the authorized snapshot, drops to the fixed core UID and network capabilities, and verifies the controller before finishing startup—keep the core namespace, UID, policy environment, snapshot layout, writable cache, and listener checks aligned whenever you touch the unit.

While the core is serving, the refresh worker parses and audits private copies outside the operator lock. Before accepting a decision or swapping the core, it locks and rechecks the source revision, baseline, snapshot, routing binding, and active core. The desktop bridge handles local management requests while the system broker checks peer identity and runs fixed operations, prompting via Polkit whenever an action changes source trust, opens a recovery lease, or permits direct traffic. Run `proxy-control-config`, `proxy-source-config`, the routing and refresh checks, and the managed networking VM checks when changing the lifecycle or source pipeline.

Each source worker resolves duplicate node hosts once per resolver policy and queries both address families within the same deadline. Registered provider downloads share the worker's absolute deadline and total byte budget. The worker keeps the original node and provider order when rendering. [Source worker](../system/programs/mihomo/service/source_worker.py)

Core host routing records its exact IPv4 and IPv6 rules and managed routes under `/run` before installing them. Keep the rule selectors and route protocol tag aligned with that record when changing priorities or adding an address family. The dataplane tests cover partial writes, a conflicting external rule, and repeated shutdown. The uplink watcher marks a restart complete only after systemd reports a fresh active invocation of the core. [Route reconciliation and uplink watcher](../system/config/network/proxy/core_network.py)

## DNS and browser integration

Runtime routing uses two immutable policy/health/audit bundles and one root-selected symlink, following the `operator → source → authorization → policy` lock order (probes run outside the policy lock and recheck routing epoch and policy digest before committing). Applying a submode or renewing its kernel lease requires a complete mixed TCP, fake-IP TCP, DNS, listener, and config proof (plus real-address DNS through the core validator for `proxy-only`). Normal fetches recheck selection, registration, and policy/epoch after network waits; explicit recovery holds the registration lock during its bounded fetch while keeping **C** active. Keep raw `Rule` data and pinned nodes in digested `source-data.json` with separate accepted snapshots per source and submode. Policy switches tear down old core/relay flows, flush resolver caches, and preserve fake-IP domain mappings across restarts; source starts wait for a fresh helper's IPC listener without restarting it just for startup delay (existing-core recovery keeps unit restarts on IPC failures). Recovery checks the same expiring transport tuple on output and replies.

The runtime transaction installs `lf_routing` and its fixed-exit guards with the main mode rules. The required input and postrouting guards live in `lf_policy_guard`, so they can block traffic if the routing table or one of its chains disappears. The coordinator compiles the runtime reference inside LKL and checks the live tables after applying the transaction. Run `proxy-routing`, `proxy-connmarks`, and `proxy-routing-vm` when changing this boundary.

Within a policy lock window the coordinator compares one live nftables snapshot against the compiled rules and routing reference. It takes a fresh observation after a write or when it reacquires the lock. Concurrent health requests share one controller connection sampler and read the same probe log incrementally, with route evidence scoped to each request's live TCP tuple. [Coordinator](../system/config/network/proxy/coordinator.nix) · [Health checks](../system/config/network/proxy/health.py)

The `dnsmasq` patch is an inline `--replace-fail` in `network.nix`: under `strict-order` retries, the final server's UDP `SERVFAIL`/`REFUSED` (and its DNSSEC EDE) must reach the client, using the `sent-to` array index so duplicate endpoints work—check `forward.c` on upgrades and keep the network VM DNS tests passing. Unbound uses unmodified `pkgs.unbound-with-systemd` (keep `--enable-systemd` for `Type=notify`, and keep DNSSEC/CD, anchor init, TLS auth, reply filtering, stale-cache caps, and probes aligned with [DNS](dns.md); Chrony changes must keep NTS and cert-time checks).

With `localDnssec`, [core-validator.nix](../system/config/network/dns/core-validator.nix) runs separate application and infrastructure validators in the core namespace with independent budgets, persistent anchors, and client CD refusal. Validation and upstream selection stay separate: `rules` keeps domestic splitting (`geosite:cn` directly to domestic validating DoH endpoints, other names via `lf-remote` to Cloudflare/Google DoH, and node bootstrap on its own encrypted resolver; `lf-dns-transport` keeps `mihomoDomesticValidatingDnsUpstreams` rather than inheriting **A**'s DoT list), while `proxy-only` binds both validator transports to authenticated literal-address DoH through the pruned remote catch-all with no direct bootstrap, and real-address source/backend DNS stays on its fixed Unix bridge and budget. Keep TUN UID exclusion paired with the validator's loopback-only firewall and app denial on validator/transport ports, make sure Mihomo validates before public fake-IP synthesis and public dial pinning (clearing AD on synthetic replies and preserving HTTPS/SVCB parameters), and run `proxy-assurance-vm` when changing these paths.

Firefox customization wraps the native browser with immutable policy, AutoConfig, fonts, preflight, and outer confinement—Home Manager or Firefox bumps can alter preference or wrapper semantics without failing a patch, so verify across three test tiers:

- `browser-privacy`: packaged policies, launcher, desktop/MIME entries, preference locks, DoH/proxy values, sandbox environment, and existing-profile/process handling.
- `browser-sandbox-vm`: real Wayland browser, system CA trust (via read-only bundle without exposing `/etc/static`), file/device access (rejecting regular files and unrelated GPU nodes), audio, document portals (per-app view), both installed launchers under fixture routing states, window reuse, and fail-closed portal revocation/cleanup.
- `browser-ech-vm` and `browser-ech-uniform-vm`: HTTP proxy and transparent paths, HTTPS records, ECH vs. GREASE, key/no-ECH retries, untrusted/cert rejection, cover-name target preservation, and **A**/**C** behavior.

On sandbox or kernel updates, review `bubblewrap`, `xdg-dbus-proxy`, Landlock, seccomp, and portal identity; on Firefox/NSS bumps, recheck the `CONNECT` gate, native type-65 resolver API, and retry rules against [the browser guide](browser.md#ech-discovery-and-proxy-compatibility). Also ensure `dnsEncryption="strict"` agrees across coordinator, broker, and static firewall (retaining split DNS, MagicDNS, and literal portals, and testing both transport policies). On NVIDIA systems, compare `about:support` inside and outside the sandbox with a fresh profile under the same package/privacy policy (confirming hardware WebRender, DMA-BUF, and EGL resolution inside the sandbox; check hardware video decoding separately against an unsandboxed baseline).

## Firewall ownership and loading

[Firewall lifecycle](network.md#firewall-lifecycle) owns exact table family/name pairs. Keep the shared policy lock, single-transaction static+safety load, failed-transaction retention, bootstrap fallback on first-load failure, rule retention on unit stop, and **C**-before-**B** gating on proxy intent (even when the core stays alive across reload). Keep `inet lf_policy_guard` separate from `inet lf_filter` (using temporary packet priority bits cleared at both ends of each monitored hook, installed atomically with B/C chains).

Validating and HTTP-only configs try `tunProbeNames` in order (synthetic-only TUN configs generate a fresh name), with up to three client DNS probe rounds inside a 20-second budget (HTTP-only probes must parse an IPv4 answer, not just a CNAME or non-empty diagnostics). Reserve `degraded` for advisories after all hard checks pass. With authorization leases enabled, keep kernel timeouts and **C** request/reply guards in all four expiry chains, consuming each fresh epoch/boot/config/sleep-bound proof once, and keeping sleep revocation and lease-off cleanup aligned with readiness and `nft` event filtering (`proxy-assurance-vm` covers frozen/stopped supervisors, existing dual-stack TCP/UDP, bidirectional expiry, and retained recovery). When changing `nftables`, systemd loading, or coordination, run `proxy-firewall-vm`, complete-rule variants, `proxy-control-vm`, and `proxy-network-vm`.

The [drop summary](operations.md#drop-counters) in [inspect.py](../system/config/network/diagnostics/inspect.py) maps chains and `nft` JSON expressions to reason/role groups—keep that mapping synced if you rename chains, reorder guest interfaces, or alter source/port expressions, and run `proxy-regressions`, `proxy-control-vm`, and `proxy-guest-vm` (keeping permission/parse errors distinct from zero counts).

## Link identity

[link-identity.nix](../system/config/network/identity/link-identity.nix), [wired.nix](../system/config/network/identity/wired.nix), and [link_identity.py](../system/config/network/identity/link_identity.py) use upstream NetworkManager/systemd/dhcpcd APIs with no source patches. On upgrades, verify `nmcli` property names/enums, both hostname switches, `stable-id` substitutions, DHCP identifiers, and IPv6 address generation while keeping the identity-only backup whitelist, private state, inactive/autoconnect guards, and refusal to overwrite manual edits (rebuilds never apply profile targets automatically). Keep `dhcpcd`'s upstream generated config and service hardening intact when extending its single-interface command/PID/reload, ensure its DHCPv6 socket coexists with NetworkManager's Wi-Fi client, and run `network-identity-config`, `network-identity-vm`, `proxy-control-vm`, and `proxy-network-vm` together (see [the identity guide](identity.md) for persistence prep).

## Upgrade workflow

### Source compatibility checks

`sources.json` records the source, vendored dependency, and primary package recipe fingerprints that normal system builds compare with the selected packages. The Mihomo recipe fingerprint covers the local overlay. The inventory also lists entrypoints, invariants, and regression checks per component. A Mihomo fingerprint change selects checks for its vendored `sing-tun` and SOCKS handling. [Fingerprint inventory](../system/config/network/maintenance/sources.json) · [Fingerprint expressions](../system/config/network/maintenance/fingerprints.nix)

Preview lock and baseline changes (use `nix flake update <input>` to bump a single input, and `nix build --dry-run .#nixosConfigurations.lfour.config.system.build.toplevel` to preview downloads/builds):

```sh
python3 scripts/maintainer.py --plan-pins
```

Generate a detailed component plan. After syncing the fingerprints, append the component names reported by `maintainer.py` to the `upgrades.py plan` command.

```sh
nix eval --json .#nixosConfigurations.lfour.config.my.proxy.upgradeSources \
  > /tmp/network-upgrade-selected.json
python3 system/config/network/maintenance/upgrades.py plan \
  system/config/network/maintenance/sources.json /tmp/network-upgrade-selected.json \
  > /tmp/network-upgrade-plan.json
```

Run the planned checks:

```sh
jq -r '.checks[] | ".#checks.x86_64-linux." + .' /tmp/network-upgrade-plan.json \
  | xargs -r nix build --no-link
```

For upgrade verification, review upstream sources and recipes and run `proxy-upgrade-review` with the affected checks. The recipe fingerprint covers the primary package expression. Review the lock diff for transitive changes to the kernel, graphics stack, and other dependencies. When a patch or configuration contract changes, update the affected entrypoints, build phases, component records, and regression checks together.

### Upgrade steps

1. Keep a known-good generation and run `upgrade` to refresh `/etc/nixos/flake.lock`.
2. Export `/etc/nixos` with `./scripts/sync-to-git.sh` and copy the exported `flake.lock` into the project root. If input declarations changed, copy the matching `flake.nix` as well.
3. Run `python3 scripts/maintainer.py` to write the changed entries in `maintenance/inventory.json` and `system/config/network/maintenance/sources.json`. Use `--check` for read-only inventory validation or `--plan-pins` to preview the sync.
4. Copy the checkout back with `./scripts/push-to-dir.sh`, then run `update`.

When verifying a network upgrade after deployment, restart the browser, run `mihomo-off` and `mihomo-on`, and check readiness and application traffic. For `auto` mode, also verify acceptance and rejected-candidate fallback.

## Validation

The deployment-copy script has its own check (requiring Python, Bash, and `rsync`):

```sh
python3 tests/deployment/test_deployment.py scripts/push-to-dir.sh
```

The checks below are exposed as `checks.x86_64-linux.*` in [tests/checks.nix](../tests/checks.nix) (VM checks run in isolated guests and need KVM for hardware acceleration):

| `checks.x86_64-linux.*` | Scope |
|---|---|
| `proxy-control` | Temporary-file snapshot authorization, expiry, restart, hostile inputs, permissions, and single-use B lease proofs / sleep & generation rejection |
| `proxy-refresh` | Offline audit, bounded HTTP checks, chain pauses, download queue state, historical results and notification deduplication |
| `proxy-source` | Registered fetch/render, read-only comparison, automatic approval bindings, reboot import, candidate prechecks, and runtime recovery |
| `proxy-source-config` | Source/browser configuration, private DNS paths, and separation of download and policy capabilities |
| `proxy-refresh-vm` | Real auto/enforce Mihomo core: healthy acceptance, rejected-candidate fallback, pinned restarts, rollback, and desired-state recovery |
| `proxy-upgrade-review` | Selected source/dependency/recipe baselines, component coverage, check-name validation, and source compatibility checks (input gate also runs in normal system builds) |
| `network-identity-config` | Identity migration boundaries, actual `nmcli` parsing/hostname restoration, wired variants, service scope, and persistence (target validation also runs in normal builds) |
| `network-identity-vm` | Real wired/Wi-Fi DHCPv6 coexistence, fresh dual-stack identities, UUID/epoch/random rotation, stable/fixed/permanent behavior, profile precedence, restore, retained host keys, and per-profile ARP cleanup |
| `proxy-arp-vm` | ARP reply scope and counters, gateway conflicts, B lease revocation, link recovery, and IPv6 regression checks |
| `proxy-regressions` | Health/state/rules/DNS leases, bounded client DNS retries, budget, and supervisor regressions |
| `proxy-profile` | Managed DNS, TUN, and policy variants |
| `proxy-routing` | Boot-scoped immutable selection, full proof and epoch binding, failed preparation, sanitized status, and real-DNS deadline/fallback refusal |
| `proxy-connmarks` | Named marks in the compiled A/B/C policies and runtime routing, source-recovery matches, veth flag collision rejection, and reachability of nonempty chains from their hooks |
| `proxy-routing-vm` | Registered sources and production namespace: bidirectional `rules`/`proxy-only` switching, original rules restored, physical-peer node-only evidence, real DNS/source refresh, old replies, guest refusals, idempotence, concurrent selection, off/on, reboot, and kernel expiry |
| `proxy-routing-recovery-vm` | Cached source recovery, DNS sampling, limited node checks and manual recovery in C, and inactive routing in A |
| `proxy-routing-automatic-vm` | Supervisor upgrade, strict exit comparisons during cold DNS, rejection across countries or territories, strict and desktop recovery, automatic refresh, selection retention and rollback on health failure |
| `proxy-microvm-vm` | Two-hop references across cities, concurrent background trace and DoH checks, automatic and manual reserves within a country or territory, restart cooldown, blocking and recovery to B, and DoH failure alongside successful web requests |
| `proxy-webui` | Console sessions, test authorization, latency classifications and redacted status. Run `node tests/network/proxy/webui.cjs` separately with Playwright and Chromium to check browser interactions and chain toolbar placement |
| `proxy-single-egress-vm` | Two controlled exits: `rules` selector separation, fixed-leaf dual-stack TCP/UDP and DNS observations, actual Firefox and strict inlet, unsupported/lost UDP, old flows, concurrent refresh, uplink/node failure, plus routing and lease regressions |
| `proxy-ip-tunnel-vm` | Dual-stack WireGuard echo, fixed TCP/UDP exit, relay restricted to declared peer, source acceptance, lease revocation, and peer rotation |
| `proxy-rules`, `proxy-egress-rules` | Complete compatibility/restricted mode rules parsed by the build-time LKL `nft` environment |
| `proxy-firewall-vm` | A/C ownership, C isolation during main table or chain loss and failed repair, external-table preservation, and rejected-load rollback |
| `proxy-dns-strict-rules` | Complete strict DNS firewall rules parsed in LKL |
| `proxy-dns-config` | Generated DNS and verifier script syntax across default, strict, dual-stack, IPv6-only, and HTTP-only configurations |
| `proxy-dns-strict-vm` | Real Mihomo core, shared DNS/proxy filtering, strict outage/override/lease and leftover-set refusal, private split permission, and literal portal recovery |
| `proxy-assurance-vm` | A/B local DNSSEC, DNS cutover and probe failure, independent DNS budgets, and dual-stack B isolation during rule loss, lease expiry, and suspend |
| `proxy-guest-config`, `proxy-guest-rules` | Production/dedicated-account configuration and rootless launcher syntax; complete mixed-role rules in LKL (guest validation also required by normal system builds) |
| `proxy-guest-vm` | Three real routed networks, DHCP/DNS, IPv4/ULA, spoofed sources, actual `pasta`/RootlessKit/subuid sockets, fake-IP refusal, stale DNS conntrack, bidirectional grant revocation, and C with a live core |
| `proxy-hermes-containers-vm` | Dedicated Docker backend, socket ACL, offline image, account grants, TCP/UDP, unsupported IPv6 refusal, Hermes host proxy, A/B/C, and recovery |
| `proxy-core-netns-vm` | Independent core namespace prototype: TUN/veth, dual-stack nodes, native/SOCKS UDP, DNS/fake-IP, marks/raw packets, host policy ownership, revocation, and restart |
| `proxy-egress-config` | Canonical CIDRs and bounded grant/time scopes (also required by normal system builds) |
| `proxy-egress-vm` | Restricted counterpart of the Tailscale VM: scoped dual-stack private/multicast/DNS/DoT/NTS traffic, UID/interface/port denials, established grant revocation, and C |
| `proxy-egress-control-vm` | Restricted policy before real production TUN/NAT, including allowed/denied private destinations |
| `tailscale-transport` | Selected upstream Linux bypass constant and expected `magicsock`/STUN socket marking paths (also required by normal system builds) |
| `proxy-tailscale-vm` | Real Tailscale listener and CLI, dual-stack UDP/STUN on both uplinks, listener restart and replacement, port reservation, authorization expiry, strict-mode blocking, and remote desktop port policy |
| `proxy-control-config` | Production/test identities, systemd service capabilities, and generated listeners agree |
| `proxy-core` | Patched core build and Go tests for parser, router, target/cache, actual adapter leaf, DIRECT, UDP, DNS, SOCKS framing, and `sing-tun` interval endpoints |
| `proxy-target-vm` | Real Mihomo core, distinct local/node loopback traps, HTTP/CONNECT/SOCKS, internal-name pinning, scoped remote grant, Rule/Global, and A/C behavior |
| `proxy-gost` | Patched relay build and vendored HTTP parser tests |
| `browser-privacy` | Final native browser policy/locks and offline launch behavior |
| `waywallen-vm` | Default-off behavior, manual start and stop, and persistence across logout and reboot |
| `browser-sandbox-vm` | Real Wayland Firefox, system-root TLS and invalid-certificate rejection, parent isolation, audio, portal grants, link reuse, generation/restart, and fail-closed proxy lifecycle |
| `browser-ech-vm` | Confined real Firefox/Mihomo core, native HTTPS discovery, ECH vs. GREASE, key/no-ECH retry, untrusted rejection, certificate errors, cover-name target preservation, and A/C behavior |
| `browser-ech-uniform-vm` | The same real browser paths and policy consumption with `proxyOnly=true` |
| `proxy-control-vm` | Production systemd launcher/netns, capabilities, localhost broker, overlap/link/resume recovery, authorization, DNS, and bidirectional C revocation |
| `proxy-managed-netns-vm` | Registered TLS sources, preserved core/authority/established TLS connections after rejection, automatic rotation, structural rejection, full readiness, strict inlet, C revocation, and source switching in the production core namespace |
| `proxy-uniform-vm` | Production Mihomo core under uniform proxy policy: fresh TCP/UDP DIRECT refusal, dual-stack UDP, native IPv6 TUN, and recovery |
| `proxy-network-vm` | Broad kernel fault injection: modes, DNS, leases, sleep, guests, TPROXY, and recovery |

For example, build related packages and quick checks together:

```sh
nix build --no-link .#checks.x86_64-linux.proxy-core \
  .#checks.x86_64-linux.proxy-gost .#checks.x86_64-linux.proxy-profile \
  .#checks.x86_64-linux.proxy-control .#checks.x86_64-linux.proxy-control-config \
  .#checks.x86_64-linux.proxy-regressions
nix build --no-link .#checks.x86_64-linux.proxy-control-vm \
  .#checks.x86_64-linux.proxy-network-vm .#checks.x86_64-linux.proxy-target-vm
nix build --no-link .#checks.x86_64-linux.proxy-egress-config \
  .#checks.x86_64-linux.proxy-egress-rules .#checks.x86_64-linux.proxy-egress-vm \
  .#checks.x86_64-linux.proxy-egress-control-vm
nix build --no-link .#nixosConfigurations.lfour.config.system.build.toplevel
```

`proxy-control-vm` and `proxy-managed-netns-vm` test the production helper and core namespace, `proxy-network-vm` covers broader fault injection, and `proxy-core-netns-vm` runs an isolated prototype topology. On memory-constrained machines, build VM targets one at a time with `--max-jobs 1`. After activating, verify readiness and real app traffic on the live host.
