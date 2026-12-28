{ pkgs, config, lib, ... }:

let
  m = config.my.machine;
  port = m.ports;

  dhcpIfaces = lib.attrNames (lib.filterAttrs (_: v: v.useDHCP == true) config.networking.interfaces);
  dhcpcdExec = config.systemd.services.dhcpcd.serviceConfig.ExecStart or "";
  dhcpcdMatch = builtins.match ".* --config ([^ ]+).*" dhcpcdExec;
  # Disabled wired DHCP has no unit ExecStart (e.g. a static-address host).
  dhcpcdConfig = if dhcpcdMatch == null then "/dev/null" else builtins.head dhcpcdMatch;

  linkSettings = pkgs.writeText "dns-uplink.json" (builtins.toJSON {
    ip = "${pkgs.iproute2}/bin/ip";
    nmcli = "${pkgs.networkmanager}/bin/nmcli";
    dhcpcd = "${pkgs.dhcpcd}/sbin/dhcpcd";
    dhcpcd_config = dhcpcdConfig;

    # dhcpcd's 0600 control socket needs CAP_DAC_OVERRIDE, so its exit hook
    # mirrors the current DHCPv4 DNS servers into this runtime file instead.
    lease_directory = if config.networking.dhcpcd.enable then "/run/dhcpcd" else null;
    dhcp_interfaces = dhcpIfaces;
    interfaces = [ m.wired.name m.wireless.name ];
  });

  policySettings = pkgs.writeText "dns-policy.json" (builtins.toJSON {
    nft = "${pkgs.nftables}/bin/nft";
    systemctl = "${pkgs.systemd}/bin/systemctl";
    nmcli = "${pkgs.networkmanager}/bin/nmcli";
    wireless = m.wireless.name;
    split_profiles = config.my.proxy.splitDnsProfileUuids;
    private_split = config.my.proxy.privateSplitDns;
    proxy_only = config.my.proxy.proxyOnly;

    # Private exclusions are also what keep conditional upstreams outside
    # Mihomo's DNS hijack. Public split upstreams are deliberately unsupported.
    split_cidrs = lib.optionals config.my.hardening.directEgress.privateRoutes (m.privateV4 ++ m.ulaV6);
    runtime = "/run/dns-upstream";
    allow_plaintext = config.my.proxy.dnsEncryption != "strict";
    source_recovery = config.my.proxy.runtimeRouting;
    magic_dns_lease = true;
  });

  # Plaintext resolvers used only inside the bounded Mode-A window, and only
  # when the link supplies none. Never Unbound upstreams, and a different
  # operator from the validated endpoints (asserted in network.nix).
  transportFallback = lib.concatStringsSep " " m.dotTransportFallback;

  # Every health round independently contacts these TLS upstreams. Cached
  # authenticated answers prove validation, never current reachability.
  dotProbeUpstreams = lib.concatMapStringsSep " "
    (endpoint: "${endpoint.address}@${toString port.dot}#${endpoint.authName}") m.dotEndpoints;

  resolvedSettings = pkgs.writeText "resolved-policy.json" (builtins.toJSON {
    ip = "${pkgs.iproute2}/bin/ip";
    resolvectl = "${pkgs.systemd}/bin/resolvectl";
    systemctl = "${pkgs.systemd}/bin/systemctl";
    nft = "${pkgs.nftables}/bin/nft";
    policy_lock = "/run/proxy-mode/lock";
    sleeping = "/run/dns-policy/sleeping";
    server_file = "/run/dns-upstream/servers.conf";
    tun = config.my.proxy.tunDev;
    tailnet = {
      enabled = config.services.tailscale.enable && config.my.hardening.tailscale.magicDns;
      cli = "${config.services.tailscale.package}/bin/tailscale";
      interface = config.services.tailscale.interfaceName;
      resolver = m.magicDns;
      domain_file = "/run/netsec-tailnet/domain";
      history_file = "/run/netsec-tailnet/private-suffixes";
    };
  });

in
{
  my.proxy.resolvedPolicySettings = resolvedSettings;
  systemd.services.dns-split-revoke = {
    description = "Revoke split DNS before a managed connection changes";
    unitConfig.StartLimitIntervalSec = 0;
    unitConfig.OnFailure = [ "netsec-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 ${./dns_policy.py} ${policySettings} --revoke-split";
      ExecStartPost = [
        "${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-split-revoke.service"
        "${pkgs.systemd}/bin/systemctl start --no-block proxy-net-wake.service"
      ];
      TimeoutStartSec = 10;
      RuntimeDirectory = "dns-policy";
      RuntimeDirectoryPreserve = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ProtectHome = true;
      ReadWritePaths = [ "/run/proxy-mode" "/run/netsec" ];
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
    };
  };

  # Kernel timeout accounting can pause across suspend. Revoke before sleep,
  # prevent the broker regranting, then reconcile using CLOCK_BOOTTIME on wake.
  systemd.services.dns-policy-sleep = {
    description = "Revoke temporary DNS permissions across suspend";
    requiredBy = [ "sleep.target" ];
    before = [ "sleep.target" ];
    unitConfig.StopWhenUnneeded = true;
    unitConfig.OnFailure = [ "netsec-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      TimeoutStartSec = 15;
      TimeoutStopSec = 10;
      RuntimeDirectory = "dns-policy";
      RuntimeDirectoryPreserve = true;
      ExecStart = "${pkgs.python3}/bin/python3 ${./dns_sleep.py} ${policySettings} before";

      # Runs even after a failed start. Do not wait here: resume is ordered after
      # sleep.target and must also handle a canceled sleep transaction.
      ExecStopPost = "${pkgs.systemd}/bin/systemctl start --no-block dns-policy-resume.service";
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
    };
  };

  systemd.services.dns-policy-resume = {
    description = "Recover DNS leases after resume or a failed sleep hook";
    after = [ "sleep.target" "dns-policy-sleep.service" "netsec-alert@dns-policy-sleep.service.service" ];
    unitConfig.StartLimitIntervalSec = 0;
    unitConfig.OnFailure = [ "netsec-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 ${./dns_sleep.py} ${policySettings} resume";
      ExecStartPost = [
        "${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-policy-sleep.service"
        "${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-policy-resume.service"
        "${pkgs.systemd}/bin/systemctl start --no-block proxy-net-wake.service"
      ] ++ lib.optional config.my.proxy.coreNetns "${config.my.proxy.coreNetworkCommand} resume";
      Restart = "on-failure";
      RestartSec = "2s";
      TimeoutStartSec = 20;
      RuntimeDirectory = "dns-policy";
      RuntimeDirectoryPreserve = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ProtectHome = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      ReadWritePaths = [ "/run/proxy-mode" "/run/netsec" ];
    };
  };

  systemd.services.dns-policy = {
    description = "Apply bounded DNS address leases under the policy lock";
    after = [ "nftables.service" ];
    unitConfig.StartLimitIntervalSec = 0;
    unitConfig.OnFailure = [ "netsec-alert@%n.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 ${./dns_policy.py} ${policySettings}";
      ExecStartPost = "${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-policy.service";
      TimeoutStartSec = 10;
      RuntimeDirectory = "dns-policy";
      RuntimeDirectoryPreserve = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      ReadWritePaths = [ "/run/proxy-mode" "/run/netsec" ];
    };
  };

  systemd.services.dns-resolved-policy = {
    description = "Keep resolved on the managed DNS gateway";
    after = [ "systemd-resolved.service" "nftables.service" ] ++ lib.optional config.services.tailscale.enable "tailscaled-set.service";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 ${./resolved_policy.py} ${config.my.proxy.resolvedPolicySettings}";
      TimeoutStartSec = 20;
      RuntimeDirectory = "netsec-tailnet";
      RuntimeDirectoryPreserve = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ProtectHome = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
      ReadWritePaths = [ "/run/dns-upstream" "/run/proxy-mode" ];
    };
  };

  # Publish the managed DNS route in B, and the direct validator and bounded
  # recovery routes in A.
  systemd.services.dns-upstream = {
    description = "Select the DNS route for the enforced network policy";
    # Reload the same core identity check as proxy-mode after activation.
    stopIfChanged = false;
    wants = [ "dnsmasq.service" ];
    after = [ "network.target" "nftables.service" "dnsmasq.service" "unbound.service" ];
    wantedBy = [ "multi-user.target" ];
    unitConfig.StartLimitIntervalSec = 0;
    unitConfig.OnFailure = [ "netsec-alert@%n.service" ];
    serviceConfig = {
      RuntimeDirectory = "dns-upstream";

      # Keep /run/dns-upstream/servers.conf across a restart: dnsmasq reads it at start
      # and the tmpfiles seed/budgets live here; keep them across service restarts.
      RuntimeDirectoryPreserve = true;

      # Root only for D-Bus (dnsmasq reload/start + resolvectl flush-caches):
      # no caps and no writes outside /run/dns-upstream. AF_NETLINK is for ss(8).
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      ProtectClock = true;
      ProtectHostname = true;
      RestrictNamespaces = true;
      RestrictSUIDSGID = true;
      RestrictRealtime = true;
      RemoveIPC = true;
      CapabilityBoundingSet = "";
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];

      # The verdict history outlives the boot on purpose: a failed generation is
      # rolled back from the boot menu, so the evidence must not be tmpfs-only.
      StateDirectory = "dns-upstream";
      ReadWritePaths = [ "/run/dns-upstream" "/run/netsec" "/var/lib/dns-upstream" ];
      ExecStartPost = "${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-upstream.service";
      Type = "notify";
      NotifyAccess = "all";
      WatchdogSec = "90s";
      TimeoutStartSec = "90s";

      ExecStart = "${pkgs.writeShellScript "dns-upstream-loop" ''
        PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.systemd pkgs.jq pkgs.dnsutils pkgs.iproute2 pkgs.gnugrep pkgs.networkmanager ]}
        MIHOMO_ON=${config.my.proxy.isMihomoOn}
        runtime=/run/dns-upstream
        allow_plaintext=${if config.my.proxy.dnsEncryption == "strict" then "0" else "1"}
        current=pending
        interval=2
        degraded_rounds=0
        woken=0
        last_ident=""
        hits=0; misses=0; dot_fails=0; dot_grace_rounds=0; ever_secure=0
        dot_stalls=0; dot_recovery_attempted=0; last_dot_recovery=-60
        prime_rounds=''${NETSEC_DOT_PRIME_ROUNDS:-1}
        history=/var/lib/dns-upstream/history.log
        history_lines=400
        dot_state=not-probed
        dot_result='{"status":"not-probed","rcode":null,"ede":[],"detail":"not-probed"}'
        window_until=0; boot_until=0
        budget_epoch=$(cat /proc/sys/kernel/random/uuid)
        no_resolver_logged=0
        PL_TOTAL=1800; budget_left=1800
        policy_version=-1
        split='{"entries":[],"context":null}'
        client_probe_retry=""
        last_success=0
        mkdir -p "$runtime/budgets"
        atomic_write() { printf '%s\n' "$2" > "$1.$$" && mv -f "$1.$$" "$1"; }
        trap 'woken=1' WINCH
        nap() {
          [ "$woken" = 0 ] || return 0
          sleep "$1" &
          nap_pid=$!
          # Close the signal-before-wait race as well as wakes during probes.
          if [ "$woken" = 0 ]; then wait "$nap_pid" 2>/dev/null || true; fi
          kill "$nap_pid" 2>/dev/null || true
          wait "$nap_pid" 2>/dev/null || true
        }
        now_mono() {
          read -r uptime _ < /proc/uptime
          printf '%s\n' "''${uptime%%.*}"
        }
        budget() {
          [ -n "$last_ident" ] || return 0
          local result
          local -a args=()
          [ "$boot_until" = 0 ] || args+=(--boot-until "$boot_until")
          result=$(${pkgs.python3}/bin/python3 ${./dns_budget.py} "$runtime" "$last_ident" "$@" "''${args[@]}") || return 1
          read -r budget_left window_until <<< "$result"
        }
        load_budget() {
          ${lib.optionalString (config.my.proxy.plaintextBootBudgetSeconds != null) ''
          if [ -r "$runtime/boot-budget" ]; then
            read -r boot_until < "$runtime/boot-budget"
            [[ "$boot_until" =~ ^[0-9]+$ ]] || return 1
          fi
          ''}
          budget view
        }
        open_window() {
          [ "$allow_plaintext" = 1 ] || { window_until=0; return 1; }
          ${lib.optionalString (config.my.proxy.plaintextBootBudgetSeconds != null) ''
          if [ -r "$runtime/boot-budget" ]; then
            read -r boot_until < "$runtime/boot-budget"
          else
            boot_until=$(($(now_mono) + ${toString config.my.proxy.plaintextBootBudgetSeconds}))
            atomic_write "$runtime/boot-budget" "$boot_until"
          fi
          [[ "$boot_until" =~ ^[0-9]+$ ]] || return 1
          ''}
        }
        dot_routes_unreachable() {
          local address result
          for address in ${lib.escapeShellArgs (map (endpoint: endpoint.address) m.dotEndpoints)}; do
            if result=$(LC_ALL=C timeout 1 ip route get "$address" ipproto tcp dport ${toString port.dot} 2>&1); then
              return 1
            fi
            case "$result" in
              'RTNETLINK answers: Network is unreachable'|'RTNETLINK answers: No route to host') ;;
              *) return 1 ;;
            esac
          done
          return 0
        }
        dot_ok() {
          local probe_exit=0
          # The probe separates the local validator verdict from the encrypted
          # transport, so a slow or unreachable DoT upstream can never masquerade
          # as a signature error. The 8s local query runs alongside the TLS
          # checks, which try configured upstreams with a 5s deadline each.
          dot_result=$(NETSEC_DOT_PROBE_UPSTREAMS=${lib.escapeShellArg dotProbeUpstreams} \
            ${pkgs.python3}/bin/python3 ${./dnssec_probe.py} ${toString port.unbound}) || probe_exit=$?
          # A failed helper must not break state publication or look secure.
          if ! printf '%s' "$dot_result" | jq -e 'type == "object" and (.status | type == "string")' >/dev/null 2>&1; then
            dot_result='{"status":"indeterminate","rcode":null,"ede":[],"detail":"probe-failed"}'
            probe_exit=4
          fi
          case "$probe_exit" in
            0) dot_state=secure; dot_stalls=0; dot_recovery_attempted=0; return 0 ;;
            2) dot_state=unavailable ;;
            3) dot_state=validation-error ;;
            *) dot_state=indeterminate ;;
          esac
          recover_direct_validator
          return 1
        }
        recover_direct_validator() {
          if ! jq -e '.status == "indeterminate" and .transport.status == "reachable"
              and (.local.detail == "servfail-no-ede" or .local.detail == "local-timeout")' \
              <<< "$dot_result" >/dev/null; then
            dot_stalls=0
            return 0
          fi
          dot_stalls=$((dot_stalls + 1))
          [ "$dot_stalls" -ge 2 ] && [ "$dot_recovery_attempted" = 0 ] || return 0
          local now
          now=$(now_mono)
          [ "$((now - last_dot_recovery))" -ge 60 ] || return 0
          jq -e --argjson version "$policy_version" '.mode == "direct" and (.policy_version // .version) == $version' \
            /run/proxy-mode/state.json >/dev/null || return 0
          if $MIHOMO_ON; then return 0; fi
          # Authenticated transport works independently of this validator.
          # Restart once per outage to discard stale connections and backoff.
          dot_recovery_attempted=1
          last_dot_recovery=$now
          if timeout 3 systemctl restart --no-block unbound.service; then
            echo 'dns-upstream: restarting the stalled direct validator after reachable DoT probes'
          else
            echo 'dns-upstream: could not restart the direct validator' >&2
          fi
        }
        dns_listener_up() {
          local rc=0
          ${config.my.proxy.listenerCheck} "$proxy_dns_listener" >/dev/null 2>&1 || rc=$?
          [ "$rc" = 0 ] || {
            [ "$rc" = 2 ] && [ "$current" = proxy ] && [ "$policy_version" = "$previous_version" ] &&
              ${config.my.proxy.authorizationCommand} --existing-observer-lease "$policy_version"
          }
        }
        dns_ok() {
          for name in ${lib.concatStringsSep " " config.my.proxy.tunProbeNames}; do
            answer=$(dig +time=2 +tries=1 +short @127.0.0.1 -p "$proxy_dns_port" "$name" A 2>/dev/null) || continue
            if grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' <<< "$answer"; then return 0; fi
          done
          return 1
        }
        publish_dns() {
          now=$(now_mono)
          override=false
          [ "$allow_plaintext" = 0 ] || [ ! -e "$runtime/force-plaintext" ] || override=true
          jq -n --arg mode "$current" --arg reason "$state_reason" --arg session "$last_ident" \
            --argjson budget "$budget_left" --argjson total "$PL_TOTAL" --argjson window "$window_until" \
            --argjson now "$now" --argjson override "$override" --argjson version "$policy_version" \
            --argjson success "$last_success" --arg dnssec "$dot_state" --argjson probe "$dot_result" \
            --arg encryption ${lib.escapeShellArg config.my.proxy.dnsEncryption} \
            --argjson local_dnssec ${lib.boolToString config.my.proxy.localDnssec} \
            '{mode:$mode,reason:$reason,session:$session,budget_remaining:$budget,budget_total:$total,
              window_until:$window,plaintext_override:$override,encryption_policy:$encryption,
              monotonic_seconds:$now,policy_version:$version,last_success_monotonic:$success,dnssec_status:$dnssec,dnssec_probe:$probe,local_dnssec:$local_dnssec}' \
              > "$runtime/state.json.$$" && mv -f "$runtime/state.json.$$" "$runtime/state.json"
          atomic_write "$runtime/reason" "$state_reason"
          atomic_write "$runtime/status" "$current"
          record_history
        }
        record_history() {
          # Persist the verdict so a rolled-back boot still has the evidence.
          # Only when it changes: a stuck state re-publishes every two seconds
          # and would otherwise rewrite the journal thirty times a minute.
          local last
          last=$(tail -n 1 "$history" 2>/dev/null | jq -r '[.mode,.reason,.verdict]|@tsv' 2>/dev/null || true)
          if [ "$last" = "$(printf '%s\t%s\t%s' "$current" "$state_reason" "$dot_state")" ]; then
            return 0
          fi
          jq -nc --arg t "$(date -u +%FT%TZ)" --arg mode "$current" \
            --arg reason "$state_reason" --arg verdict "$dot_state" \
            --arg ident "$last_ident" --argjson probe "$dot_result" \
            --argjson budget "$budget_left" --argjson window "$window_until" \
            '{time:$t,mode:$mode,reason:$reason,verdict:$verdict,identity:$ident,probe:$probe,budget_remaining:$budget,window_until:$window}' \
            >> "$history" 2>/dev/null || return 0
          if [ "$(wc -l < "$history" 2>/dev/null || echo 0)" -gt "$history_lines" ]; then
            tail -n "$history_lines" "$history" > "$history.$$" && mv -f "$history.$$" "$history"
          fi
        }
        publish_servers() {
          local target="$1" new_conf server split_conf
          new_conf='server=127.0.0.1#${toString port.unbound}'
          if [[ "$target" = proxy || "$target" = proxy-priming || "$target" = degraded-proxy ]]; then
            new_conf="server=127.0.0.1#$proxy_dns_port"
          elif [ "$target" = split-error ] || [ "$target" = resolver-error ]; then
            # no-resolv + an empty servers-file disables forwarding. Do not
            # send unknown enterprise suffixes to a default public resolver.
            new_conf=""
          elif [[ "$target" == *plaintext ]]; then
            new_conf=""
            for server in $servers; do new_conf="$new_conf"$'\n'"server=$server"; done
          fi
          split_conf=$(printf '%s' "$split" | jq -r '.context.interface as $iface | .entries[] | "server=/" + .domain + "/" + .server + "@" + $iface')
          [ -z "$split_conf" ] || new_conf="$new_conf"$'\n'"$split_conf"
          if [ "$(jq -r '.policy_version // .version' /run/proxy-mode/state.json)" != "$policy_version" ]; then
            apply_reason='network policy changed before DNS reload'
            return 1
          fi
          if ! printf '%s\n' "$new_conf" | ${pkgs.python3}/bin/python3 ${./resolved_policy.py} ${resolvedSettings} --publish-servers; then
            apply_reason='dnsmasq publication failed'
            return 1
          fi
        }
        apply_state() {
          local target="$1" notify=0 client_probe_sample
          # A stale budget file or override cannot reopen strict transport.
          if [ "$allow_plaintext" = 0 ]; then
            window_until=0
            if [[ "$target" == *plaintext ]]; then target=degraded-dot-only; fi
          fi
          apply_reason=""
          until=0
          if [[ "$target" == *plaintext ]]; then
            # Journal before publishing a request or reloading the forwarder.
            # Failed/ambiguous applies retain the entire possible lease.
            if [ -e "$runtime/force-plaintext" ]; then
              budget grant --override || return 1
            else
              budget grant || return 1
            fi
            until=$window_until
            if [ "$until" -le "$(now_mono)" ]; then
              target=degraded-dot-only; until=0; window_until=0
              state_reason='mode-a: plaintext allowance exhausted; encrypted resolver only'
            fi
          fi
          # Re-check after slow probes: a concurrent on request must never
          # publish a plaintext resolver list after A has ended.
          if [[ "$target" == *plaintext ]] \
             && { [ "$(jq -r '.mode // "unknown"' /run/proxy-mode/state.json 2>/dev/null)" != direct ] || $MIHOMO_ON; }; then
            target=blocked; until=0
            state_reason='proxy transition: encrypted resolver only'
            split='{"entries":[],"context":null}'
          fi
          publish_servers "$target" || return 1
          now=$(now_mono)
          if [ "$until" != 0 ] && [ "$until" -le "$now" ]; then
            state_reason='mode-a: plaintext allowance expired during apply'
            apply_state degraded-dot-only
            return $?
          fi
          jq -n --argjson version "$policy_version" --argjson now "$now" --argjson until "$until" \
            --arg servers "$servers" --argjson split "$split" \
            '{policy_version:$version,monotonic_seconds:$now,plaintext_until:$until,
              plaintext:[$servers|splits("[[:space:]]+")|select(length>0)],split:$split}' > "$runtime/policy.json.$$"
          mv -f "$runtime/policy.json.$$" "$runtime/policy.json"
          timeout 10 systemctl start dns-policy.service || { apply_reason='DNS lease broker failed'; return 1; }
          [ "$(jq -r '.status' /run/dns-policy/state.json)" = applied ] || { apply_reason='DNS leases not applied'; return 1; }
          # A mode flip changes the version under a running pass; that is not a
          # resolver failure, so say which check gave up.
          [ "$(jq -r '.policy_version // .version' /run/proxy-mode/state.json)" = "$policy_version" ] \
            || { apply_reason="policy generation moved to $(jq -r '.policy_version // .version' /run/proxy-mode/state.json)"; return 1; }
          if [ "$current" != "$target" ]; then
            echo "dns-upstream: $current -> $target ($state_reason)"
            case "$target" in
              *plaintext|dot-priming) echo "dns-upstream: verdict=$dot_state probe=$dot_result" ;;
            esac
            [ "$target" != proxy ] || notify=1
          fi
          if [ "$target" = proxy ] && [ "$notify" = 0 ]; then
            # Publishing healthy upstreams cannot clear a failed client probe.
            # Recheck a pending or failed observation after the route applies.
            client_probe_sample=$(jq -er --argjson version "$policy_version" \
              'select(.version == $version and (.paths.dns_client == "pending" or .paths.dns_client == "unavailable")) | .monotonic_seconds' \
              /run/netsec/state.json 2>/dev/null || true)
            if [ -n "$client_probe_sample" ] && [ "$client_probe_sample" != "$client_probe_retry" ]; then
              client_probe_retry="$client_probe_sample"
              notify=1
            fi
          fi
          if [ "$until" = 0 ] && [ -n "$last_ident" ]; then
            local -a observation=()
            if [ "$target" = dot ] && [ "$dot_state" = secure ]; then observation+=(--secure); fi
            budget observe --epoch "$budget_epoch:$policy_version" "''${observation[@]}" || return 1
          fi
          current="$target"
          last_success=$(now_mono)
          publish_dns
          if [ "$notify" = 1 ]; then ${config.my.proxy.requestVerify}; fi
        }

        # The DNS daemons have completed their startup jobs. Process readiness
        # is separate from forwarding, which is reconciled on every pass.
        systemd-notify --ready
        while true; do
          # Settle journaled leases even after expiry or coordinator restart.
          if ! budget view; then
            echo "dns-upstream: invalid budget journal; refusing renewal" >&2
            exit 1
          fi
          woken=0
          # Conditional resolvers can wait for their own daemon. Keep their
          # retries independent of the public forwarder's mode switch.
          timeout 3 systemctl start --no-block dns-resolved-policy.service || true
          split_ok=1
          if split=$(${pkgs.python3}/bin/python3 ${./dns_policy.py} ${policySettings} --split); then
            if [ -e /run/netsec/alerts/dns-split-policy.json ]; then
              ${pkgs.python3}/bin/python3 ${../firewall/alerts.py} clear dns-split-policy
            fi
          else
            split='{"entries":[],"context":null}'; split_ok=0
            if [ ! -e /run/netsec/alerts/dns-split-policy.json ]; then
              ${pkgs.python3}/bin/python3 ${../firewall/alerts.py} set dns-split-policy 'cannot read approved split DNS; forwarding disabled'
            fi
          fi
          policy=$(cat /run/proxy-mode/state.json 2>/dev/null || echo '{}')
          previous_version=$policy_version
          policy_version=$(jq -r '.policy_version // .version // -1' <<< "$policy")
          mode=$(jq -r '.mode // "unknown"' <<< "$policy")
          if [ "$policy_version" != "$previous_version" ]; then hits=0; misses=0; fi
          if [ "$mode" != direct ]; then dot_stalls=0; dot_recovery_attempted=0; fi
          proxy_dns_port=${toString port.mihomoDns}
          proxy_dns_listener=core-dns
          ${lib.optionalString (config.my.proxy.ipTunnel != null) ''
          if [ "$(jq -r '.routing_requested' <<< "$policy")" = proxy-only ]; then
            proxy_dns_port=${toString port.coreRealDns}
            proxy_dns_listener=real-dns
            split='{"entries":[],"context":null}'
          fi
          ''}
          new_status=blocked
          state_reason="mode-$mode: encrypted resolver only"
          servers=""
          dot_state=not-probed
          dot_result='{"status":"not-probed","rcode":null,"ede":[],"detail":"not-probed"}'
          host_dns=(dns)
          if [ "$mode" != proxy ]; then host_dns+=(direct-dns); fi
          if ! listener_detail=$(${config.my.proxy.listenerCheck} "''${host_dns[@]}" 2>&1); then
            new_status=resolver-error; state_reason="local DNS listener check failed: $listener_detail"
          elif [ "$mode" = proxy ] && { ! $MIHOMO_ON || ! dns_listener_up; }; then
            new_status=resolver-error; state_reason='mihomo DNS listener identity mismatch'
            hits=0; misses=0
          elif [ "$mode" = proxy ]; then
            if dns_ok; then hits=$((hits + 1)); misses=0; else hits=0; misses=$((misses + 1)); fi
            if [ "$hits" -ge 2 ]; then
              new_status=proxy; state_reason='mode-b: managed DNS healthy'
            elif [ "$current" = proxy ] && [ "$policy_version" = "$previous_version" ] && [ "$misses" -lt 2 ]; then
              new_status=proxy; state_reason='mode-b: one DNS miss, awaiting confirmation'
            elif [ "$misses" -ge 2 ]; then
              new_status=degraded-proxy; state_reason='mode-b: managed DNS probes failed'
            else
              new_status=proxy-priming; state_reason='mode-b: awaiting managed DNS confirmation'
            fi
          elif [ "$mode" = direct ] && ! $MIHOMO_ON; then
            hits=0; misses=0
            # Hand DNS back to the local encrypted resolver before probing it.
            # The eventual verdict still controls readiness and fallback.
            case "$current" in
              proxy|proxy-priming|degraded-proxy|pending)
                if [ "$split_ok" = 1 ]; then publish_servers dot || true; fi ;;
            esac
            link=$(${pkgs.python3}/bin/python3 ${../identity/link.py} ${linkSettings} 2>/dev/null || echo '{}')
            ident=$(printf '%s' "$link" | jq -r '.identity // "offline"')
            servers=$(printf '%s' "$link" | jq -r '.servers[]?')
            # A link without usable resolvers still has a bounded way out, so the
            # encrypted path failing is never an unqualified blackout.
            [ -n "$servers" ] || servers=${lib.escapeShellArg transportFallback}
            if [ "$ident" != "$last_ident" ]; then
              last_ident="$ident"; budget_epoch=$(cat /proc/sys/kernel/random/uuid); dot_fails=0; dot_grace_rounds=0; ever_secure=0
              dot_stalls=0; dot_recovery_attempted=0
              load_budget || exit 1
            fi
            if [ "$allow_plaintext" = 0 ] && dot_routes_unreachable; then
              # Keep the local resolver and its cache available while offline.
              # Probe again when a route returns, including over IPv6 or Wi-Fi.
              window_until=0
              new_status=degraded-dot-only
              state_reason='mode-a: no route to configured encrypted DNS'
            elif dot_ok; then
              dot_grace_rounds=0; dot_fails=0; no_resolver_logged=0; ever_secure=1
              new_status=dot
              state_reason='mode-a: encrypted upstream and DNSSEC validation healthy'
              # The deadline is dropped on recovery, the pool is not: it
              # refills at 1:1 below, so a flapping upstream keeps its
              # accumulated allowance instead of regaining a full one.
              window_until=0
            elif [ "$ever_secure" = 0 ] && [ "$dot_state" = indeterminate ] \
                 && [ "$dot_grace_rounds" -lt "$prime_rounds" ]; then
              # A cold validator has to prime its trust anchor before its first
              # verdict means anything; a 3s deadline used to turn that into a
              # permanent "validation failed".
              dot_grace_rounds=$((dot_grace_rounds + 1))
              new_status=dot-priming
              state_reason='mode-a: waiting for the first validated answer'
            else
              dot_fails=$((dot_fails + 1))
              new_status=degraded-dot-only
              state_reason='mode-a: encrypted resolver only; no plaintext upstream'
              if [ "$allow_plaintext" = 0 ]; then
                window_until=0
                state_reason="mode-a: strict encryption; plaintext recovery disabled ($dot_state)"
              elif [ -n "$servers" ]; then
                no_resolver_logged=0
                [ "$dot_fails" != 1 ] || open_window || exit 1
                now=$(now_mono)
                if [ -e "$runtime/force-plaintext" ]; then
                  new_status=degraded-plaintext
                  state_reason="mode-a: explicit plaintext override ($dot_state)"
                elif [ "$now" -lt "$window_until" ]; then
                  new_status=bootstrap-plaintext
                  state_reason="mode-a: bounded plaintext window ($dot_state)"
                elif [ "$budget_left" -gt 0 ]; then
                  # Renew the window while the budget allows it: a flaky
                  # encrypted upstream must not end in a manual recovery, and the
                  # budget still caps the total plaintext time per session.
                  conn=$(nmcli -t networking connectivity 2>/dev/null || true)
                  open_window || exit 1
                  if [ "$conn" = portal ] || [ "$conn" = limited ]; then
                    new_status=portal-plaintext
                    state_reason="mode-a: bounded portal plaintext window ($dot_state)"
                  else
                    new_status=bootstrap-plaintext
                    state_reason="mode-a: bounded plaintext window ($dot_state)"
                  fi
                else
                  state_reason="mode-a: plaintext budget spent; encrypted resolver only ($dot_state)"
                fi
              elif [ "$no_resolver_logged" = 0 ]; then
                no_resolver_logged=1
                echo 'dns-upstream: no DHCP or configured plaintext resolver; encrypted resolver only' >&2
              fi
            fi
          else
            hits=0; misses=0
          fi

          if [ "$split_ok" = 0 ]; then
            new_status=split-error; servers=""
            state_reason='split DNS policy unreadable: forwarding disabled'
          fi
          previous="$current"
          if ! apply_state "$new_status"; then
            # Do not claim the desired server list is active until it applies.
            budget interrupt || exit 1
            current=pending
            state_reason="DNS apply failed: $apply_reason; retrying"
            publish_dns
            echo "dns-upstream: apply failed ($apply_reason); retrying" >&2
            interval=2
          elif [ "$current" != "$previous" ]; then
            # A state flip is news: look again quickly before settling.
            interval=2
            degraded_rounds=0
          elif [ "$current" = dot ] || [ "$current" = proxy ]; then
            degraded_rounds=0
            if [ "$interval" -lt 60 ]; then interval=$((interval * 2 > 60 ? 60 : interval * 2)); fi
          elif [ "$degraded_rounds" -lt 3 ]; then
            degraded_rounds=$((degraded_rounds + 1))
            interval=2
          else
            # A resolver that stays degraded is not going to change in two
            # seconds; back off to 15 so a dead uplink stops a hot loop, while
            # recovery is still noticed well inside one plaintext window.
            degraded_rounds=$((degraded_rounds + 1))
            if [ "$interval" -lt 15 ]; then interval=$((interval * 2 > 15 ? 15 : interval * 2)); fi
          fi
          systemd-notify WATCHDOG=1
          [ "$woken" = 0 ] || continue
          nap "$interval"
        done
      ''}";

      Restart = "always";
      RestartSec = "5";
    };
  };

  systemd.services.dnsmasq.after = [ "nftables.service" "unbound.service" ];

  # dns-upstream runs without CAP_DAC_OVERRIDE, so it cannot read dhcpcd's
  # 0600 control socket. The exit hook mirrors the current DHCPv4 DNS servers
  # before the uplink wake tells link discovery to read them.
  networking.dhcpcd.runHook = lib.mkBefore ''
    if [ -n "''${interface:-}" ]; then
      dns_mirror_file="/run/dhcpcd/dns-$interface"
      case "$reason" in
        BOUND|RENEW|REBIND|REBOOT|INFORM|TIMEOUT|STATIC)
          dns_mirror_tmp=
          if [ -n "''${new_domain_name_servers:-}" ] \
            && dns_mirror_tmp=$(${pkgs.coreutils}/bin/mktemp "$dns_mirror_file.XXXXXX") \
            && printf "domain_name_servers='%s'\n" "$new_domain_name_servers" > "$dns_mirror_tmp" \
            && ${pkgs.coreutils}/bin/chmod 0644 "$dns_mirror_tmp" \
            && ${pkgs.coreutils}/bin/mv -fT -- "$dns_mirror_tmp" "$dns_mirror_file"; then
            :
          else
            [ -z "$dns_mirror_tmp" ] || ${pkgs.coreutils}/bin/rm -f -- "$dns_mirror_tmp"
            ${pkgs.coreutils}/bin/rm -f -- "$dns_mirror_file"
          fi
          ;;
        PREINIT|EXPIRE|FAIL|NAK|NOCARRIER|STOP|RELEASE|DEPARTED)
          ${pkgs.coreutils}/bin/rm -f -- "$dns_mirror_file"
          ;;
      esac
    fi
  '';

  # dnsmasq can bind with an empty servers-file. The coordinator selects a
  # default upstream after authenticating the listeners and reading policy.
  systemd.tmpfiles.rules = [
    "d /run/dns-policy 0755 root root -"
    "f /run/dns-policy/split-epoch 0644 root root - 0"
    "d /run/dns-upstream 0755 root root -"
    "f /run/dns-upstream/servers.conf 0644 root root -"
    "f /run/dns-upstream/base-servers.conf 0644 root root -"
  ];
}
