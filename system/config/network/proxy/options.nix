{ lib, config, ... }:

let
  parts = builtins.match "([0-9]+)\\.([0-9]+)\\.([0-9]+)\\.([0-9]+)/([0-9]+)" config.my.proxy.fakeIpRange;
  nums = if parts == null then [ ] else map lib.toInt parts;

  valid = parts != null && lib.length nums == 5
    && lib.all (n: n >= 0 && n <= 255) (lib.take 4 nums)
    && builtins.elemAt nums 4 >= 8 && builtins.elemAt nums 4 <= 30;

  prefix = builtins.elemAt nums 4;
  pow2 = n: lib.foldl' (v: _: v * 2) 1 (lib.range 1 n);
  address = lib.foldl' (v: n: v * 256 + n) 0 (lib.take 4 nums);
  network = builtins.bitAnd address (4294967296 - pow2 (32 - prefix));
  octet = n: let x = builtins.div network (pow2 n); in toString (x - builtins.div x 256 * 256);

in
{
  options.my.proxy.isolationBackend = lib.mkOption {
    type = lib.types.enum [ "microvm" "netns" ];
    default = "microvm";
    description = "Isolation for managed runtime routing. Select netns at rebuild time for the compatibility deployment.";
  };

  options.my.proxy.microvmEnabled = lib.mkOption {
    type = lib.types.bool;
    internal = true;
    readOnly = true;
    default = config.my.proxy.coreNetns && config.my.proxy.runtimeRouting
      && config.my.proxy.isolationBackend == "microvm";
  };

  options.my.proxy.coreLink = lib.mkOption {
    default = { };
    description = "Internal point-to-point veth addressing, independent of DHCP, Wi-Fi and physical MAC randomisation. Override together if it overlaps a LAN or VPN; detected overlap refuses proxy readiness.";
    type = lib.types.submodule {
      options = lib.mapAttrs (_: value: lib.mkOption {
        type = lib.types.str;
        default = value;
      }) (lib.filterAttrs (name: _: builtins.elem name [
        "hostMac" "coreMac" "host4" "core4" "subnet4" "host6" "core6" "subnet6"
      ]) (import ./core-topology.nix));
    };
  };

  options.my.proxy.coreTopology = lib.mkOption {
    type = lib.types.attrsOf lib.types.str;
    internal = true;
    readOnly = true;
    default = (import ./core-topology.nix) // config.my.proxy.coreLink;
  };

  options.my.proxy.managedCoreEnabled = lib.mkOption {
    type = lib.types.bool;
    default = false;
    internal = true;
    description = "Run the project-managed Mihomo service.";
  };

  options.my.proxy.coreNetns = lib.mkOption {
    type = lib.types.bool;
    internal = true;
    readOnly = true;
    default = config.my.proxy.managedCoreEnabled;
    description = "The managed core uses a fixed network namespace. Standalone firewall fixtures retain their own topology.";
  };

  config.assertions = [{
    assertion = valid;
    message = "my.proxy.fakeIpRange must be an IPv4 CIDR with prefix length 8..30.";
  } {
    assertion = !config.my.proxy.transparentApplications || (config.my.proxy.tunMode && config.my.proxy.coreNetns);
    message = "my.proxy.transparentApplications requires the managed core namespace and TUN.";
  } {
    assertion = config.my.proxy.routeTable <= 4294967295
      && !(builtins.elem config.my.proxy.routeTable [ 52 100 253 254 255 ]);
    message = "Mihomo route table must not collide with Tailscale, TPROXY or built-in routing tables.";
  } {
    assertion = lib.all (url: builtins.match "https?://[^[:space:]]+" url != null) config.my.proxy.nodeProbeUrls;
    message = "Proxy health targets must be non-empty HTTP(S) URLs without whitespace.";
  } {
    # dnsmasq turns each entry into `address=/domain/`; a scheme, path or
    # wildcard would only produce a rule that silently matches nothing.
    assertion = lib.all (d: builtins.match "([A-Za-z0-9_-]+)(\\.[A-Za-z0-9_-]+)*" d != null) config.my.proxy.blockedDomains;
    message = "my.proxy.blockedDomains entries must be bare domain names (no scheme, path or wildcard).";
  } {
    # Same shape as blockedDomains: these become `server=/domain/#` exceptions,
    # so a scheme, path or wildcard would produce a rule that matches nothing.
    assertion = lib.all (d: builtins.match "([A-Za-z0-9_-]+)(\\.[A-Za-z0-9_-]+)*" d != null) config.my.proxy.blockedDomainExceptions;
    message = "my.proxy.blockedDomainExceptions entries must be bare domain names (no scheme, path or wildcard).";
  }];

  options.my.proxy.controlledSources = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Accept only root-registered, controlled subscription generations. Register privately using mihomo-source before enabling proxy intent.";
  };

  options.my.proxy.startupRecoveryFetch = lib.mkEnableOption ''
    one registered-source download in Mode C when an explicitly started accepted
    snapshot has repeated data-plane failures and lacks a compatible cached update
  '';

  options.my.proxy.transparentApplications = lib.mkEnableOption ''
    native application networking with direct access to local proxy inlets
    restricted to managed services and administrators
  '';

  options.my.proxy.strictBrowser = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Provide a remote-only browser inlet and a B-only Unix relay for an isolated browser network namespace.";
  };

  options.my.proxy.blockedDomains = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    example = [ "ads.example.com" "tracker.example.net" ];
    description = ''
      Domains answered NXDOMAIN by dnsmasq and the managed core DNS, and
      refused before application proxy dials. All consumers match suffixes.
      Default: empty, i.e. no filtering; the host list is in
      system/config/network/dns/blocklist.nix.
    '';
  };

  options.my.proxy.dnsBlocklistFile = lib.mkOption {
    type = lib.types.nullOr lib.types.path;
    default = null;
    internal = true;
    description = "Immutable bare-domain snapshot shared by dnsmasq and the managed core.";
  };

  options.my.proxy.dnsEncryption = lib.mkOption {
    type = lib.types.enum [ "opportunistic" "strict" ];
    default = "opportunistic";
    description = ''
      Public managed DNS transport policy. Opportunistic retains bounded
      Mode-A plaintext recovery and the root force-plaintext override. Strict
      disables both, including kernel lease grants; encrypted upstream failure
      leaves only cached/local answers. Approved private split DNS and
      Tailscale MagicDNS remain explicit exceptions. Independent application
      DoH and privileged diagnostics are outside this policy.
    '';
  };

  options.my.proxy.localDnssec = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Validate managed B DNS locally in isolated Unbound instances, including before fake-IP allocation. Requires strict encryption and the managed core namespace. Unsigned zones and explicit private DNS exceptions remain distinct.";
  };

  options.my.proxy.dnsQueryBudget = {
    application = lib.mkOption {
      type = lib.types.ints.between 32 4096;
      default = 256;
      description = "Concurrent recursive queries in B's application validator, separate from bootstrap and recovery DNS.";
    };
    infrastructure = lib.mkOption {
      type = lib.types.ints.between 8 1024;
      default = 64;
      description = "Concurrent recursive queries reserved for core endpoint and encrypted-resolver bootstrap.";
    };
  };

  options.my.proxy.residentChecks = lib.mkEnableOption "a read-only host observer for supervisor TUN and listener checks";

  options.my.proxy.authorizationLeaseSeconds = lib.mkOption {
    type = lib.types.nullOr (lib.types.ints.between 30 120);
    default = null;
    description = "Optional kernel lifetime of B application authorization after the last successful health proof. Expiry applies C's request and reply cuts while preserving its existing recovery exceptions. Sleep revokes the lease before suspend.";
  };

  options.my.proxy.blockedDomainExceptions = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    example = [ "not-ads.example.com" ];
    description = ''
      Names inside a blocked domain that must keep resolving. Each entry is a
      dnsmasq `server=/domain/#` exception and a matching core DNS/dial
      exception. The most specific suffix wins; exceptions win ties. In
      dnsmasq, `#` uses the current mode's standard upstream.
      Default: empty, i.e. nothing is excepted from the blocklist.
    '';
  };

  options.my.proxy.routeTable = lib.mkOption {
    type = lib.types.ints.positive;
    default = 2022;
    description = "Mihomo TUN iproute2-table-index, shared by the template and checks.";
  };

  options.my.proxy.privateTargetDomains = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [
      "localhost" "lan" "local" "home.arpa" "internal"
      "wlan" "intranet" "private" "domain" "home" "host" "corp"
    ];
    description = "Internal suffixes whose locally resolved, pinned answers may use localTargetCidrs via DIRECT or an explicit remoteTargetGrants entry. Does not authorize remote-side DNS.";
  };

  options.my.proxy.localTargetCidrs = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = let addresses = import ../lib/private-addresses.nix { inherit config lib; };
      in addresses.ipv4 ++ addresses.ipv6;
    description = "Internal literal-IP and approved internal-name targets allowed through core DIRECT for host HTTP/CONNECT/SOCKS/REDIR/TUN inlets. Empty disables this access inside the core. proxyOnly still refuses application DIRECT; A portal passthrough and native firewall grants are independent. Metadata and unsafe/synthetic targets remain refused.";
  };

  options.my.proxy.remoteTargetGrants = lib.mkOption {
    default = [ ];
    description = "Explicit internal targets at a remote proxy, scoped to the actual leaf name, inlet, TCP/UDP, canonical CIDR and destination ports. An optional binding requires the registered source and authenticated transport peer.";
    type = lib.types.listOf (lib.types.submodule {
      options = {
        proxy = lib.mkOption { type = lib.types.nonEmptyStr; };
        cidr = lib.mkOption { type = lib.types.str; };
        inlets = lib.mkOption { type = lib.types.nonEmptyListOf (lib.types.enum [ "HTTP" "HTTPS" "SOCKS4" "SOCKS5" "REDIR" "TUN" "TPROXY" ]); };
        network = lib.mkOption { type = lib.types.enum [ "tcp" "udp" ]; };
        ports = lib.mkOption { type = lib.types.nonEmptyListOf lib.types.port; };
        binding = lib.mkOption {
          default = null;
          type = lib.types.nullOr (lib.types.submodule {
            options = {
              source = lib.mkOption { type = lib.types.strMatching "[a-z0-9][a-z0-9-]{0,63}"; };
              peer = lib.mkOption {
                type = lib.types.strMatching "((vless|vmess|trojan):(reality|tls-leaf)|(http|socks5):tls-leaf):[a-f0-9]{64}";
              };
            };
          });
        };
      };
    });
  };

  options.my.proxy.nat64Prefixes = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ "64:ff9b::/96" ];
    description = "Known RFC 6052 translation prefixes (/32, /40, /48, /56, /64 or /96). Embedded non-public IPv4 is refused, including literal targets. Declare network-specific prefixes explicitly; arbitrary unknown translators cannot be detected.";
  };

  options.my.proxy.profileRefreshPolicy = lib.mkOption {
    type = lib.types.enum [ "strict" "auto" ];
    default = "strict";
    description = "strict: configuration changes still require a new proxy start authorization (current behavior). auto: refreshes that pass validation are imported automatically; a failed validation keeps the previous snapshot.";
  };

  options.my.proxy.remoteOnlyCatchAll = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Remove non-proxy members from the final catch-all group and its referenced groups in the controlled-source renderer. Explicit DIRECT rules remain unchanged. Empty or cyclic catch-all groups are refused; dynamic provider routing still requires the offline audit to establish its route.";
  };

  options.my.proxy.subscriptionAudit = lib.mkOption {
    type = lib.types.enum [ "off" "warn" "enforce" ];
    default = "warn";
    description = "Offline content audit for imported profiles. off disables only the additional audit: -t, the managed profile and digest checks always apply. warn records and notifies content risks; enforce additionally refuses deny verdicts and protected-route unknowns.";
  };

  options.my.proxy.profileRefreshFailureGraceSeconds = lib.mkOption {
    type = lib.types.ints.between 20 60;
    default = 20;
    description = "Minimum startup grace before repeated fresh full-health failures can roll back a candidate. Successful imports still require the full 60-second observation window. Missing or stale failure proofs retain that window.";
  };

  options.my.proxy.subscriptionAuditAutoApprove = lib.mkOption {
    type = lib.types.listOf (lib.types.enum [ "node_identity" "node_authentication" "node_transport" ]);
    default = [ ];
    description = "Automatically approve only these node changes for controlled sources under auto refresh and enforce audit. Any other deny or unknown finding blocks approval. Empty disables automatic approval. This does not verify publisher identity.";
  };

  options.my.proxy.sensitiveDomains = lib.mkOption {
    type = lib.types.listOf (lib.types.strMatching "([A-Za-z0-9_-]+\\.)*[A-Za-z0-9_-]+");
    default = [ ];
    description = "Bare domain suffixes compared with the accepted profile. Controlled sources refuse any proven route class change. For a required route on first import, use subscriptionAuditProtectedRoutes.";
  };

  options.my.proxy.subscriptionAuditAllowedHosts = lib.mkOption {
    type = lib.types.attrsOf (lib.types.oneOf [ lib.types.str (lib.types.listOf lib.types.str) ]);
    default = { };
    description = "Root-approved hosts mappings in imported subscriptions. Each supplied key and value must match this allowlist; omitted entries are allowed. An empty allowlist refuses all subscription hosts overrides under enforce, including the first import.";
  };

  options.my.proxy.subscriptionAuditServerCidrs = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = "Explicit non-public proxy-server CIDRs permitted by the offline audit. Empty by default. Multicast server addresses are always refused; this does not grant application target access.";
  };

  options.my.proxy.subscriptionAuditProtectedRoutes = lib.mkOption {
    type = lib.types.attrsOf (lib.types.enum [ "direct" "proxy" "reject" ]);
    default = let
      host = url: let found = builtins.match "https?://([^/:]+).*" url;
        in if found == null then null else lib.toLower (builtins.head found);
      names = lib.filter (value: value != null && builtins.match "[0-9.]+" value == null)
        (map host (config.my.proxy.nodeProbeUrls ++ [ config.my.proxy.delayTestUrl ]));
    in lib.genAttrs (lib.unique (names ++ config.my.proxy.tunProbeNames)) (_: "proxy");
    description = "Root-approved route classes for protected exact domains. Health and delay-test domains default to proxy; declare subscription/update hosts and any intentional alternatives here. Indeterminate routes are refused by enforce.";
  };

  options.my.proxy.subscriptionTrust = lib.mkOption {
    type = lib.types.enum [ "fixed" "source" ];
    default = "source";
    description = "Fixed refuses proxy providers so node contents belong to the authorized snapshot. Source trusts provider refreshes; certificate checks still apply to each parsed node.";
  };

  options.my.proxy.allowDynamicRemoteGrants = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Allow remoteTargetGrants with mutable proxy providers; the provider may replace a same-named leaf.";
  };

  options.my.proxy.dnsStaleWaitMilliseconds = lib.mkOption {
    type = lib.types.ints.between 0 1800;
    default = 300;
    description = "Unbound wait for fresh upstream data before serving eligible validated stale cache.";
  };

  options.my.proxy.gostPackage = lib.mkOption {
    type = lib.types.package;
    internal = true;
    readOnly = true;
  };

  options.my.proxy.tunRouting = lib.mkOption {
    type = lib.types.attrsOf lib.types.ints.positive;
    internal = true;
    readOnly = true;
    default = {
      iproute2-rule-index = 9000;
      auto-redirect-input-mark = 8227;
      auto-redirect-output-mark = 8228;
      auto-redirect-iproute2-fallback-rule-index = 32768;
    };
    description = "Managed sing-tun routing priorities and marks, shared by every configuration gate.";
  };

  options.my.proxy.tunStack = lib.mkOption {
    type = lib.types.enum [ "system" "gvisor" "mixed" "mips" ];
    default = "mixed";
    description = "Explicit TUN stack; mixed remains the measured baseline, mips is opt-in.";
  };

  options.my.proxy.tunMtu = lib.mkOption {
    type = lib.types.ints.between 1280 9000;
    default = 1500;
    description = "TUN MTU. Change only after PMTU measurements.";
  };

  options.my.proxy.tunCongestionControl = lib.mkOption {
    type = lib.types.enum [ "cubic" "reno" "bbr" "bbr3" ];
    default = "cubic";
    description = "Mihomo mips-stack TCP congestion controller; separate from host TCP.";
  };

  options.my.proxy.tunIpv6Address = lib.mkOption {
    type = lib.types.str;
    default = "fdfe:dcba:9876::1/126";
    description = "Stable IPv6 TUN address, including on IPv4-only uplinks.";
  };

  options.my.proxy.healthBudgetSeconds = lib.mkOption {
    type = lib.types.ints.between 8 30;
    default = 12;
    description = "Total deadline for a selected-node health probe, across all targets.";
  };

  options.my.proxy.healthRequestTimeoutSeconds = lib.mkOption {
    type = lib.types.ints.between 1 10;
    default = 5;
    description = "Maximum seconds for each real HTTP health request, capped by the shared probe deadline.";
  };

  options.my.proxy.healthDnsTimeoutSeconds = lib.mkOption {
    type = lib.types.ints.between 1 10;
    default = 3;
    description = "Maximum seconds per fake-IP or TUN DNS attempt. Each lookup retries once within the shared probe deadline.";
  };

  options.my.proxy.guestInterfaces = lib.mkOption {
    type = lib.types.nonEmptyListOf lib.types.str;
    default = [ config.my.machine.vmBridge config.my.machine.waydroidBridge ]
      ++ lib.optionals config.my.hardening.hotspot.enable [ config.my.machine.hotspot.interface ];
    description = "All routed guest ingress interfaces; policy applies before NAT and conntrack accepts.";
  };

  options.my.proxy.transparentGuestInterfaces = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = "Opt-in IPv4 guest TPROXY interfaces, permitted only in healthy proxy mode.";
  };

  options.my.proxy.splitDnsProfileUuids = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = "NetworkManager Wi-Fi profile UUIDs allowed explicit split DNS to private/ULA upstreams excluded by the shared direct-egress routing policy. Leases bind the active connection and interface; public DNS upstreams are unsupported.";
  };

  options.my.proxy.privateSplitDns = lib.mkOption {
    type = lib.types.attrsOf (lib.types.submodule {
      options = {
        profileUuid = lib.mkOption {
          type = lib.types.str;
          description = "Approved NetworkManager Wi-Fi profile that owns this suffix.";
        };
        resolver = lib.mkOption {
          type = lib.types.strMatching "[0-9a-fA-F:.]+";
          description = "Literal private or ULA resolver explicitly present on the approved profile.";
        };
      };
    });
    default = { };
    description = "Private DNS suffixes that remain local when their approved Wi-Fi profile or resolver lease is unavailable.";
  };

  options.my.proxy.plaintextBootBudgetSeconds = lib.mkOption {
    type = lib.types.nullOr lib.types.ints.positive;
    default = null;
    description = "Optional boot-wide plaintext deadline, independent of DHCP and reconnects; null retains per-session budgets.";
  };

  options.my.proxy.bootMode = lib.mkOption {
    type = lib.types.enum [ "direct" "proxy" ];
    default = "direct";
    description = "Optional fail-closed boot intent, installed before physical networking.";
  };

  options.my.proxy.proxyOnly = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Opt-in uniform proxy routing in B and core refusal of application DIRECT/COMPATIBLE dials. False preserves subscription Rule splitting plus the known probe-domain overrides. Does not change the default Mode-A boot or its portal access.";
  };

  options.my.proxy.stateMaxAgeSeconds = lib.mkOption {
    type = lib.types.ints.between 90 300;
    default = 120;
    description = "Maximum age of a successful supervisor/consumer observation.";
  };

  options.my.proxy.verificationMaxAgeSeconds = lib.mkOption {
    type = lib.types.ints.between 390 1800;
    default = 420;
    description = "Verifier freshness: allows the 300s timer, 30s accuracy and bounded 60s execution.";
  };

  options.my.proxy.resolvedPolicySettings = lib.mkOption {
    type = lib.types.path;
    internal = true;
  };

  options.my.proxy.nodeProbeUrls = lib.mkOption {
    type = lib.types.nonEmptyListOf lib.types.str;
    default = [ "https://www.gstatic.com/generate_204" "https://cp.cloudflare.com/generate_204" ];
    description = "HTTP targets for the effective selected route; a second target distinguishes target outages from route failure.";
  };

  options.my.proxy.delayTestUrl = lib.mkOption {
    type = lib.types.strMatching "https://[^[:space:]]+";
    default = "https://www.gstatic.com/generate_204";
    description = "Exact HTTPS endpoint for managed desktop delay tests and automatic proxy-group and provider checks.";
  };

  options.my.proxy.rulesDomesticProbeUrl = lib.mkOption {
    type = lib.types.nullOr (lib.types.strMatching "https?://([A-Za-z0-9.-]+)(:[0-9]+)?(/[^[:space:]]*)?");
    default = null;
    description = "Fixed HTTP(S) URL for an advisory system-DNS and actual DIRECT-route check during a Rules outage.";
  };

  options.my.proxy.recoverStrictExit = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Recover lf-remote after repeated blocked Rules failures only through a leaf with matching dual-stack Cloudflare exit observations.";
  };

  options.my.proxy.recoverApplicationExit = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Verify desktop HTTPS in ready Rules mode and recover a failed manual MATCH selector only through a remote leaf with matching dual-stack Cloudflare exit observations.";
  };

  options.my.proxy.delayTestFallbackUrl = lib.mkOption {
    type = lib.types.nullOr (lib.types.strMatching "https://[^[:space:]]+");
    default = null;
    description = "Optional desktop fallback when the supervisor observes the primary fail and this configured nodeProbeUrls target pass on the same route.";
  };

  # Split-routing checks embed these names, so GEOIP,CN would send them direct
  # and expose the real client address. The controlled renderer prepends them
  # with the subscription's catch-all group.
  options.my.proxy.probeDomains = lib.mkOption {
    type = lib.types.listOf (lib.types.strMatching "[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]");
    default = import ./probe-domains.nix;
    description = "Domain suffixes forced through the catch-all proxy group before subscription rules.";
  };

  options.my.proxy.tunMode = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Enable transparent proxying in the managed TUN profile and firewall.";
  };

  # Single source of truth for the TUN interface name; the firewall rules and
  # the managed profile renderer both read it, so an unmanaged rename cannot
  # silently break the input-chain accept or the reverse-default-deny exception.
  options.my.proxy.tunDev = lib.mkOption {
    type = lib.types.str;
    default = config.my.machine.tunDevice;
    description = "Mihomo TUN interface name; firewall rules and the managed profile read this via osConfig.";
  };

  # Single source of truth for the fake-ip pool. The managed profile writes it
  # into `dns.fake-ip-range` while TUN mode is on, and nftables-verify checks
  # that the client resolver answers inside it. Only meaningful with tunMode:
  # outside a TUN nothing maps a fake address back to its domain, so the profile
  # stays redir-host when tunMode is false.
  options.my.proxy.fakeIpRange = lib.mkOption {
    type = lib.types.str;
    default = "198.18.0.1/16";
    description = "Mihomo fake-ip pool (RFC 2544 benchmarking range); used with tunMode and asserted by nftables-verify.";
  };

  # Network form of the same pool. The Mode-C guard lets root reach it (the TUN
  # is the only route there) so proxy-mode's own TUN self-test can run while
  # blocked; root can already use the mixed port, so this adds no capability.
  options.my.proxy.fakeIpNet = lib.mkOption {
    type = lib.types.str;
    readOnly = true;
    default = if valid then "${octet 24}.${octet 16}.${octet 8}.${octet 0}/${toString prefix}" else "invalid";
    description = "Network form of the fake-ip pool; the Mode-C guard exempts root to it for the TUN self-test.";
  };

  # The name proxy-mode's TUN self-test resolves. It must receive a fake-ip
  # answer, so it must not be caught by the managed profile's fake-ip-filter; the
  # home side asserts that at build time (a filtered name would break the TUN
  # layer of the health gate and lock the host in Mode C).
  options.my.proxy.tunProbeNames = lib.mkOption {
    type = lib.types.nonEmptyListOf (lib.types.strMatching "[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]");
    default = lib.unique [ config.my.proxy.tunProbeName "cp.cloudflare.com" ];
    description = "TUN DNS/HTTP candidates under the shared health deadline. All names are warmed; TCP tries candidates in this order.";
  };

  options.my.proxy.tunProbeName = lib.mkOption {
    type = lib.types.str;
    default = "www.baidu.com";
    description = "Name used for proxy-mode's TUN self-test; must not match a fake-ip-filter entry.";
  };
}
