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
      version=0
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
          --arg checked "$(date -Iseconds)" \
          '{result:$result,version:$version,checked_at:$checked,detail:$detail,
            monotonic_seconds:$monotonic,boot_id:$boot}' > /run/netsec/state.json.$$
        mv -f /run/netsec/state.json.$$ /run/netsec/state.json
        atomic_write "$RESULT" "$result"
        atomic_write /run/netsec/verified-version "$version"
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
      ${config.my.proxy.routingCommand} check "$mode" || fail 'routing outer-transport boundary differs'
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
        for _ in 1 2 3 4 5; do
          if ${config.my.proxy.listenerCheck} "$@"; then return 0; fi
          sleep 1
        done
        return 1
      }
      listeners dns || live_fail 'local DNS TCP/UDP listener identity mismatch'
      [ "$(cat /proc/sys/net/ipv4/ip_forward)" = 1 ] || live_fail 'IPv4 forwarding disabled'

      case "$mode" in
        proxy)
          $IS_MIHOMO_ON || live_fail 'proxy mode without a core in the service cgroup'
          ${pkgs.python3}/bin/python3 ${../proxy/health.py} ${config.my.proxy.activeHealthSettings} --fast >/dev/null \
            || live_fail 'core configuration differs from managed proxy invariants'
          ${pkgs.python3}/bin/python3 ${../dns/resolved_policy.py} ${config.my.proxy.resolvedPolicySettings} --check \
            || warn 'TUN resolver routing has not converged to the managed gateway'
          ${lib.optionalString config.my.proxy.tunMode ''
          ${config.my.proxy.tunCheck} || live_fail 'TUN kernel path is not ready'
          ${lib.optionalString config.my.proxy.coreNetns "${pkgs.iproute2}/bin/ip netns exec ${config.my.proxy.coreTopology.namespace} "}$NFT list table inet mihomo >/dev/null || live_fail 'mihomo auto-redirect table missing'
          ''}
          listeners relay core || live_fail 'proxy listener identity mismatch'
          if [ "$(cat /run/dns-upstream/status)" != proxy ]; then
            warn 'DNS has not converged to mihomo'
          else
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
            if ! client_dns "$dns_pool" 20 "''${dns_names[@]}"; then
              live_fail "client DNS probe failed: $client_dns_error"
            fi
          fi
          ;;
        blocked)
          # core-gone and service-gone are valid protected states. A missing
          # process must not make a correctly installed Mode C fail verification.
          ;;
        direct)
          if $IS_MIHOMO_ON; then live_fail 'direct mode while a core is running'; fi
          ${lib.optionalString config.my.proxy.tunMode ''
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
      # Hold the writer lock through publication; requests arriving after our
      # capture remain in the immutable queue for the .path to schedule again.
      flock -x -w 10 9 || fail 'cannot acquire result publication lock'
      if ! still_current; then completed=1; exit 0; fi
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

