# Proxy core and permissions

English | [简体中文](CN/proxy_CN.md) | [Documentation](README.md)

## Controlled subscription sources

This host enables `controlledSources=true`, fixed source trust and blocking content audits. Manage subscriptions in the local WebUI or with `mihomo-source`. Adding, editing, selecting or revoking a subscription requires administrator approval. Refreshing the selected subscription uses the existing authorization.

Behind the scenes, an unprivileged worker fetches HTTPS subscriptions and registered providers, verifies certificates, and pins public addresses, while the renderer expands providers into inline nodes using the listeners, DNS, TUN, and geodata declared in Nix. Each source ID is unique, and its definitions and accepted snapshots live in a root-private local registry (see [source registration](operations.md#source-registration) for the full workflow).

Downloads enforce standard TLS hostname verification, pinned public socket addresses, exact approved HTTPS redirects, an 8 MiB per-response limit, a 32 MiB combined budget, and a worker deadline. The default User-Agent is `clash.meta`, though an endpoint can register a single-line ASCII `user-agent` up to 256 characters (custom UA and credentials are permanently stripped after a cross-origin redirect). YAML aliases and duplicate keys are rejected.

Node domains are pinned while keeping their TLS identity; up to `max(1, node_count // 5)` unresolvable nodes may be dropped, though non-public answers and rule-referenced empty groups still reject the candidate. The renderer supports `select`, `url-test`, and `fallback` groups whose members are explicit or reference registered providers:

| Field | Accepted value |
|---|---|
| `url` | Latency-test URL: HTTPS, or HTTP on default port 80, without credentials or fragment |
| `interval` | Integer, 1–86400 seconds |
| `tolerance` | 0–60000 ms |
| `timeout` | 100–60000 ms |
| `max-failed-times` | 1–100 |
| `lazy` | Boolean |
| `expected-status` | HTTP status expression |

`load-balance`, dynamic filters, `rule-providers`, and provider filters/overrides are unsupported. Controlled sources also require protected node data channels: HTTP and SOCKS5 require authenticated TLS and are TCP-only (SOCKS5 TLS protects association setup over TCP, while native UDP datagrams stay plaintext); Shadowsocks requires an approved AEAD cipher and shared secret; VMess requires authenticated TLS or VMess AEAD (`alterId: 0`, approved cipher, valid UUID); VLESS requires authenticated TLS on a supported carrier; and Trojan, Hysteria2, TUIC, and AnyTLS use their supported authenticated transports. The source renderer drops unsupported variants and rejects the candidate if no usable node remains or a required route/group breaks, while the managed core rechecks the effective profile (including restored snapshots). AnyTLS participates in `Rule` routing and can also serve as a fixed egress when the node declares `udp: true`—carrying application UDP over its TCP/TLS connection while the host transport policy permits only TCP to that node.

Nodes that need DNS to obtain ECH configuration, including TUIC, stay out of `lf-remote`, `lf-dns`, fixed exits and chains. Otherwise the exit could need its own DNS transport to connect. The renderer recognizes case and underscore aliases such as `ECH_OPTS`. Ordinary subscription groups can use these nodes through a separate DNS path. Nodes with inline `ech-opts.config` remain eligible. The core rechecks fixed exits and chain nodes when loading a snapshot.

A private manifest records the source ID, revision, response hashes, transformer, policy, rendered YAML, dropped-node count, and geodata, and is included in the snapshot digest. Registrations and approvals live under root-private `/var/lib/mihomo-source/sources/<id>`, protected by a shared `source.lock` around the atomic `selected` pointer.

Approved snapshots survive switching and reboots. Fetch failures keep the prior selection, while parser, audit, or health failures preserve the authorized runtime snapshot—so `Active source` can temporarily differ from the requested selection until checks finish.

Queued updates require fresh, complete **B** health evidence both before validation and before commit. If connectivity drops, the worker releases the operator lock and checks again when health returns. A change of source, revision, routing or authorization generation invalidates the request. A timeout cannot turn a deferrable name change into a core restart.

The apply service checks a downloaded candidate before interrupting a ready core. When only the response formatting or comments change and the source, policy, egress, rendered configuration and assets match the authorized baseline, the core keeps existing connections open. A transient HTTP probe failure won't trigger a restart for that update. The supervisor still needs a fresh full health proof to renew the kernel lease. During renewal the identity relay can use the remaining time on the last confirmed lease for that generation.

With controlled sources, `auto` refresh and enforced content auditing, a healthy **B** in `rules` mode can defer display name changes. The service checks the source data, rendered configuration and live selections against the accepted snapshot. If only leaf names and their corresponding group references change in place, `proxy-status` shows `checked · node name changes deferred`. The interface and existing connections keep using the running snapshot. Other updates must pass the normal audit and the applicable selection checks. Before reloading, the core saves the audited manual choices and reads them back so list reordering cannot silently replace an implicit default.

A rejected candidate can leave an eligible authorized snapshot running. To import a new configuration, the system enters **C** before restarting the core and running startup checks again. Before health probes, the coordinator checks the transport firewall against the staged digest. In `proxy-only` it loads the candidate's pinned endpoints while the application lease remains revoked. If no compatible fallback exists, **C** stays active. An interrupted routing transaction preserves proxy intent and resets unfinished routing to a verifiable state. Run `mihomo-on` to retry.

When two mixed HTTP targets are configured and enough probe time remains, the supervisor kicks off the second target after two seconds if the first hasn't finished yet. Passing requires both HTTP success and exact route proof—any observed route violation fails the round, and DNS/TUN checks still gate authorization.

In `rules`, the strict inlet and core health checks use `lf-remote`. Managed encrypted DNS uses `lf-dns`. Ordinary apps follow the subscription rules and fall through to `MATCH`. All three groups can share one node. Cached answers can return immediately after the DNS transport fails. A working DNS session alone says little about the strict inlet or ordinary HTTPS.

In healthy **B**, automatic refresh checks the current `lf-dns` node and up to three alternatives about every 30 seconds when time permits. The survey rotates through the catalog and runs early for a new refresh request. It stays off the startup path. Successes remain on file for 30 minutes and failures for one minute. History only affects the order of checks. A trial requires fresh observations.

When mixed HTTP fails, the supervisor checks whether the managed validator returns a real address and whether candidate nodes can establish HTTPS sessions with the fixed DoH endpoints. In **C** these checks can run concurrently. A batch covers the selected node and up to seven alternatives, with at most 2.2 seconds per DoH target within the existing 18-second health budget. A previous round with working DNS gives the strict inlet priority.

Background changes require a failed current session, a working alternative and successful resolution during the trial. If the old session failed and the validator is still cold, **C** may retain an authenticated replacement while waiting for real answers. Applications remain blocked. If remote service degrades in `rules` under **B**, the existing lease can run to its original deadline. Only a complete successful round renews it.

This host enables `my.proxy.recoverStrictExit` and `my.proxy.recoverApplicationExit`, both off by default. In healthy single-hop **B** under `rules`, the core measures the strict and default application exits separately. It opens two fresh HTTPS connections per address family to [Cloudflare’s trace endpoint](https://developers.cloudflare.com/fundamentals/reference/cdn-cgi-endpoint/) at `one.one.one.one` through the selected remote node. Cloudflare sees the exit addresses and request timing. The core checks the reported country or territory against a read-only copy of [DB-IP City Lite](https://db-ip.com/db/download/ip-to-city-lite) in the VM. It keeps each selector’s reference in memory, checks it about every five minutes and lets it expire after 15 minutes. A manual choice, even selecting the same node again, or a core restart clears the reference.

After repeated failures, the system checks the current node and up to five alternatives against the same HTTPS target. Similar names get an early check. Names have no role in verifying the city. If the entire batch fails, the strict inlet can try one other registered target within the same deadline.

The two observations within each address family must agree on a city. IPv4 and IPv6 may resolve to different cities in the same country or territory. If both IPv6 connections fail to dial or close before TLS is established, the core can record an IPv4 reference (`ready-ipv4`). A timeout, certificate error, partial response or missing location cannot establish an IPv4-only reference.

If the current node fails, the core compares up to two responsive alternatives per round. It prefers matches for every observed city and accepts other cities in the same country or territory. Each candidate must cover all verified address families. A dual-stack replacement for an IPv4 reference makes both families mandatory for later switches. The result lasts five seconds and covers only that candidate and selector revision.

- In **C**, two rounds of mixed HTTP failures on the same snapshot, policy and `lf-remote` selection allow the supervisor to compare exits over HTTPS to fixed addresses even if managed DNS fails. A strict trial waits for working DNS. Mixed and TUN traffic must traverse the same candidate and DNS and routing checks must pass before **B** can resume.
- In ready single-hop **B** under `rules`, a desktop probe checks system DNS, ordinary HTTPS, strict Unix relay `CONNECT` and strict HTTPS about once a minute. Failures prompt faster retries. Two ordinary HTTPS failures with working DNS on the same selection trigger the application check. Only direct remote members of the manual `MATCH` selector shared with `lf-remote` qualify. System DNS and ordinary HTTPS must then pass as the desktop user. `proxy-application-check` is read-only. Desktop samples cannot renew the kernel lease.

On a two-hop route with desktop checks enabled, a node or transparent HTTP failure can trigger a new sample while **B** is ready. The timer checks for a failure from the same route and entry instance within the past 30 seconds. It waits at least a minute after the previous sample before starting a new check for an alert. The journal marks these samples with `epoch` and `after`. They describe the desktop path at the time of sampling and cannot switch nodes or authorize traffic.

Failed or expired trials roll back automatically. Manual choices take priority. This rotation excludes single-hop `proxy-only`. Two-hop routes use the per-hop checks described below. **Routes & nodes** and `proxy-status` report responsive alternatives, reasons for holding a selection and recent switches. The observation covers the test destination at that time. Providers may use other IPs for other sites or change their NAT mappings on the same node. Subscription rules and user-selected automatic groups can also route traffic independently.

`mihomo-off` revokes runtime authority and retires the current routing epoch, leaving **A** with routing shown as inactive while keeping the source's accepted baseline for the next startup. With automatic refresh on, the next `mihomo-on` prefers an accepted snapshot matching the current source revision, managed policy, and renderer settings (recording `restored`), still repeating parser, content-audit, and digest checks while gating **B** on live health. Because the shared blocklist uses a stable policy path, validated blocklist updates don't invalidate accepted baselines. If that restored snapshot keeps failing startup health checks, the coordinator retries once in **C** with a pending download from the same source, skipping candidates already rejected by health or audit; it fetches a fresh candidate only when startup fetching is allowed. Both paths still pass the normal parser, content-audit, and health gates, and the CLI and WebUI `mihomo-on` use the same recovery. The coordinator coalesces startup and timer requests (keeping them pending in **C**), and in **B** triggers the downloader after 90 continuous seconds of verified health under the same boot, snapshot, policy, and routing selection. Scheduled and manual refresh requests follow the same gate; in **A**, downloads run directly to prepare for the next proxy startup. In **B**, a successful download queues its exact candidate for apply (if another import or rollback is running, the apply service waits and rechecks selection, registration, and digest before retrying), while foreground core startup can finish in parallel; `mihomo-off` cancels queued downloads and applies. Update activation and rollback release the control lock before restarting the core, so `mihomo-off` can stop the core and return to **A** first, and automatic activation refuses to bring the proxy back after direct mode was requested. The host route for the core's fake-IP range also exists only while proxy routing is enabled and is removed in **A**, so stale synthetic addresses are not sent into a stopped core. With runtime routing, explicit commands can apply a downloaded candidate in **C** or fetch a fresh one under a short kernel lease (see [recover a registered source](operations.md#recover-a-registered-source)). A first import without an accepted baseline uses the available candidate and the normal health observation window; stopping and restarting never waives structural checks.

The content audit compares node identity, credentials and transport against each source’s accepted baseline. The host can approve `node_identity`, `node_authentication` and `node_transport` changes automatically. A separate check protects the active `MATCH` and `lf-remote` choices during automatic Rules updates. The same logical server can receive new validated addresses or credentials. A missing member, changed logical peer or uncertain selection keeps the current snapshot active and identifies the affected group.

Without a live catalog at startup, the system checks all possible cached choices and defaults. If this check alone held a candidate back, a subsequent attempt in healthy **B** can review the same candidate using verified live selections. Parsing, content audit and health acceptance still apply. The core measures fresh exit references after a restart.

In the reusable module, `my.proxy.subscriptionAuditAutoApprove` defaults to `[]` (disabled). Enabling it requires controlled sources, `profileRefreshPolicy="auto"`, `subscriptionAudit="enforce"`, and an accepted baseline: every deny category must be in the configured list, with no unresolved findings. The audit compares permissions across node names—an alias of an unchanged leaf keeps its classification, while a new leaf without equivalent permissions must satisfy all three approval categories. Private or metadata addresses, cert-verification bypasses, plaintext credentials, unauthorized `hosts` overrides, protected-route changes, sensitive-route changes in either direction, and malformed input still block import. Each automatic approval record lasts five minutes and binds candidate, baseline, source revision, managed policy, validator policy, and audit policy; import repeats parser, approval, and blocking-audit checks before health acceptance or rollback. Setting the option back to `[]` disables auto-approval without relaxing checks on existing records (see [source registration](operations.md#source-registration)).

When neither address family gives a usable answer and resolution encounters a temporary error, the worker retries only the affected hosts once within the shared deadline, using the same download and gateway. Public address and policy checks still apply.

Source downloads and node-address pinning use the filtered real-address gateway on `127.0.0.1:1056` independently of **B**'s fake-IP answers (only `mihomo-fetch` and root can query it directly). The worker rejects non-public answers and verifies HTTPS certificates; subscription downloads, pinned node endpoints, and **C** recovery all require native addresses and refuse synthesized addresses under `nat64Prefixes`, though one usable family can stand in when the other is down. Downloads validate the full address set before connecting and retry public addresses within one deadline while preserving HTTPS hostname and cert checks. A controlled source can pin up to two alternate public addresses for a TCP-backed node: a failed dial or a 250 ms delay starts the next attempt (at most two concurrent dials per race), TLS keeps the original node identity and cert policy, and fixed exits can use those alternates when the operator picks an identity that includes them (single-address grants, the WireGuard relay, and native UDP/QUIC keep their fixed endpoints). Website TCP dials apply the same timing to locally validated destination addresses, forwarding data only on the winning connection. If no usable answer remains, refresh fails without falling back to system DNS. Fresh lookups in `rules` use infrastructure Unbound's DoT path (`unboundDotInProxy=false` limits that path to eligible cached or local answers), while runtime `proxy-only` uses the core application validator ([resolver paths](dns.md#restricted-socket-guest-dns)).

## Visibility and trust

| Participant | Information it can observe |
|---|---|
| Browser and destination | Application content; the destination also knows accounts/cookies and exit address |
| Local HTTP proxy/core | CONNECT names, DNS and routing metadata, and plaintext HTTP content |
| Access network / DNS service | Transport addresses and timing; the resolver knows queries it answers |
| Entry/exit operators | Adjacent addresses and flow timing; an exit sees destination metadata and plaintext HTTP |
| Colluding operators | Additional correlations; local health probes cannot establish their honesty |

Status reports `controlled-fetch`, `legacy-unverified`, or unknown provenance separately from mode, routing, and availability, and shows the latest refresh result, audit categories/counts, and the last automatic approval (unique node count and timestamp). HTTPS certificate checks authenticate the download connection, though publisher content signatures aren't checked because no publisher verifier is configured: automatic checks catch identifiable risks, not who initiated a rotation or whether a publisher is authentic (domain diffs can't tell an operator rotation from a malicious swap). TLS protects authenticated content, while ECH and separate profiles do not hide accounts, destination IPs, or timing—an operator can still log or collude.

For startup and failover diagnostics, check the journal for `mihomo`, `mihomo-entry`, `proxy-mode` and `mihomo-chain-watch`. Guest process output stays out of the host journal. The WebUI exposes sanitized health and routing summaries.

## Components and identities

| Component | Identity and permissions |
|---|---|
| `mihomo.service` | Stages the snapshot in the private network namespace. The host launcher and VMM run without capabilities. The core UID gets `CAP_NET_ADMIN` and `CAP_NET_RAW` inside the exit guest |
| `mihomo-validate` | Parses candidate snapshots without network capabilities |
| Desktop controller forwarder | Runs as the desktop UID and forwards the protected Unix socket |
| Source broker and fetch worker | The system broker verifies the caller and the constrained worker validates and downloads sources |
| Local WebUI | Runs on demand as the desktop UID and submits a restricted set of authenticated operations |

The system owns service settings, authorized snapshots, logs, and the writable core cache. The core continues to follow the active system policy after the browser or desktop session closes. See [local authorization](operations.md#webui-and-local-authorization).

## Compatibility imports

An explicit compatibility path exists for exercising older profile formats: it reads bounded desktop-owned files, validates candidates under a separate identity, and preserves snapshot authorization and asset checks, though this host sticks to controlled sources.

### Refresh policies

`my.proxy.profileRefreshPolicy` defaults to `strict` (requiring a new `mihomo-on` window for changed desktop profile YAML); this host sets `auto`, allowing changed YAML to be imported while proxy intent is active once input, parser, content-audit, and digest checks pass. Unchanged YAML follows the normal restart path and reuses authorized geodata; desktop profile updates alone never trigger an import, managed geodata downloads stay off (even to replace a missing or corrupt database), and `mihomo-off` revokes authority and blocks desktop profile updates from restarting the core.

A validated candidate enters `verifying`. The verifier runs every 10 seconds. It needs at least 60 seconds of observation and a fresh successful health check for that digest before marking it `accepted`. Further imports during observation keep the last accepted baseline. If the candidate is serving **B** and the current health report shows a first transient failure or degraded `rules` connectivity, the verifier leaves it pending for a repeat check up to 90 seconds from the start of observation. This never extends the kernel lease.

Startup imports always get the full 60-second window. On subsequent imports with a settled fallback, two consecutive fresh full-health failures on the same candidate and policy can trigger rollback after `my.proxy.profileRefreshFailureGraceSeconds` (default 20 seconds, range 20–60). Rollback restores the baseline and its authority, restarts `mihomo.service` and records `rolled_back`. On first import, DNS or controller observation failures leave the candidate pending. A definitive refusal clears the snapshot and its authority. Check `proxy-status` for readiness. In **C**, only the limited recovery session checks are available on the desktop.

At startup under `auto`, candidate read or validation errors keep an intact authorized snapshot (`fallback`), failing with exit 78 if no valid fallback exists; the launcher always runs the effective snapshot. Rejected digests are pinned for one hour (reused across ordinary restarts without extending TTL, though controlled sources with auto-approval recheck audit rejections against current policy). Within the same boot, controlled sources keep health-failure pins across `mihomo-on`/`mihomo-off` for their remaining TTL so the same bad candidate isn't approved again; both commands cancel pending health checks, and compatibility imports clear their pins. `/run/proxy-mode/profile-refresh.json` (`0644`) atomically publishes policy, latest result, truncated 12-char digests, fixed failure reason, timestamps, audit categories, last auto-approval, and up to 20 history entries—never URLs, credentials, node names, private paths, or raw parser output.

### Content audit

`my.proxy.subscriptionAudit` supports `off`, `warn` (module default), and `enforce` (used here), running offline as capability-free `mihomo-validate` between `-t` and snapshot commit (`off` only disables this extra check; managed parser and digest checks always run).

The audit checks node server addresses, `skip-cert-verify`, empty or invalid groups, YAML key structure, `hosts` mappings, and provider config changes against the last settled YAML (`subscriptionAuditProtectedRoutes` enforces required route classes for exact domains even on first import; `sensitiveDomains` compares suffix routes against the accepted profile; mutable providers keep the trust model below). The Sops-encrypted `insecure_sources` allowlist ([Sops allowlists](../system/secrets/whitelist.yaml)) controls early stripping of `skip-cert-verify` leaves before address resolution—combined losses from unresolvable nodes and literal loopback placeholders are capped at `floor(remaining_nodes / 5)` (at least 1). Put one registered source ID per line (blank lines and duplicates are fine; a missing/unreadable file, invalid UTF-8, or malformed ID disables sanitizing for all sources, leaving those leaves for later checks). Intentional non-public node endpoints must be listed in `my.proxy.subscriptionAuditServerCidrs` (which grants no app access; multicast is always refused).

`my.proxy.remoteOnlyCatchAll` (enabled here) tells the controlled source renderer to walk the final catch-all policy and its group references, stripping `DIRECT` and other non-proxy members across any subscription group names while rejecting empty or cyclic groups (shared groups lose those manual choices; explicit `DIRECT` rules and unrelated groups stay intact, and dynamic provider routing still needs a conclusive audit under `enforce`).

Every import—including the first—checks `hosts` mappings against `my.proxy.subscriptionAuditAllowedHosts` (default `{}`, blocking all subscription `hosts` overrides):

```nix
my.proxy.subscriptionAuditAllowedHosts = {
  "service.internal" = "192.168.1.10";
};
```

`my.proxy.sensitiveDomains` (default `[]`) checks user-chosen suffixes across ordered `DOMAIN`, `DOMAIN-SUFFIX`, `DOMAIN-KEYWORD`, and `MATCH` rules with statically resolvable groups to catch proven `DIRECT`-to-proxy or `DIRECT`-to-reject shifts (mixed routes, `GEOSITE`, `GEOIP`, logical rules, and dynamic groups conservatively return `unknown`; this is not a full Mihomo evaluator, and infra targets aren't added automatically). `my.proxy.subscriptionAuditProtectedRoutes` declares expected `direct`, `proxy`, or `reject` routes for exact domains (health and delay-test domains default to `proxy`; add your subscription and update domains here)—each candidate must prove every protected route, and indeterminate rules or groups fail compliance.

Under `enforce`, any deny verdict, worker failure, or indeterminate sensitive/protected route blocks import (`blocked by audit` or `audit indeterminate`). `warn` logs findings and proceeds. Structural warnings flag large rule/node count swings, host concentration, new plaintext credential nodes, and broad geographic routing shifts, publishing only fixed categories and counts.

## Managed profile and controller

Nix defines the listeners, marks, DNS, TUN, and target guards that the managed core loads and enforces at startup, while the WebUI exposes a scoped set of operations like status, node selection, latency checks and throughput tests.


On restart, a generated profile differing only in system-owned `mode` and `tun` fields reuses the accepted snapshot (any other change still needs `mihomo-on`). The root policy also provides the shared domain-filter store path, additions, and exceptions: the core checks DNS before hosts/cache/fake-IP and application targets before TCP/UDP dialing so delegated HTTP/SOCKS lookups follow the same list as system DNS (internal bootstrap queries use the filter too, with separate transport and target-validation scopes; see [DNS](dns.md) for split DNS, native MagicDNS, and literal-IP boundaries).

| Controller operation | Managed behavior |
|---|---|
| `GET` / `HEAD` / `OPTIONS` | Desktop clients can inspect the version, configuration, rules, nodes, groups and providers. Ordinary DNS and delay checks require **B** authorization |
| `PUT` / `DELETE /proxies/<name>` | Select or release a node in single-hop `rules`. Fixed exits and chains require the system service for node changes and return `403` on direct writes |
| Listing or closing connections, logs, live traffic and debugging | Desktop requests return `403`. System health checks can read connections and logs through the private interface |
| `PATCH /configs` | Empty patch, `mode`, or `tun` returns `204` without applying; any other field returns `403` |
| `PUT /configs` | Returns `204` without applying (desktop profile reload cannot replace the system-rendered profile) |
| Other writes | Forbidden by default |

The core runs in `rule` mode. The desktop interface denies unlisted operations by default. Both controllers forbid disabling rules, changing providers, geodata or storage, restarting and upgrading. The system uses Unix peer credentials to distinguish root from desktop requests. The same checks apply to single hops and chains, including requests forwarded into a VM.

Desktop node, group, and provider latency tests hit the exact HTTPS endpoint in `my.proxy.delayTestUrl` (the controller maps Verge's built-in fallback URL there, caps each dial at 10 s with up to 30 s batch scheduling, counts only successful HTTP responses, and skips built-in direct adapters in group/provider batches). Desktop DNS queries and ordinary delay tests require active **B** authorization and are cancelled if it expires or is revoked (in **C**, the desktop can read state and run the limited checks below; root recovery DNS queries over the direct Unix socket use configured probe names). The core uses unified delay (measuring a second request on a reused connection when possible, while recovery probes finish on the first response; cold DNS, socket setup, and first TLS handshakes still affect new app connections). Here, `my.proxy.delayTestUrl` is the `gstatic` endpoint; if a health round proves the primary failed while `my.proxy.delayTestFallbackUrl` succeeds through the expected proxy, desktop tests can use the fallback for that 60-second proof window (check `proxy-status` and retest once the lease recovers). Desktop tests share 64 dial slots (64 starts/s, burst 128, up to four group/provider batches with 32 workers each and a combined limit of 48 batch dials), automatic checks have their own 10 slots (10 starts/s), root probes over the Unix controller have separate slots, and fixed exits stay pinned during delay tests.

A managed group delay test preserves the manual selection of a `url-test` or `fallback` group and its saved value, even when the client omits `keep-fixed` or sends `false`.

In blocked `rules` mode, a separate recovery check verifies the installed blocking policy, proxy intent and core generation. It connects only to fixed IP-address DoH targets through approved remote nodes. The controller allows 32 starts per second, 32 concurrent probes and a single group batch with 24 workers and a 35-second deadline. A reading measures time through the first response. It cannot authorize apps or update ordinary latency history. A generation change or withdrawal of proxy intent cancels the check.

The WebUI measures throughput over HTTPS to `speed.cloudflare.com`. In rules mode the core dials the requested remote node. In fixed-exit mode a separate worker receives temporary access to one reviewed candidate. Both paths validate destination addresses and TLS certificates and refuse redirects. Downloads must match the requested size. Uploads send freshly generated random bytes and wait for a successful response. These tests leave routing, latency history and authorization proofs unchanged. Session loss, lease expiry or a change of source or routing stops the test. See the [operations guide](operations.md) for sample sizes and traffic estimates.

At startup, `url-test` and `fallback` groups can share each node's first successful measurement when they use the same static nodes in the same order, with identical targets, timeouts and success criteria. Two groups with 120 nodes therefore run 120 latency tests if every first attempt succeeds. The other group retries failures. Each group chooses its own route and keeps its own interval and lazy scheduling after startup. Reloading the policy cancels pending shared checks. Manual latency tests, session diagnostics and health probes for authorization make their own requests.

## Subscription trust in compatibility mode

`my.proxy.subscriptionTrust="source"` treats proxy providers as trusted mutable sources, whereas `"fixed"` refuses providers so inline nodes are bound to the authorized YAML snapshot. Preflight summarizes counts, source hosts, and cert-verification requests without leaking URLs or credentials (for controlled sources, run `sudo proxy-control preflight` to read root-owned source state).

Outside controlled sources, the managed parser refuses certificate-verification bypasses on inline nodes and provider nodes. Configure valid certs or CAs on nodes (`remoteTargetGrants` with mutable providers also needs `allowDynamicRemoteGrants=true`). Preflight checks profile, assets, and managed parser; providers are checked by the core on load/refresh, with the snapshot's `proxies/` symlink pointing to writable `/var/lib/mihomo-core/proxies/` (HTTP providers try cache first, fetch remotely on cache rejection, retain their last accepted nodes/cache if a refresh fails, keep fallback payloads during init failures, and retry automatically when their update interval is positive). Fast snapshot checks compare file identities, permissions, sizes, and `ctime`/`mtime` against the last full verification, forcing a full SHA-256 pass on auth/metadata changes, every 60 seconds, on startup/import, or inside sandboxes without a visible boot ID. Snapshot files and verification records are writable only by root.

## Routing policy

This host enables `my.proxy.runtimeRouting=true`, letting you switch between the two **B** routing submodes without rebuilding:

```sh
mihomo-routing rules
mihomo-routing proxy-only APPROVED_NODE_ID
```

From **A**, authorize `mihomo-on` first. System authorization is required to switch between `rules` and `proxy-only`, enable or disable a chain, or change whether Firefox Identity shares either hop with the system. The controller checks the current route before prompting and rechecks the session and selection after approval. Changing nodes or editing reserves on the same route and automatic failover need no administrator prompt. Other programs running as the desktop user can also select eligible nodes in **B** and **C** with proxy intent. Switching can interrupt existing connections.

The CLI reports the active mode or the reason for failure. Use `proxy-status` for the routing selection, transaction epoch, observed core mode and protocol coverage. Both modes use `mode: rule` so Mihomo evaluates the rendered rules.

`rules` keeps subscription conditions (including domestic `DIRECT`, profile `REJECT`, and managed probe overrides), whereas runtime `proxy-only` pins all supported application traffic—native TCP/UDP, explicit proxies, strict Firefox, and both DNS validator transports—to a single fixed leaf from the accepted source's remote catch-all (auto-testing, fallback, and rule-group selection cannot swap it, `DIRECT`/`COMPATIBLE` remain refused, and original rules/groups/nodes are saved separately so switching back to `rules` restores them).

Run `mihomo-node list --fixed` to list candidates and `mihomo-node use APPROVED_NODE_ID --fixed` to pick one (root equivalents: `sudo proxy-control egress list` and `sudo proxy-control egress APPROVED_NODE_ID`). Changing exits runs through **C**, closes old TCP streams and UDP associations, and requires fresh health and authorization (re-selecting the same ready ID is a no-op; node failure holds **C** rather than failing over). Exit IDs bind the full pinned node definition (`egress_requested` and `egress_epoch` alongside routing epoch and snapshot), survive `mihomo-off`/`mihomo-on` and switching to `rules` within the current boot, and reset on reboot. If a source changes the chosen node's address, credentials, or transport, accept the update in `rules` first and then pick the new ID; similarly, if a system rebuild replaces the active policy or health artifacts and leaves an older-generation selection active, run `mihomo-routing rules` to start a new rules transaction and then `mihomo-node list --fixed` to pick an exit for the new policy.

`proxy-status --json` reports `capabilities.egress="fixed-leaf"` in strict mode, with `capabilities.udp_declared` showing the adapter's UDP flag (`unsupported` when missing, `not-probed` otherwise; IPv6 depends on the node, and unsupported requests never fail over). If you need active UDP checks, set `my.proxy.udpHealth.address` and `my.proxy.udpHealth.port` to an approved public literal UDP echo server: in healthy transparent `proxy-only`, a timer sends one nonce every two minutes as an ordinary desktop socket and reports `verified`, `no-reply`, or `error` in `capabilities.udp` (150-second TTL, advisory only—it doesn't affect leases, refreshes, or exit choice). `capabilities.remote_nat="not-measured"` reminds you that a single node may still use different NAT addresses across TCP/UDP or destinations.

Every switch enters **C**, revokes **B** authorization, closes the old core and relay flows, and recreates the namespace with the selected policy. The transaction returns when the core passes parsing, content audit, listener, routing, DNS, and TUN checks and obtains fresh **B** authorization. Gost and host DNS converge independently. Use `proxy-control wait proxy` when work needs both services. Core failures hold the requested mode in **C**, and repeating a ready selection keeps the running core if the snapshot still matches. [Readiness and diagnostics](operations.md#state-and-diagnosis)

With chaining disabled, `mihomo-off` returns to **A** and remembers the routing choice for the next `mihomo-on`. If a chain is selected, `mihomo-off` clears it and resets routing to `rules`. Rebooting resets the choice to `rules`, and `bootMode` controls whether the new boot starts in **A** or requests proxy.

`proxy-only` requires an accepted local source for the current revision with pinned literal node addresses—complete health acceptance in `rules` before your first offline strict startup on a new revision. Switching and strict startup need no direct DNS or subscription download (app and worker DNS use locally validated answers over remote encrypted transports; see [DNS](dns.md#mode-b-managed-mihomo-dns)), while LAN, multicast, time sync, Tailscale, and inbound service replies are disabled (leaving only scoped DHCP, NDP, and necessary transport errors; see [strict egress](egress.md#proxy-only-egress)). In the reusable module `runtimeRouting` defaults to `false` (enabling it requires controlled sources, isolated TUN, local DNSSEC, strict encrypted DNS, and a kernel lease; keep legacy build-time `proxyOnly=false` when using runtime routing).

### Isolation backend

Both Rule routing and Proxy-only use KVM MicroVMs. The machine needs an x86-64 host with working KVM and TUN. Mode **A** stops both guests. A single hop starts the exit guest with 2 vCPUs and 768 MiB of RAM. A chain adds an entry guest with 1 vCPU and 512 MiB. These are guest allocations. Host processes, probes and caches also consume memory.

The host keeps the routing policy, firewall, external health checks and authorization leases. Each guest has its own kernel and network namespace. The exit runs Mihomo, TUN and the local DNSSEC validators. The entry only serves the configured TCP tunnels. Each receives a sealed configuration for its role, with no host directory mount. Only the single-hop exit uses a private 64 MiB cache disk. Short-lived candidate and speed probes still run in restricted host namespaces. Both browser paths share the exit guest.

Chains accept only nodes with protected transports. With AnyTLS, the exit VM establishes a TLS session with the remote exit node. The entry forwards that byte stream. There is no additional encrypted tunnel between the VMs. The entry can observe the remote exit address, traffic volume and timing. The exit guest accepts only replies to established connections from the entry. Host management uses a separate private link. The host and its administrators are trusted and privileged host processes can observe or interrupt transport. Use HTTPS to protect traffic beyond the remote exit. Traffic matching `DIRECT` follows the direct route.

Check `isolation_backend` in `proxy-status --json` or open **Routes & nodes**. A guest failure leaves traffic blocked until the path is healthy again. Use `mihomo-off` in **B** or **C** to restore direct mode and the network portal.

Before upgrading, run `mihomo-off` and verify **A**. Keep a known working NixOS generation for rollback. Run `sudo nixos-rebuild boot --flake .#lfour` from the repository and reboot. Boot starts in **A** with the routing choice reset to `rules`. Reapply the desired route and wait for fresh checks.

### Two subscription hops

In **Routes & nodes**, choose **Rule routing** or **Proxy-only**. Leave **Proxy chain** unchecked for a single hop. Rule routing uses the subscription rules, while Proxy-only needs a fixed exit. Check **Proxy chain** to choose an entry, an exit and reserves for either mode. The top of the panel shows the active route. Review changes at the bottom and confirm to apply them.

Choose two distinct TCP nodes from locally accepted subscriptions. The current subscription supplies the rules. Each additional subscription must already have a health-accepted snapshot for its current registration. Use the full IDs returned by `--chain list`. You can set the mode, both hops and `--identity-exit IDENTITY_ID` in one command. Omitting the mode keeps your current one.

```sh
mihomo-routing --chain list
mihomo-routing rules --chain on ENTRY_ID EXIT_ID
mihomo-routing proxy-only --entry-backup ENTRY_B --exit-backup EXIT_B --exit-backup EXIT_C
mihomo-routing --identity-exit IDENTITY_ID --identity-backup IDENTITY_B
mihomo-routing --identity-entry PRIVATE_ENTRY_ID --identity-entry-backup PRIVATE_ENTRY_B
mihomo-routing --identity-entry follow
mihomo-routing --exit-backup none
mihomo-routing --identity-exit follow
mihomo-routing rules
```

**Return to a single hop and keep the proxy running.** Uncheck **Proxy chain**, choose a mode and select **Return to Rule routing** or **Return to Fixed egress**. From the terminal, `mihomo-routing --chain off` keeps the current mode and reuses a valid single exit for Proxy-only. To set the mode at the same time, use either command below. Get the single exit ID from `mihomo-node list --fixed`.

```sh
mihomo-routing rules --chain off
mihomo-routing proxy-only SINGLE_ID --chain off
```

The host confines entry traffic to `lf-mihomo-entry` and the approved first node for each path. The exit path in `lf-mihomo-core` reaches the selected second node through a private TCP relay. With the chain on, `rules` keeps explicit direct and rejected traffic. The same `remoteOnlyCatchAll` setting applies with and without a chain. If a referenced group still mixes remote and direct actions after that policy is applied, activation fails. Remote UDP is blocked in both modes. In `proxy-only`, applications and managed DNS use the chain. The two nodes may share an operator or a public IP.

Firefox Identity follows the system chain by default. Select **Separate Firefox Identity exit** to keep the system entry and choose another exit. Select **Use a separate Firefox Identity entry** as well to choose both hops independently. You can pass `--identity-entry` and `--identity-exit` together. Use `--identity-entry follow` to share the entry again or `--identity-exit follow` to follow the whole system chain.

The two paths share the same pair of guests. Each independent chain has its own credentials, fixed TCP relay, exit connections and DNS path. Firefox Identity also requires a fresh HTTPS check. Check `chain` and `identity_ready` in `proxy-status --json`. If only the identity path fails, that browser loses access while the system can keep using its valid lease. A shared entry or system path failure blocks both in **C**.

**Test before selecting a node.** In a paired session with **B** ready or **C** verified, check **Proxy chain** and click **Browse nodes** or scroll to **Chain nodes**. Choose a hop under **Test as**, then use **Latency** or **Speed** in any row. You can test an entry before selecting it. Each tested entry sees your public IP. Active, original and reserve exits are protected. Choose the entry for each path first. Each exit test measures both hops through its corresponding entry. Selecting a row stages the change until you apply it.

**Test all latencies** and **Test all speeds** work on eligible nodes in parallel. The console can send four requests at a time. Each latency request covers up to 12 paths, and up to three nodes can transfer speed samples concurrently. Filter by name, source, protocol or city first to narrow the test. The confirmation shows the count and, for speed tests, the payload limit. **Cancel test** keeps completed results. You can also test a primary or a reserve beside its selector.

Chain latency measures the time to establish an HTTPS session through the chosen path and receive the first response from a managed DoH endpoint. If the primary fails, the test retries once over the same path when a second target is configured. Each target gets up to 4.5 seconds individually or 2.5 seconds in a group. The **Backup DNS target** time covers the successful attempt, with the primary failure shown alongside it.

In **B**, you can run **Web check** independently on the same path. The current managed resolver supplies the address of the configured HTTPS target, `www.gstatic.com/generate_204` on this host. The HEAD request has eight seconds to connect and receive a 2xx response without following redirects. Both results stay visible and neither can authorize traffic or trigger failover. In **C** you can still test DoH sessions and transfer rates.

Speed tests contact `speed.cloudflare.com` and transfer up to 1 MiB down and 0.5 MiB up, plus protocol overhead. Results belong to the tested path and clear when the core or subscription changes. Testing leaves the active route in place. Automatic replacement still requires fresh checks of all verified address families and DNS.

After five consecutive failures in **C**, the supervisor can restart the guests on the same route when no verified replacement is available. The current failure must indicate an unresponsive node. On a chain, a failed mixed HTTP request and a validator failure in the same round also qualify. Restarts are at least ten minutes apart and wait for manual path tests. Without a valid reference the selection stays in place. Regular health checks must pass before apps regain access.

**Find a failing hop.** The top of the panel shows the most recent checks and their time. A failed entry can make downstream checks inconclusive. When the entry responds, the panel distinguishes IPv4, IPv6 and DNS failures on each exit. After a replacement, **Last issue** identifies the affected node when the evidence points to one hop.

**Identity exit · IPv6 probe timed out** means the IPv6 check through the entry and identity exit missed its deadline while IPv4 passed. The probe never retries over a direct connection. A timeout alone cannot tell you whether your public IP was exposed. Check the Firefox Identity line for current access.

In `proxy-status --json`, look for `chain_checks` and `chain_fault`. Run `journalctl -b -u mihomo-chain-watch -g 'chain diagnosis'` for the role and check results at the time of a failure. The log uses `entry` and `exit` for the system path and `identity_entry` and `identity` for the separate identity hops. It omits node names and public addresses.

**Automatic recovery and manual reserves.** Both routing modes use the first manual choice for each role as its reference. The supervisor checks servers from that role’s accepted subscription, starting with the same city and then other cities in the same country or territory. Eligible manual reserves come last, in the order you added them. Each independently selected hop needs a distinct endpoint. The check covers original hostnames, pinned IPs and alternate addresses across subscriptions. Different ports can share an IP.

Add or remove reserves under each role in **Routes & nodes**, or repeat `--entry-backup`, `--exit-backup`, `--identity-entry-backup` or `--identity-backup` on the command line. The supplied list replaces that role’s previous list. Use `none` to clear it. Choose reserves again when you manually change the primary node. Changing routing mode or promoting a candidate automatically preserves the original reference and reserve order.

**City checks.** **Routes & nodes** and `mihomo-routing --chain list` show the server location and original IPv4 exit location. These may be far apart. Using a local copy of [DB-IP City Lite](https://db-ip.com/db/download/ip-to-city-lite), the supervisor compares the candidate server with the original server and the observed exit with the original exit. Each pair must share a country or territory. Hong Kong counts as one city. Node names cannot fill in missing location data.

In healthy **B**, each hop reaches Cloudflare’s HTTPS trace service through its own path. Two fresh connections per family must agree on a stable address and the country or territory must match the local lookup. Different cities within one country or territory appear as `family-mismatch` and still qualify. The IPv4-only conditions are the same as for a single hop. A dual-stack reference always requires both families. Evidence normally refreshes every five minutes and expires after 15 minutes. Addresses stay in memory. Turning the chain off clears the saved locations from the runtime directory.

For the current system and identity exits, the background trace and managed DoH session start together and share four seconds. A successful primary skips the backup. A failed trace cancels any pending session. Both checks must pass to renew the reference. The journal field `dns_reason` describes the failed session probe. Run `proxy-application-check` to test desktop DNS separately. Candidate trials and rechecks in **C** still verify exit addresses before contacting a DoH upstream.

**Failure checks.** Automatic candidates and manual reserves must support all verified families. Entry candidates see the host’s public IP. System entry tests run in **C**. If only the separate identity entry fails, the identity inlet stays blocked while a short probe window allows a candidate test under the current **B** lease. Each entry must carry all dependent exits. Each exit must work through its corresponding entry and establish a TLS session with a managed DoH upstream. After rebuilding the links in **C**, the supervisor verifies the exact trial addresses and country codes again. Normal health checks must pass before **B** resumes.

In `proxy-status --json`, `chain_recovery` reports the time (`at`), role and result of the last comparison. An incomplete observation shows `unavailable`, while an unverified location shows `unknown-city`. When a reference is missing or all candidates have failed, the retry interval increases from 30 seconds to five minutes. Check `next_retry` for the next attempt. Entering **C** or losing the identity path triggers an earlier check.

Run `journalctl -b -u mihomo-chain-watch -g 'chain probe'` for address family, DNS session and comparison results. Automatic candidates use `phase=candidate` and manual reserves use `phase=reserve`. The log omits addresses, cities, country codes and credentials and suppresses repeated results for five minutes.

If the desktop rejects a change before the chain starts, check `journalctl -b -g 'mihomo chain preflight'`. The error `ambiguous-chain-rules` points to a rule group whose action cannot be determined. For `overlapping-chain-endpoints`, choose nodes with distinct server addresses or ports.

Turn the chain off before importing or refreshing subscriptions, switching the rule source or running a batch of single-hop tests. Revoking a source used by a running chain blocks traffic and stops both services. You cannot combine this path with the WireGuard exit.

**Turning the proxy off.** Run `mihomo-off` in **B** or **C** and complete system authorization. The coordinator blocks traffic while it stops both services, revokes old permissions and removes temporary credentials, private links and TUN routes. It then restores **A** for direct access, including captive portals. Turning the proxy off or rebooting clears the chain selection and resets routing to `rules`. To keep the proxy running, use `mihomo-routing --chain off`.

### WireGuard exit with real ping

Setting `my.proxy.ipTunnel` switches runtime `proxy-only` to a controlled WireGuard exit: system DNS returns locally validated real addresses so both `ping hostname` and `ping IP` send native ICMP echo requests, while the core and strict Firefox use a fixed SOCKS5 relay on the same WireGuard peer (which forwards ICMP at the IP layer and originates proxied TCP/UDP). Configure both ends before switching:

1. On the peer, route the client's IPv4 and IPv6 tunnel addresses as host routes, enable dual-stack forwarding, allow related ICMP errors (IPv4 fragmentation-needed and IPv6 Packet Too Big), and use the same public source address per family for forwarded echo and the SOCKS5 relay.
2. Bind the peer's SOCKS5 listener to a public literal address reachable inside the tunnel (which can match the WireGuard endpoint), restrict inbound access to the WireGuard interface and client addresses, advertise the configured relay address and fixed port in SOCKS5 UDP associations, and register the node in the source's remote catch-all with `udp: true` (keeping another reachable node in the catch-all for initial source acceptance and `rules` mode).
3. On the client, declare the endpoint, peer key, client addresses, relay, and two controlled public echo targets beyond the peer, with the client private key in a root-only runtime file (e.g. a sops secret):

```nix
my.proxy.ipTunnel = {
  endpointAddress = "<peer public address>";
  endpointPort = 51820;
  listenPort = 51821;
  publicKey = "<peer WireGuard public key>";
  privateKeyFile = config.sops.secrets."wireguard-exit-key".path;
  clientIpv4 = "172.31.77.2";
  clientIpv6 = "fd42:77::2";
  relayAddress = "<relay public address>";
  relayPort = 1080;
  probeIpv4 = "<controlled IPv4 echo target>";
  probeIpv6 = "<controlled IPv6 echo target>";
  mtu = 1380;
};
```

After applying, run `mihomo-routing proxy-only APPROVED_NODE_ID` (`mihomo-node list --fixed` lists compatible leaves on that relay). Once kernel routes, both echo probes, and the normal app/DNS checks pass, `proxy-status --json` reports `capabilities.icmp="verified-dual-stack"` (tunnel failure holds **C**; `mihomo-routing rules` and `mihomo-off` tear down the WireGuard interface and its routes). Status shows the WireGuard health stage by family (and whether a recent peer handshake was seen if both probes fail); each family gets one retry within the health budget, and both must pass to grant or renew the lease. To pick up a changed peer or relay while an older policy is selected, run `mihomo-routing rules` first before selecting the new exit.

## Domain targets

Managed sniffing stays off in both modes, including for cached desktop profiles. The core uses explicit targets and fake-IP mappings for domain routing, so an ECH cover SNI cannot replace the dial target. Literal IPs use IP rules unless `rules` recovers a name from a [real DNS answer](dns.md#mode-b-managed-mihomo-dns). See [browser ECH discovery](browser.md#ech-discovery-and-proxy-compatibility).

[target_guard.go](../system/programs/mihomo/mihomo/guard/target_guard.go) validates application targets before TCP/UDP egress. Public names must resolve locally to non-empty, all-public answers (one retry on resolver error). TCP interleaves validated IPv4/IPv6 candidates and tries up to eight addresses at the selected leaf (2-second per-attempt cap, 6-second total deadline), with each candidate checked against that leaf's egress policy—the node receives a pinned IP and never resolves the target name itself, while UDP pins one target per association. `privateTargetDomains` and the authenticated MagicDNS suffix allow private answers, but still require local resolution, pinning, and egress authorization (they don't create a resolver route or bypass the shared domain filter). The core tries the next candidate on dial errors and hands off the connection on the first success (for optimistic or one-way proxy protocols, tunnel establishment counts as dial success and ends fallback).

### Local and remote authorization

Authorization runs at the actual selected leaf (including nested, fallback, and load-balancing groups). Naming a remote adapter `DIRECT` confers no direct authority, the managed parser pins `rule` mode (so the WebUI can't enable Global or Direct), and `proxyOnly` independently blocks application `DIRECT`.

| Target reaching the core | Local DIRECT | Remote proxy |
|---|---|---|
| Public literal or checked public name | Allowed unless `proxyOnly` refuses `DIRECT` | Allowed |
| Private/CGNAT/loopback/ULA/link-local literal, or private answer for an approved internal suffix | Must match `localTargetCidrs` and a host inlet | Requires a matching `remoteTargetGrants` entry |
| Listed metadata endpoint, unspecified, multicast, selected reserved/transition range, or raw fake-IP | Refused | Refused, even with a grant |
| Known NAT64 translation | Embedded IPv4 must pass public-address checks | Same; a private embedded address cannot be granted |

`localTargetCidrs` defaults to shared local/private ranges for host inlets (`HTTP`, `HTTPS`, `SOCKS4`, `SOCKS5`, `REDIR`, `TUN`; guest `TPROXY` has no default local grant). Setting `localTargetCidrs=[]` removes that core permission without changing native host firewall grants, guest forwarding, or **A**'s Gost passthrough.

Remote grants default to empty. To expose an internal service behind a proxy node, specify the exact leaf name, canonical CIDR, core inlet, transport, and ports:

```nix
my.proxy.remoteTargetGrants = [{
  proxy = "Office node";
  cidr = "10.20.30.40/32";
  inlets = [ "SOCKS5" ];
  network = "tcp";
  ports = [ 443 ];
}];
```

The grant covers that IP as interpreted by the selected node. For a hostname, declare its internal suffix and provide an answer through authorized `hosts` or the core resolver. Choose the inlet the core receives. A `CONNECT` forwarded by Gost arrives as `HTTPS`, including connections from Gost's transparent inlet.

For grants from a registered source, set the optional `binding.source` to the source ID and `binding.peer` to the reviewed peer fingerprint. `mihomo-diff` shows the accepted and candidate peer for each grant, alongside any configured binding and mismatch. Bound grants support inline VLESS, VMess and Trojan with plain TCP Reality or a TLS leaf-certificate pin, and HTTP or SOCKS5 over TCP with a TLS leaf-certificate pin. The core checks authentication before sending private target data. An address rotation with the same authenticated peer keeps the grant eligible. A source or peer change suspends that grant, while the subscription's usual audit governs snapshot acceptance. Grants with the default `binding = null` use the leaf name.

Each new destination in a reused UDP association is validated against the association's leaf and verified identity. Cached mappings recheck the inlet, destination port and egress grants on every packet. Rebuild and restart the core to apply grant changes to new connections.

### Address classes and modes

IPv4-mapped addresses are normalized before checks, zone-scoped IPv6 literals are refused, and the non-grantable metadata list covers `169.254.169.254`, `169.254.170.2`, `100.100.100.200`, and `fd00:ec2::254`. Well-known `64:ff9b::/96` is always recognized, and `nat64Prefixes` can declare extra [RFC 6052](https://www.rfc-editor.org/rfc/rfc6052.html) translation prefixes (lengths 32, 40, 48, 56, 64, 96; most specific wins)—embedded public IPv4 is usable, while private, metadata, and synthetic embedded targets fail closed, and `64:ff9b:1::/48` stays refused unless explicitly declared. The fake-IP pool is strictly a routing identity: a live mapping must recover its domain first, then pass filtering, resolution, and authorization (missing mappings and real DNS answers with synthetic targets are refused, even for custom pools).

These rules govern application traffic reaching the core (typically in **B**). In **A**, Gost and native sockets follow **A**'s firewall policy and keep literal HTTP portal access; **C** blocks ordinary apps ahead of the core, so neither local nor remote grants can reopen access. Internal bootstrap, proxy-endpoint transport, and authenticated MagicDNS have separate infrastructure permissions that rule-routed DNS doesn't inherit, native LAN and guest forwarding stay separate, and the core only administers its private network namespace while root services run the host.

## Gost lifecycle

[relay.nix](../system/programs/gost/relay.nix) follows the mode's atomic state—reaping the previous process before binding, avoiding `SO_REUSEPORT`, requiring one unique listener per endpoint, and bounding descriptors, memory, and tasks. In **B**, it trusts the supervisor's health verdict and rechecks the mixed listener identity using passive socket checks (with a self-loop detector as backstop) rather than connecting to the transparent inlet. It also handles legacy bare numeric IPv6 `CONNECT` targets with valid ports while preserving Go's HTTP framing and buffered tunnel bytes (prefer `[IPv6]:port` where possible). Gost is invoked by store path—never placed on `PATH` or in the `initrd`—and all source/packaging tweaks are listed in [Patch maintenance](maintenance.md).
