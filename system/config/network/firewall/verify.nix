{ pkgs, config, lib, ... }:

let
  m = config.my.machine;
  port = m.ports;

in
{
  # A verifier reports a machine-readable result even when a tool fails. Its
  # exit status deliberately does not prevent a corrective nixos-rebuild.
  systemd.services.nftables-verify = {
    description = "Verify ordered nftables policy and proxy runtime";
    after = [ "nftables.service" "proxy-mode.service" "mihomo.service" "dnsmasq.service" "unbound.service" ];
    wants = [ "nftables.service" "proxy-mode.service" ];
    wantedBy = [ "multi-user.target" ];
    unitConfig.StartLimitIntervalSec = 0;

    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "60s";
      NoNewPrivileges = true;
      RuntimeDirectory = "netsec";
      RuntimeDirectoryMode = "0755";
      RuntimeDirectoryPreserve = true;
    };

    script = ''
      set -Eeuo pipefail
      PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.gnugrep pkgs.systemd pkgs.iproute2 pkgs.dnsutils pkgs.util-linux pkgs.jq ]}
      NFT=${pkgs.nftables}/bin/nft
      RULE_CHECK=${config.my.proxy.rulesCheck}
      EXPECTED=${config.my.proxy.expectedRules}
      IS_MIHOMO_ON=${config.my.proxy.isMihomoOn}
      RESULT=/run/netsec/result
      source ${./rules-snapshot.sh}
      SNAPSHOT=""
      completed=0
      degraded=0
      deferred=0
      version=0
      transparent=disabled
      strict=disabled
      relay=disabled
      dns=pending
      dns_client=disabled
      guest_dns=disabled
      guest_relay=disabled
      shopt -s nullglob
      requests=(/run/netsec/requests/request.*)
      atomic_write() { printf '%s\n' "$2" > "$1.$$" && mv -f "$1.$$" "$1"; }
      still_current() { [ "$(cat /run/proxy-mode/version 2>/dev/null)" = "$version" ]; }
      ack_requests() { if [ "''${#requests[@]}" -gt 0 ]; then rm -f -- "''${requests[@]}"; fi; }
      publish_result() {
        local result="$1" detail="$2"
        local monotonic unused
        read -r monotonic unused < /proc/uptime
        jq -n --arg result "$result" --arg detail "$detail" --argjson version "$version" \
          --argjson monotonic "$monotonic" --arg boot "$(cat /proc/sys/kernel/random/boot_id)" \
          --arg transparent "$transparent" --arg strict "$strict" --arg relay "$relay" --arg dns "$dns" \
          --arg dns_client "$dns_client" \
          --arg guest_dns "$guest_dns" --arg guest_relay "$guest_relay" \
          --arg checked "$(date -Iseconds)" \
          '{result:$result,version:$version,checked_at:$checked,detail:$detail,
            monotonic_seconds:$monotonic,boot_id:$boot,
            paths:{transparent:$transparent,strict:$strict,relay:$relay,dns:$dns,dns_client:$dns_client,
                   guest_dns:$guest_dns,guest_relay:$guest_relay}}' > /run/netsec/state.json.$$
        mv -f /run/netsec/state.json.$$ /run/netsec/state.json
        atomic_write "$RESULT" "$result"
        atomic_write /run/netsec/verified-version "$version"
        rm -f /run/netsec/observer-deferred
      }
      fail() {
        completed=1
        echo "nftables-verify: FAIL: $1" >&2
        ${pkgs.python3}/bin/python3 ${./alerts.py} set nftables-verify "$1" || true
        publish_result failed "$1" || true
        ack_requests
        ${pkgs.systemd}/bin/systemd-cat -t netsec-alert -p err ${pkgs.coreutils}/bin/echo "netsec-alert: $1" || true
        wall "NETSEC ALERT: $1" || true
        exit 0
      }
      on_exit() {
        rc=$?
        trap - EXIT
        remove_rules_snapshot
        if [ "$completed" != 1 ]; then
          if [ -e "/proc/$$/fd/9" ]; then flock -x -w 10 9 || true; fi
          if [ "$version" != 0 ] && ! still_current; then exit 0; fi
          fail "verifier terminated before completion (exit $rc)"
        fi
        exit 0
      }
      trap on_exit EXIT
      warn() { echo "nftables-verify: WARN: $1" >&2; degraded=1; }
      # Lock only the policy snapshot, not slow liveness probes. All writers use
      # this lock, so the status and JSON snapshot describe the same commit.
      mkdir -p /run/proxy-mode
      exec 9>/run/proxy-mode/lock
      flock -s -w 10 9 || fail 'cannot acquire policy snapshot lock'
      state=$(cat /run/proxy-mode/state.json)
      version=$(printf '%s' "$state" | jq -er '.policy_version // .version')
      mode=$(printf '%s' "$state" | jq -er '.mode')
      case "$mode" in proxy|blocked|direct) ;; *) fail "invalid enforcement mode: $mode" ;; esac
      new_rules_snapshot /run/netsec rules || fail 'cannot create private ruleset snapshot'
      $NFT -j list ruleset > "$SNAPSHOT" || fail 'cannot read kernel nftables state'
      "$RULE_CHECK" compare "$EXPECTED/$mode.json" "$SNAPSHOT" \
        || fail "ordered rules/hook/policy differ from this generation ($mode)"
      ${lib.optionalString config.my.proxy.runtimeRouting ''
      ${config.my.proxy.routingCommand} check "$mode" "$SNAPSHOT" || fail 'routing outer-transport boundary differs'
      ''}
      remove_rules_snapshot
      flock -u 9

      # Ignore a liveness result collected across a newer commit; the mode-change
      # notification will schedule another check, and the timer remains a backstop.
      live_fail() {
        flock -x -w 10 9 || fail 'cannot acquire failure publication lock'
        if still_current; then fail "$1"; else completed=1; exit 0; fi
      }
      listeners() {
        local rc
        for _ in 1 2 3 4 5; do
          rc=0
          ${config.my.proxy.listenerCheck} "$@" || rc=$?
          [ "$rc" != 0 ] || return 0
          sleep 1
        done
        return "$rc"
      }
      defer_observation() {
        echo "nftables-verify: waiting for $1" >&2
        deferred=1
      }
      [ "$(cat /proc/sys/net/ipv4/ip_forward)" = 1 ] || live_fail 'IPv4 forwarding disabled'

      case "$mode" in
        proxy)
          $IS_MIHOMO_ON || live_fail 'proxy mode without a core in the service cgroup'
          if ! health=$(${pkgs.python3}/bin/python3 ${../proxy/health.py} ${config.my.proxy.activeHealthSettings} --fast); then
            if [ "$(jq -r '.reason' <<< "$health")" = observer-unavailable ]; then
              defer_observation 'core listener observation'
            else
              live_fail 'core configuration differs from managed proxy invariants'
            fi
          fi
          ${pkgs.python3}/bin/python3 ${../dns/resolved_policy.py} ${config.my.proxy.resolvedPolicySettings} --check-tun \
            || warn 'TUN resolver routing has not converged to the managed gateway'
          ${lib.optionalString config.my.proxy.tunMode ''
          tun_status=0
          ${config.my.proxy.tunCheck} || tun_status=$?
          case "$tun_status" in
            0) transparent=ready ;;
            2) defer_observation 'TUN observation' ;;
            *) live_fail 'TUN kernel path is not ready' ;;
          esac
          ${lib.optionalString (!config.my.proxy.microvmEnabled) ''
          ${lib.optionalString config.my.proxy.coreNetns "${pkgs.iproute2}/bin/ip netns exec ${config.my.proxy.coreTopology.namespace} "}$NFT list table inet mihomo >/dev/null || live_fail 'mihomo auto-redirect table missing'
          ''}
          ''}
          ${lib.optionalString config.my.proxy.strictBrowser ''
          strict_status=0
          ${config.my.proxy.listenerCheck} core-strict || strict_status=$?
          case "$strict_status" in
            0) strict=ready ;;
            2) strict=pending; warn 'strict inlet observation unavailable' ;;
            *) strict=unavailable; warn 'strict inlet listener identity mismatch' ;;
          esac
          ''}
          ${lib.optionalString (config.my.proxy.transparentGuestInterfaces != [ ]) ''
          if ${config.my.proxy.listenerCheck} core-guest; then
            guest_relay=ready
          else
            guest_relay=unavailable
            warn 'transparent guest listener unavailable'
          fi
          ''}
          if listeners relay; then
            relay=ready
          else
            relay=unavailable
            warn 'Gost relay listener identity mismatch'
          fi
          if listeners dns; then
            dns=ready
          else
            dns=unavailable
            warn 'host DNS TCP/UDP listener identity mismatch'
          fi
          dns_client=pending
          if [ "$dns" = ready ] && [ "$(cat /run/dns-upstream/status 2>/dev/null || true)" = proxy ]; then
            # Validating and redir-host cores need existing positive names.
            # Synthetic-only cores can probe a fresh name without public DNS.
            ${if config.my.proxy.localDnssec || !config.my.proxy.tunMode then ''
            dns_names=( ${lib.concatMapStringsSep " " lib.escapeShellArg config.my.proxy.tunProbeNames} )
            '' else ''
            dns_names=( "$(date +%s%N).probe.example.com" )
            ''}
            DIG=${pkgs.dnsutils}/bin/dig
            DNS_PORT=${toString port.dnsmasq}
            source ${./client_dns.sh}
            dns_pool=${lib.escapeShellArg (if config.my.proxy.tunMode then config.my.proxy.fakeIpNet else "0.0.0.0/0")}
            ${lib.optionalString (config.my.proxy.ipTunnel != null) ''
            if [ "$(printf '%s' "$state" | jq -r '.routing_requested')" = proxy-only ]; then
              dns_exclude=$dns_pool
              dns_pool=0.0.0.0/0
            fi
            ''}
            if client_dns "$dns_pool" 20 "''${dns_names[@]}"; then
              dns_client=ready
            else
              dns_client=unavailable
              warn "client DNS probe failed: $client_dns_error"
            fi
          else
            warn 'DNS has not converged to mihomo'
          fi
          ;;
        blocked)
          # core-gone and service-gone are valid protected states. A missing
          # process must not make a correctly installed Mode C fail verification.
          ;;
        direct)
          transparent=ready
          if $IS_MIHOMO_ON; then live_fail 'direct mode while a core is running'; fi
          ${lib.optionalString config.my.proxy.microvmEnabled ''
          # Guest devices vanish with the VMMs. A detached, persistent TAP
          # inside the host namespace is expected even in direct mode.
          for group in system.slice/mihomo.service untrusted.slice/mihomo-entry.service; do
            members=/sys/fs/cgroup/$group/cgroup.procs
            if [ -r "$members" ] && read -r _ < "$members"; then
              live_fail "direct mode with a running service in $group"
            fi
          done
          ''}
          ${lib.optionalString (config.my.proxy.tunMode && !config.my.proxy.microvmEnabled) ''
          # With a required TUN, direct mode must have no TUN device: its
          # presence means a desktop profile's tun.enable is overriding my.proxy.tunMode.
          # Retry briefly so a core's own teardown is not judged mid-flight.
          tun_gone=1
          for _ in 1 2 3; do
            if ! ip ${lib.optionalString config.my.proxy.coreNetns "-n ${config.my.proxy.coreTopology.namespace}"} link show dev ${lib.escapeShellArg config.my.proxy.tunDev} >/dev/null 2>&1; then
              tun_gone=1; break
            fi
            tun_gone=0; sleep 1
          done
          [ "$tun_gone" = 1 ] || live_fail "direct mode is recorded but the ${config.my.proxy.tunDev} device exists (a desktop profile's tun.enable is overriding my.proxy.tunMode)"
          ''}
          ;;
      esac
      if [ "$mode" != proxy ]; then
        if listeners dns direct-dns; then
          dns=ready
        else
          dns=unavailable
          warn 'host DNS TCP/UDP listener identity mismatch'
        fi
      fi
      ${lib.optionalString (config.my.hardening.socketGuestUsers != [ ] || config.my.proxy.controlledSources) ''
      if ${config.my.proxy.listenerCheck} socket-guest-dns; then
        guest_dns=ready
      else
        guest_dns=unavailable
        warn 'infrastructure DNS listener unavailable'
      fi
      ''}
      # Hold the writer lock through publication; requests arriving after our
      # capture remain in the immutable queue for the .path to schedule again.
      flock -x -w 10 9 || fail 'cannot acquire result publication lock'
      if ! still_current; then completed=1; exit 0; fi
      if [ "$deferred" = 1 ]; then
        : > /run/netsec/observer-deferred
        ack_requests
        completed=1
        exit 0
      fi
      # Do not erase an alert owned by a different failing unit.
      ${pkgs.python3}/bin/python3 ${./alerts.py} clear nftables-verify
      if [ "$degraded" = 1 ]; then result=degraded; else result=ok; fi
      publish_result "$result" "$mode"
      ack_requests
      completed=1
      echo "nftables-verify: $result (mode: $mode, version: $version)"
    '';
  };

  systemd.paths.nftables-verify-pending = {
    wantedBy = [ "multi-user.target" ];
    pathConfig = {
      DirectoryNotEmpty = "/run/netsec/requests";
      Unit = "nftables-verify.service";
    };
  };

  systemd.timers.nftables-verify = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "90s"; OnUnitActiveSec = "5min"; AccuracySec = "30s"; };
  };

  # Repair the owned static policy, not merely netlink access. This takes the
  # same atomic loader/lock path as activation and never flushes foreign tables.
  systemd.services.nftables-verify-repair = {
    description = "Rebuild owned firewall policy and recheck";
    serviceConfig.Type = "oneshot";
    script = ''
      set -e
      ${pkgs.systemd}/bin/systemctl restart nftables.service
      ${pkgs.systemd}/bin/systemctl restart proxy-mode.service
      ${pkgs.systemd}/bin/systemctl start proxy-net-wake.service
      ${pkgs.systemd}/bin/systemctl restart nftables-verify.service
    '';
  };
}

