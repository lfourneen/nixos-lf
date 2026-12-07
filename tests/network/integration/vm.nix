{ pkgs, core, ... }:

let
  signedZone = import ../dns/signed-zone.nix { inherit pkgs; };
  tlsFixture = pkgs.runCommand "dns-test-tls-identity" { nativeBuildInputs = [ pkgs.openssl ]; } ''
    mkdir -p "$out"
    openssl req -x509 -newkey rsa:2048 -nodes -days 36500 \
      -subj /CN=dot.fixture.test -addext subjectAltName=DNS:dot.fixture.test \
      -addext keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign,cRLSign \
      -keyout "$out/key.pem" -out "$out/cert.pem"
    openssl req -new -newkey rsa:2048 -nodes -keyout "$out/leaf-key.pem" -subj /CN=dot.fixture.test -out request.pem
    touch index
    echo 01 > serial
    cat > ca.cnf <<'EOF'
    [ca]
    default_ca = fixture
    [fixture]
    database = index
    serial = serial
    new_certs_dir = .
    default_md = sha256
    default_days = 30
    unique_subject = no
    policy = subject
    x509_extensions = server
    [subject]
    commonName = supplied
    [server]
    subjectAltName = DNS:dot.fixture.test
    basicConstraints = CA:FALSE
    extendedKeyUsage = serverAuth
    EOF
    openssl ca -batch -notext -config ca.cnf -cert "$out/cert.pem" -keyfile "$out/key.pem" \
      -in request.pem -startdate 20000101000000Z -enddate 20010101000000Z -out "$out/expired.pem"
    openssl ca -batch -notext -config ca.cnf -cert "$out/cert.pem" -keyfile "$out/key.pem" \
      -in request.pem -startdate 20360101000000Z -enddate 20370101000000Z -out "$out/future.pem"
    openssl ca -batch -notext -config ca.cnf -cert "$out/cert.pem" -keyfile "$out/key.pem" \
      -in request.pem -startdate 20200101000000Z -enddate 20370101000000Z -out "$out/valid.pem"
    openssl verify -x509_strict -purpose sslserver -CAfile "$out/cert.pem" "$out/valid.pem"
  '';
  dnsPython = pkgs.python3.withPackages (p: [ p.dnspython ]);

in
pkgs.testers.runNixOSTest {
  name = "proxy-policy-recovery";
  node.pkgs = pkgs.lib.mkForce (pkgs.extend (_final: prev: { unstable = prev; }));

  nodes.machine = { config, lib, pkgs, ... }: {
    imports = [
      ../../../system/programs/mihomo/service/identity.nix
      ../../../system/config/machine.nix
      ../../../system/config/network/options.nix
      ../../../system/config/network/proxy/options.nix

      ({ config, lib, ... }:
        let profile = import ../../../system/config/network/proxy/profile.nix { inherit config lib; };
        in profile // {
          # Replace the test module's default without making the production
          # read-only option overridable or adding a second definition.
          options.my.proxy = profile.options.my.proxy // {
            managedDns = profile.options.my.proxy.managedDns // {
              default = profile.options.my.proxy.managedDns.default // {
                nameserver = [ "udp://100.67.0.1:15354" ];
                default-nameserver = [ "100.67.0.1" ];
                proxy-server-nameserver = [ "udp://100.67.0.1:15354" ];
                nameserver-policy = { };
                respect-rules = false;
              };
            };
            managedProfile = profile.options.my.proxy.managedProfile // {
              default = profile.options.my.proxy.managedProfile.default // {
                lf-private-targets = profile.options.my.proxy.managedProfile.default.lf-private-targets // {
                  magic-dns-suffix-file = "/run/netsec-tailnet/domain";
                };
              };
            };
          };
        })

      ../../../system/config/network/network.nix
      ../../../system/config/network/proxy/coordinator.nix
      ../../../system/config/network/dns/private-split.nix
      ../../../system/config/network/dns/upstream.nix
      ../../../system/programs/gost
      ../../../system/config/network/firewall/verify.nix
      ../../../system/config/network/firewall/alert.nix
      ../../../system/config/network/firewall/bootstrap.nix
    ];

    users.users.lfour = { isNormalUser = true; uid = 1000; };

    # The test driver's default VLAN owns 192.168.1.1 on the host. Move that
    # auxiliary network so the portal fixture really traverses an uplink.
    virtualisation.vlans = [ 9 ];
    my.proxy.nodeProbeUrls = [ "http://node.fixture.example:8080/" ];
    my.proxy.blockedDomains = [ "ads.fixture.example" "blocked.fixture.test" "OK.blocked.fixture.test" ];
    my.proxy.blockedDomainExceptions = [ "ok.blocked.fixture.test" ];
    my.proxy.tunProbeName = "tun.fixture.example";
    my.proxy.subscriptionAuditProtectedRoutes."tun.fixture.example" = "direct";
    services.tailscale.enable = lib.mkForce false;
    services.avahi.enable = lib.mkForce false;
    my.machine.dotUpstreams = [ "127.0.0.2" ];
    my.machine.dotAuthName = "dot.fixture.test";
    security.pki.certificateFiles = [ "${tlsFixture}/cert.pem" ];
    my.machine.ntsUpstreams = [ "nts.fixture.test" ];
    networking.extraHosts = "203.0.113.10 nts.fixture.test";

    services.chrony.extraConfig = ''
      ntstrustedcerts /run/netsec-nts/server.crt
    '';

    services.unbound.settings.server = {
      local-zone = [ ''"fixture.test." static'' ];
      local-data = [
        ''"fixture.test. 0 IN A 192.0.2.42"''
        ''"ok.blocked.fixture.test. 0 IN A 192.0.2.43"''
        ''"a.ok.blocked.fixture.test. 0 IN A 192.0.2.44"''
      ];

      # TLS is selected per forward zone here so this one isolated fixture can
      # use plaintext loopback. The production root forwarder still uses TLS.
      tls-upstream = lib.mkForce false;
      do-not-query-localhost = false;
      private-domain = [ "allowed.rebind.fixture.example." ];
      domain-insecure = [ "rebind.fixture.example." "fixture.test." ];
      trust-anchor-file = "${signedZone}/trust.key";
    };

    services.unbound.settings.forward-zone = lib.mkAfter [
      {
        name = "rebind.fixture.example.";
        forward-addr = [ "127.0.0.1@15355" ];
        forward-first = false;
      }

      {
        name = "signed.fixture.example.";
        forward-addr = [ "127.0.0.2@853#dot.fixture.test" ];
        forward-tls-upstream = true;
        forward-first = false;
      }
    ];

    systemd.services.netsec-rebind-fixture = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig.ExecStart = "${pkgs.python3}/bin/python3 ${../dns/rebind_fixture.py}";
    };

    systemd.services.netsec-dnssec-fixture = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig.ExecStart = "${dnsPython}/bin/python3 ${../dns/dnssec_fixture.py} ${signedZone}/zone ${tlsFixture}/cert.pem ${tlsFixture}/key.pem";
    };

    systemd.services.dns-upstream.environment.NETSEC_DNSSEC_PROBE_NAME = "signed.fixture.example.";
    environment.etc."netsec-dnssec-probe.py".source = ../../../system/config/network/dns/dnssec_probe.py;

    environment.etc."netsec-nts-server.conf".text = ''
      bindaddress 203.0.113.10
      local stratum 10
      allow 100.67.0.0/24
      pidfile /run/netsec-nts/server.pid
      bindcmdaddress /run/netsec-nts/server.sock
      cmdport 0
      ntsservercert /run/netsec-nts/server.crt
      ntsserverkey /run/netsec-nts/server.key
      ntsprocesses 0
    '';

    environment.etc."netsec-nts-untrusted.conf".text = ''
      server nts.fixture.test nts iburst
      authselectmode require
      nocerttimecheck 0
      port 0
      cmdport 0
      pidfile /run/netsec-nts/untrusted.pid
      bindcmdaddress /run/netsec-nts/untrusted.sock
    '';

    # Exercise the explicit legacy trusted development policy; the dedicated
    # guest VM covers the restricted default and mixed per-interface roles.
    my.hardening.guestPrivateEgress = true;
    my.hardening.guestNetworks.virbr0.hostTcpPorts = [ 18081 ];
    my.proxy.transparentGuestInterfaces = [ "virbr0" ];
    networking.networkmanager.unmanaged = [
      "interface-name:eth*" "interface-name:guest*"
      "interface-name:virbr0" "interface-name:wlo1"
      "interface-name:tailscale0"
    ];

    # Keep the real unit dependency graph without needing a DHCP server. All
    # packet tests use namespaces and explicitly assigned addresses inside VM.
    systemd.services.dhcpcd.serviceConfig = {
      Type = lib.mkForce "simple";
      ExecStart = lib.mkForce "${pkgs.writeShellScript "test-dhcpcd" ''exec ${pkgs.coreutils}/bin/sleep infinity''} --config ${pkgs.writeText "test-dhcpcd.conf" ""}";

      # sleep.target's network hook reloads this mocked service. A real reload
      # command would start a host dhcpcd behind the sleeping placeholder.
      ExecReload = lib.mkForce "${pkgs.coreutils}/bin/true";
      PIDFile = lib.mkForce "";
    };

    systemd.services.nftables.serviceConfig.ExecStart = lib.mkForce [
      (pkgs.writeShellScript "first-load-fault" ''
        test -e /run/allow-full-policy || exit 1
        exec ${config.my.proxy.modeScript} --reload
      '')
    ];

    environment.etc."netsec-mode-b.nft".text = config.my.proxy.proxyModeRules;
    environment.etc."netsec-mode-c.nft".text = config.my.proxy.blockedModeRules;
    environment.etc."netsec-mode-script".source = config.my.proxy.modeScript;
    environment.etc."netsec-guest-services.py".source = ../guests/guest_services_fixture.py;
    environment.etc."netsec-ntp.py".source = ../time/ntp_fixture.py;
    environment.etc."netsec-tail.py".source = ../tailscale/tailscale_fixture.py;

    environment.etc."netsec-private-rules.nft".text = (import ../../../system/config/network/network.nix {
      inherit pkgs lib;
      config = config // {
        my = config.my // {
          hardening = config.my.hardening // {
            guestPrivateEgress = false;
            guestNetworks = lib.mapAttrs (_: n: n // { hostTcpPorts = [ ]; hostUdpPorts = [ ]; }) config.my.hardening.guestNetworks;
            guestPrivateExceptions = [ { interface = "virbr0"; cidr = "100.67.0.1/32"; tcpPorts = [ 8080 ]; udpPorts = [ ]; } ];
          };
        };
      };
    }).networking.nftables.ruleset;

    environment.etc."netsec-kernel-sockets.py".text = ''
      import errno
      from pathlib import Path
      import socket

      for family, kind in ((socket.AF_RDS, socket.SOCK_SEQPACKET), (socket.AF_TIPC, socket.SOCK_RDM)):
          try:
              stream = socket.socket(family, kind)
          except OSError as error:
              assert error.errno in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT), error
          else:
              stream.close()
              raise AssertionError("disabled cluster socket family is available")
      for module in ("rds", "tipc"):
          assert not (Path("/sys/module") / module).exists(), module
    '';

    environment.etc."netsec-tproxy.py".source = ../proxy/tproxy_fixture.py;
    environment.etc."netsec-dns.py".source = ../dns/dns_fixture.py;
    environment.etc."netsec-core.py".source = ../proxy/core_fixture.py;
    environment.etc."netsec-strict-core.py".source = ../dns/strict_core_fixture.py;
    environment.etc."netsec-ndp.py".source = ../firewall/ndp_fixture.py;
    environment.etc."netsec-integration.py".source = ./integration_fixture.py;
    environment.etc."netsec-integration-policy.json".text = builtins.toJSON config.my.proxy.managedProfile;
    environment.etc."netsec-tun-check".source = config.my.proxy.tunCheck;
    environment.etc."netsec-health.json".source = config.my.proxy.healthSettings;
    environment.etc."netsec-health.py".source = ../../../system/config/network/proxy/health.py;
    environment.etc."netsec-resolved-policy.py".source = ../../../system/config/network/dns/resolved_policy.py;

    environment.etc."netsec-tailnet.json".source = config.my.proxy.resolvedPolicySettings;
    my.proxy.resolvedPolicySettings = lib.mkForce (pkgs.writeText "netsec-tailnet-fixture.json" (builtins.toJSON {
      ip = "${pkgs.iproute2}/bin/ip";
      resolvectl = "${pkgs.systemd}/bin/resolvectl";
      systemctl = "${pkgs.systemd}/bin/systemctl";
      nft = "${pkgs.nftables}/bin/nft";
      policy_lock = "/run/proxy-mode/lock";
      sleeping = "/run/dns-policy/sleeping";
      server_file = "/run/dns-upstream/servers.conf";
      tun = "Mihomo";
      tailnet = {
        enabled = true;
        interface = "tailscale0";
        resolver = "100.100.100.100";
        domain_file = "/run/netsec-tailnet/domain";
        history_file = "/run/netsec-tailnet/private-suffixes";
        cli = pkgs.writeShellScript "fixture-tailnet-status" ''cat /run/netsec-tailnet-status.json'';
      };
    }));
    systemd.services.dns-resolved-policy.serviceConfig.ExecStartPre = pkgs.writeShellScript "hold-fixture-resolved" ''
      if [ -e /run/netsec-tailnet/hold-reconcile ]; then
        ${pkgs.coreutils}/bin/touch /run/netsec-tailnet/reconcile-waiting
        while [ -e /run/netsec-tailnet/hold-reconcile ]; do ${pkgs.coreutils}/bin/sleep 0.1; done
      fi
    '';

    environment.etc."netsec-events.py".source = ../../../system/config/network/proxy/events.py;
    environment.etc."netsec-events-test.py".source = ./events_fixture.py;
    environment.etc."netsec-listeners-test.py".source = ./listeners_fixture.py;
    environment.etc."netsec-listener-check".source = config.my.proxy.listenerCheck;
    environment.etc."netsec-launcher".text = "${core}/bin/mihomo\n";

    systemd.services.mihomo.serviceConfig.ExecStart = pkgs.writeShellScript "test-core-listeners" ''
      if test -e /run/netsec-real-profile.json; then
        install -d -m 0755 /run/mihomo-core/core /run/user/1000/mihomo
        rm -f /run/user/1000/mihomo/controller.sock
        ${pkgs.socat}/bin/socat \
          UNIX-LISTEN:/run/user/1000/mihomo/controller.sock,mode=0777,fork,unlink-early \
          UNIX-CONNECT:/run/mihomo-core/core/mihomo.sock &
        for _ in 1 2 3 4 5 6 7 8 9 10; do
          test -S /run/user/1000/mihomo/controller.sock && break
          sleep 0.1
        done
        exec ${core}/bin/mihomo -d /run/netsec-real-core -f /run/netsec-real-profile.json \
          -ext-ctl-unix /run/mihomo-core/core/mihomo.sock
      fi
      exec ${pkgs.python3}/bin/python3 /etc/netsec-listeners-test.py serve "$(cat /run/listener-good-protocol)" --mixed --tproxy
    '';

    systemd.services.mihomo.environment = {
      LF_MANAGED_PROXY_POLICY = pkgs.writeText "vm-managed-policy.json" (builtins.toJSON config.my.proxy.managedProfile);
      SKIP_SYSTEM_IPV6_CHECK = "1";
    };

    systemd.services.netsec-listener-impostor.serviceConfig.ExecStart =
      let fixture = pkgs.writeShellScript "test-impostor-listeners" ''
        exec ${pkgs.python3}/bin/python3 /etc/netsec-listeners-test.py serve "$(cat /run/listener-bad-protocol)"
      '';
      # The fixture must bind a reserved port with an untrusted socket UID.
      in "${pkgs.util-linux}/bin/setpriv --reuid=lfour --regid=users --clear-groups ${fixture}";

    environment.etc."netsec-split-test.py".source = ../dns/split_fixture.py;
    environment.etc."netsec-policy.py".source = ../../../system/config/network/dns/dns_policy.py;
    environment.etc."netsec-rules-check".source = config.my.proxy.rulesCheck;
    environment.etc."netsec-expected".source = config.my.proxy.expectedRules;

    my.proxy.splitDnsProfileUuids = [ "approved" ];
    my.proxy.privateSplitDns."protected.corp.test" = {
      profileUuid = "approved";
      resolver = "10.1.2.53";
    };
    environment.etc."netsec-split.json".text = builtins.toJSON {
      nft = "${pkgs.nftables}/bin/nft";
      nmcli = pkgs.writeShellScript "test-split-nmcli" ''
        case "$*" in
          *GENERAL.CON-UUID*)
            printf 'approved\n/org/freedesktop/NetworkManager/ActiveConnection/%s\n' "$(cat /run/split-active)"
            ;;
          *) printf '10.1.2.53\n\ncorp.test\n\n' ;;
        esac
      '';
      wireless = "wlo1";
      split_profiles = [ "approved" ];
      split_cidrs = [ "10.0.0.0/8" ];
      private_split = config.my.proxy.privateSplitDns;
      runtime = "/run/dns-upstream";
      allow_plaintext = true;
    };

    environment.etc."test-dns-sleep.json".text = builtins.toJSON {
      nft = pkgs.writeShellScript "fault-inject-sleep-nft" ''
        test ! -e /run/fail-sleep-nft || exit 1
        exec ${pkgs.nftables}/bin/nft "$@"
      '';
      systemctl = "${pkgs.systemd}/bin/systemctl";
    };

    systemd.services.dns-policy-sleep.serviceConfig.ExecStart = lib.mkForce
      "${pkgs.python3}/bin/python3 ${../../../system/config/network/dns/dns_sleep.py} /etc/test-dns-sleep.json before";
    systemd.services.dns-policy-resume.serviceConfig.ExecStart = lib.mkForce
      "${pkgs.python3}/bin/python3 ${../../../system/config/network/dns/dns_sleep.py} /etc/test-dns-sleep.json resume";

    # Hold sleep.target without invoking suspend or freezing the test driver.
    systemd.services.netsec-test-sleep-hold = {
      requires = [ "sleep.target" ];
      after = [ "sleep.target" ];
      serviceConfig = { Type = "oneshot"; RemainAfterExit = true; ExecStart = "${pkgs.coreutils}/bin/true"; };
    };

    environment.etc."guest-dhcpcd.conf".text = ''
      nohook resolv.conf
      nohook ntp.conf
      nohook hostname
      noipv4ll
    '';

    environment.systemPackages = [ pkgs.curl pkgs.python3 pkgs.jq pkgs.iproute2 pkgs.nftables
      pkgs.dnsmasq pkgs.dhcpcd pkgs.dnsutils pkgs.util-linux pkgs.openssl pkgs.netcat ];
    virtualisation.memorySize = 1536;
  };

  testScript = ''
    import ipaddress
    import json
    import shlex
    import time

    def dot_guard_drops():
        # The guard sits at priority -196, ahead of sing-tun's auto-redirect, so
        # this counter is the proof that the guard refused the flow rather than
        # a proxy path simply being unreachable.
        for line in machine.succeed("nft list chain inet lf_filter lf_dns_egress_guard").splitlines():
            if "drop" in line and "packets" in line:
                return int(line.split("packets ")[1].split()[0])
        return 0

    def wait_proxy(timeout=120):
        try:
            machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = proxy", timeout=timeout)
        except Exception:
            print(machine.execute("cat /run/proxy-mode/state.json /run/proxy-mode/health.json; /etc/netsec-tun-check; python3 /etc/netsec-health.py /etc/netsec-health.json --fast; ps -eo pid,cgroup,args; journalctl -u proxy-mode -u mihomo --no-pager -n 60; cat /tmp/netsec-node.log"))
            raise

    def assert_hotplug_dns_unseen():
        machine.succeed("ip netns exec hotplug nft -j list counter inet dns_wire dns | jq -e '.nftables[-1].counter.packets == 0'")

    start_all()
    machine.wait_for_unit("network-firewall-bootstrap.service")
    machine.fail("modprobe rds")
    machine.fail("modprobe tipc")
    machine.succeed("setpriv --reuid=1000 --clear-groups python3 /etc/netsec-kernel-sockets.py")
    machine.wait_until_fails("systemctl is-active --quiet nftables.service")
    machine.succeed("nft list table inet lf_bootstrap")
    machine.fail("nft list table inet lf_filter")

    # The peer is outside the host network stack, despite living in the VM.
    machine.succeed("ip netns add outside; ip link add ens1 type veth peer name peer0; ip link set peer0 netns outside")
    machine.succeed("ip addr add 100.67.0.2/24 dev ens1; ip link set ens1 up")
    # Both hotplug defaults and reapplication to an existing link must work.
    machine.succeed("ip link add hardening0 type dummy; udevadm settle")
    for interface in ("lo", "ens1", "hardening0"):
        for family in ("ipv4", "ipv6"):
            for setting in ("accept_redirects", "accept_source_route"):
                machine.wait_until_succeeds(f"test $(sysctl -n net.{family}.conf.{interface}.{setting}) = 0")
        machine.wait_until_succeeds(f"test $(sysctl -n net.ipv4.conf.{interface}.send_redirects) = 0")
    machine.succeed("sysctl -w net.ipv4.conf.hardening0.send_redirects=1; ${pkgs.systemd}/lib/systemd/systemd-sysctl --prefix=/net/ipv4/conf/hardening0")
    machine.succeed("test $(sysctl -n net.ipv4.conf.hardening0.send_redirects) = 0; test $(sysctl -n net.ipv4.ip_forward) = 1; test $(sysctl -n net.ipv4.conf.all.rp_filter) = 2; ip link del hardening0")
    machine.succeed("ip -n outside addr add 100.67.0.1/24 dev peer0; ip -n outside addr add 203.0.113.10/32 dev peer0; ip -n outside link set peer0 up; ip -n outside link set lo up")
    machine.succeed("ip -6 addr replace fe80::2/64 dev ens1 nodad; python3 /etc/netsec-ndp.py")
    machine.succeed("ip route add 203.0.113.10/32 via 100.67.0.1 dev ens1")
    machine.succeed("python3 -m http.server 8080 --bind 0.0.0.0 >/tmp/host-http.log 2>&1 &")
    machine.fail("ip netns exec outside curl --noproxy '*' -fsS --connect-timeout 1 http://100.67.0.2:8080")

    with subtest("bootstrap guards DNS before full policy on a new uplink"):
        machine.succeed("ip netns add hotplug; ip link add enusb0 type veth peer name hot-peer; ip link set hot-peer netns hotplug; ip link set enusb0 up")
        machine.succeed("ip -n hotplug addr add 172.30.99.1/24 dev hot-peer; ip -n hotplug addr add 2001:db8:99::1/64 dev hot-peer nodad; ip -n hotplug link set hot-peer up; ip -n hotplug link set lo up; ip addr add 2001:db8:99::2/64 dev enusb0 nodad")
        machine.succeed("systemd-run --unit=netsec-hotplug-dhcp ip netns exec hotplug ${pkgs.dnsmasq}/bin/dnsmasq --keep-in-foreground --conf-file=/dev/null --port=0 --interface=hot-peer --dhcp-leasefile=/run/netsec-hotplug-dhcp.leases --dhcp-authoritative --dhcp-range=172.30.99.2,172.30.99.8,1h")
        machine.wait_until_succeeds("ip netns exec hotplug ss -uln | grep -q ':67 '", timeout=20)
        machine.succeed("dhcpcd -B -1 -4 -t 10 --config /etc/guest-dhcpcd.conf enusb0 && ip -4 addr show dev enusb0 | grep -q 172.30.99.", timeout=30)
        machine.succeed("systemd-run --unit=netsec-hotplug-portal ip netns exec hotplug ${pkgs.python3}/bin/python3 -m http.server 80 --bind ::")
        for address in ("172.30.99.1", "[2001:db8:99::1]"):
            machine.wait_until_succeeds(f"curl --noproxy '*' -fsS --max-time 1 'http://{address}/' >/dev/null", timeout=20)
        machine.succeed("ip netns exec hotplug nft add table inet dns_wire; ip netns exec hotplug nft add counter inet dns_wire dns; ip netns exec hotplug nft 'add chain inet dns_wire input { type filter hook input priority -300; policy accept; }'; ip netns exec hotplug nft 'add rule inet dns_wire input iifname hot-peer meta l4proto { tcp, udp } th dport { 53, 853 } counter name dns'")
        for address in ("172.30.99.1", "2001:db8:99::1"):
            for transport in ("", "+tcp"):
                machine.fail(f"dig {transport} +time=1 +tries=1 @{address} fixture.test A")
                machine.fail(f"setpriv --reuid=1000 --clear-groups dig {transport} +time=1 +tries=1 @{address} -p 853 fixture.test A")
        assert_hotplug_dns_unseen()

    machine.succeed("touch /run/allow-full-policy; systemctl reset-failed nftables.service; systemctl start nftables.service; systemctl start proxy-mode.service")
    machine.wait_for_unit("proxy-mode.service")
    machine.fail("nft list table inet lf_bootstrap")
    machine.succeed("python3 /etc/netsec-ndp.py")
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = direct")
    # A real NTS server in the peer namespace, trusted only by this VM client.
    machine.succeed("mkdir -p /run/netsec-nts; openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=nts.fixture.test -addext subjectAltName=DNS:nts.fixture.test -keyout /run/netsec-nts/server.key -out /run/netsec-nts/server.crt >/tmp/netsec-nts-cert.log 2>&1")
    machine.succeed("systemd-run --unit=netsec-nts-server ip netns exec outside ${pkgs.chrony}/bin/chronyd -n -x -u root -f /etc/netsec-nts-server.conf")
    machine.wait_until_succeeds("ip netns exec outside ss -ltn | grep -q ':4460 '")
    machine.succeed("systemctl reset-failed chronyd; systemctl restart chronyd")
    machine.wait_until_succeeds("chronyc -n sources | grep -Eq '^\\^\\*[[:space:]]+203.0.113.10'", timeout=90)
    machine.succeed("chronyc -n authdata | grep -q NTS; chronyc tracking | grep -q 'Leap status.*Normal'")
    # Chrony consumes and removes saved cookies when it loads them at startup.
    machine.succeed("systemctl stop chronyd && find /var/lib/chrony -name '*.nts' | grep -q . && systemctl start chronyd")
    machine.wait_until_succeeds("chronyc -n sources | grep -Eq '^\\^\\*[[:space:]]+203.0.113.10'", timeout=90)
    machine.fail("${pkgs.chrony}/bin/chronyd -Q -t 5 -u root -f /etc/netsec-nts-untrusted.conf >/tmp/netsec-nts-untrusted.log 2>&1")
    machine.succeed("grep -Ei 'certificate|Could not synchronise' /tmp/netsec-nts-untrusted.log")
    machine.succeed("nft add rule inet lf_filter input tcp dport 9999 accept")
    machine.wait_until_fails("nft list chain inet lf_filter input | grep -q 9999", timeout=90)
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = direct")

    # Freeze the supervisor only inside the VM to test packet policy fragments.
    machine.succeed("systemctl stop nftables-verify-pending.path nftables-verify.timer nftables-verify.service proxy-mode.service dns-upstream.service; systemctl mask --runtime proxy-mode.service")
    machine.succeed("python3 /etc/netsec-events-test.py /etc/netsec-events.py")
    machine.succeed("python3 /etc/netsec-listeners-test.py check")
    machine.succeed("/etc/netsec-listener-check dns")
    # Existing dedicated gateway listeners survive; resolved has no wildcard
    # port 53. These checks observe both transports, not just the TCP half.
    machine.fail("ss -Hlntu 'sport = :53' | grep -Eq '0.0.0.0:53|\\[::\\]:53|\\*:53'")
    machine.succeed("printf 'server=127.0.0.1#1055\\n' >/run/dns-upstream/servers.conf; systemctl reload dnsmasq.service")
    # Inspect real processes, then exercise both sides of the hardened DNS path.
    for unit in ("dnsmasq", "unbound"):
        pid = machine.succeed(f"systemctl show --value -p MainPID {unit}").strip()
        status = dict(line.split(":", 1) for line in machine.succeed(f"cat /proc/{pid}/status").splitlines() if ":" in line)
        assert status["NoNewPrivs"].strip() == "1", (unit, status)
        assert int(status["CapBnd"], 16) & ((1 << 16) | (1 << 19) | (1 << 21)) == 0, unit
        if unit == "unbound":
            for field in ("CapPrm", "CapEff", "CapBnd", "CapAmb"):
                assert int(status[field], 16) == 0, (field, status[field])
    machine.wait_for_unit("netsec-rebind-fixture.service")
    machine.wait_for_unit("netsec-dnssec-fixture.service")
    machine.succeed("NETSEC_DNSSEC_PROBE_NAME=signed.fixture.example. python3 /etc/netsec-dnssec-probe.py 1055 | jq -e '.status == \"secure\"'")
    with subtest("Mode A redirects third uplink DNS and guards the handoff"):
        for address in ("172.30.99.1", "2001:db8:99::1"):
            if ":" in address:
                machine.succeed("ip -4 addr flush dev enusb0")
            for transport in ("", "+tcp"):
                machine.succeed(f"setpriv --reuid=1000 --clear-groups dig {transport} +short +time=2 +tries=1 @{address} fixture.test A | grep -qx 192.0.2.42")
        machine.succeed("nft flush chain ip6 lf_nat output")
        machine.fail("setpriv --reuid=1000 --clear-groups dig +time=1 +tries=1 @2001:db8:99::1 fixture.test A")
        assert_hotplug_dns_unseen()
        machine.succeed("/etc/netsec-mode-script --reload; systemctl stop netsec-hotplug-dhcp.service netsec-hotplug-portal.service; ip link del enusb0; ip netns del hotplug")
        machine.succeed("setpriv --reuid=1000 --clear-groups dig +short +time=2 +tries=1 @100.67.0.1 fixture.test A | grep -qx 192.0.2.42")
    for transport in ("", "+tcp"):
        response = machine.succeed(f"dig {transport} +dnssec +adflag +time=2 +tries=1 @127.0.0.1 -p 1055 valid.signed.fixture.example A")
        assert "status: NOERROR" in response and " ad" in response, response
        machine.succeed(f"dig {transport} +short +time=2 +tries=1 @127.0.0.1 -p 1054 valid.signed.fixture.example A | grep -qx 203.0.113.42")
        # A blocked name is answered NXDOMAIN at the front door, before either
        # upstream is consulted; dnsmasq's suffix match covers subdomains too.
        for blocked in ("ads.fixture.example", "pixel.ads.fixture.example",
                        "blocked.fixture.test", "sub.blocked.fixture.test"):
            response = machine.succeed(f"dig {transport} +time=2 +tries=1 @127.0.0.1 -p 1054 {blocked} A")
            assert "status: NXDOMAIN" in response, (blocked, response)
        # An excepted name inside a blocked domain is forwarded to the standard
        # servers instead of the blocklist, and its subdomains follow it.
        response = machine.succeed(f"dig {transport} +time=2 +tries=1 @127.0.0.1 -p 1054 ok.blocked.fixture.test A")
        assert "status: NOERROR" in response, response
        for name, address in (("ok.blocked.fixture.test", "192.0.2.43"),
                              ("a.ok.blocked.fixture.test", "192.0.2.44")):
            machine.succeed(
                f"dig {transport} +short +time=2 +tries=1 @127.0.0.1 -p 1054 {name} A | grep -qx {address}"
            )
        for checking in ("", "+cdflag"):
            response = machine.succeed(f"dig {transport} {checking} +time=2 +tries=1 @127.0.0.1 -p 1054 bogus.signed.fixture.example A")
            assert "status: SERVFAIL" in response, response
    with subtest("certificate validity and an IPv6-only transport endpoint"):
        # Cached validation stays valid; each new TLS exchange must enforce its
        # own certificate dates. The host and guest clocks are never changed.
        for certificate in ("expired", "future"):
            machine.succeed(f"mkdir -p /run/systemd/system/netsec-dnssec-fixture.service.d; printf '[Service]\\nEnvironment=NETSEC_TLS_TEST_CERT=${tlsFixture}/{certificate}.pem\\nEnvironment=NETSEC_TLS_TEST_KEY=${tlsFixture}/leaf-key.pem\\n' >/run/systemd/system/netsec-dnssec-fixture.service.d/certificate.conf; systemctl daemon-reload; systemctl restart netsec-dnssec-fixture.service")
            machine.wait_until_succeeds("ss -lnt | grep -q 127.0.0.2:853", timeout=10)
            machine.succeed("NETSEC_DNSSEC_PROBE_NAME=valid.signed.fixture.example. NETSEC_DNSSEC_PROBE_TYPE=1 NETSEC_DOT_PROBE_UPSTREAMS='127.0.0.2@853#dot.fixture.test' python3 /etc/netsec-dnssec-probe.py 1055 >/tmp/certificate-verdict.json && exit 1 || test $? = 2; jq -e '.local.status == \"secure\" and .transport.status == \"unavailable\" and .transport.detail == \"tls-certificate\"' /tmp/certificate-verdict.json || { cat /tmp/certificate-verdict.json; exit 1; }")
        machine.succeed("sed -i 's/expired.pem/valid.pem/g;s/future.pem/valid.pem/g' /run/systemd/system/netsec-dnssec-fixture.service.d/certificate.conf; systemctl daemon-reload; systemctl restart netsec-dnssec-fixture.service")
        machine.wait_until_succeeds("ss -lnt | grep -q 127.0.0.2:853", timeout=10)
        machine.succeed("NETSEC_DNSSEC_PROBE_NAME=valid.signed.fixture.example. NETSEC_DNSSEC_PROBE_TYPE=1 NETSEC_DOT_PROBE_UPSTREAMS='127.0.0.2@853#dot.fixture.test' python3 /etc/netsec-dnssec-probe.py 1055 | jq -e '.transport.status == \"reachable\"'")
        machine.succeed("rm /run/systemd/system/netsec-dnssec-fixture.service.d/certificate.conf; systemctl daemon-reload; systemctl restart netsec-dnssec-fixture.service")
        machine.wait_until_succeeds("ss -lnt | grep -q 127.0.0.2:853", timeout=10)
        machine.succeed("NETSEC_DNSSEC_PROBE_NAME=valid.signed.fixture.example. NETSEC_DNSSEC_PROBE_TYPE=1 NETSEC_DOT_PROBE_UPSTREAMS='::1@853#dot.fixture.test' python3 /etc/netsec-dnssec-probe.py 1055 | jq -e '.local.status == \"secure\" and .transport.status == \"reachable\"'")
    with subtest("authenticated NSEC cache is not encrypted transport health"):
        machine.succeed("systemctl start dns-upstream.service")
        machine.wait_until_succeeds("jq -e '.mode == \"dot\" and .dnssec_probe.transport.status == \"reachable\"' /run/dns-upstream/state.json", timeout=30)
        # With the optional boot ceiling disabled, a retained runtime file must
        # not impose a hidden deadline when the coordinator restarts.
        machine.succeed("systemctl stop dns-upstream.service; python3 /etc/netsec-dns.py budget 500; printf '1\\n' >/run/dns-upstream/boot-budget")
        machine.succeed("dig +dnssec +adflag @127.0.0.1 -p 1055 z-first.signed.fixture.example A | grep -q 'status: NXDOMAIN'")
        machine.succeed("dig +dnssec +adflag @127.0.0.1 -p 1055 short.signed.fixture.example A | grep -q 203.0.113.43")
        machine.succeed("systemctl stop netsec-dnssec-fixture.service")
        machine.sleep(2)
        # Drop the upstream SYN instead of receiving an immediate refusal, so
        # this measures the stale-answer wait ceiling under a real timeout.
        machine.succeed("nft add table inet stale_timeout; nft 'add chain inet stale_timeout output { type filter hook output priority -202; policy accept; }'; nft add rule inet stale_timeout output ip daddr 127.0.0.2 tcp dport 853 drop")
        stale_latencies = []
        for _ in range(6):
            started = time.monotonic()
            response = machine.succeed("dig +dnssec +adflag +time=2 +tries=1 @127.0.0.1 -p 1055 short.signed.fixture.example A")
            stale_latencies.append(time.monotonic() - started)
            assert "203.0.113.43" in response and " ad" in response, response
        assert max(stale_latencies) < 1.5, stale_latencies
        machine.succeed("printf %s " + shlex.quote(json.dumps(stale_latencies)) + " >/tmp/dns-stale-baseline.json")
        machine.copy_from_machine("/tmp/dns-stale-baseline.json")
        machine.succeed("nft delete table inet stale_timeout")
        # This new name has never been queried. Only cached NSEC can prove AD
        # now; the real upstream is stopped, including all persistent TLS sockets.
        cached = machine.succeed("dig +dnssec +adflag +time=2 +tries=1 @127.0.0.1 -p 1055 z-second.signed.fixture.example A")
        assert "status: NXDOMAIN" in cached and " ad" in cached, cached
        machine.succeed("NETSEC_DNSSEC_PROBE_NAME=z-third.signed.fixture.example. NETSEC_DNSSEC_PROBE_TYPE=1 NETSEC_DOT_PROBE_UPSTREAMS='127.0.0.2@853#dot.fixture.test' python3 /etc/netsec-dnssec-probe.py 1055 >/tmp/nsec-outage.json && exit 1 || test $? = 2; jq -e '.local.status == \"secure\" and .transport.status == \"unavailable\" and .status == \"unavailable\"' /tmp/nsec-outage.json")
        machine.succeed("mkdir -p /run/systemd/system/dns-upstream.service.d; printf '[Service]\\nEnvironment=NETSEC_DNSSEC_PROBE_NAME=z-fifth.signed.fixture.example.\\nEnvironment=NETSEC_DNSSEC_PROBE_TYPE=1\\n' >/run/systemd/system/dns-upstream.service.d/nsec.conf; systemctl daemon-reload; systemctl start dns-upstream.service")
        machine.wait_until_succeeds("jq -e '.mode == \"bootstrap-plaintext\" and .dnssec_probe.local.status == \"secure\" and .dnssec_probe.transport.status == \"unavailable\" and .budget_remaining <= 500' /run/dns-upstream/state.json", timeout=30)
        outage_pool = int(machine.succeed("jq -r .budget_remaining /run/dns-upstream/state.json"))
        machine.wait_until_succeeds(f"jq -e '.dnssec_status == \"unavailable\" and .budget_remaining < {outage_pool - 2}' /run/dns-upstream/state.json", timeout=30)
        machine.succeed("systemctl stop dns-upstream.service; rm /run/systemd/system/dns-upstream.service.d/nsec.conf; systemctl daemon-reload; systemctl start netsec-dnssec-fixture.service")
        machine.wait_until_succeeds("NETSEC_DNSSEC_PROBE_NAME=z-fourth.signed.fixture.example. NETSEC_DNSSEC_PROBE_TYPE=1 NETSEC_DOT_PROBE_UPSTREAMS='127.0.0.2@853#dot.fixture.test' python3 /etc/netsec-dnssec-probe.py 1055 | jq -e '.local.status == \"secure\" and .transport.status == \"reachable\" and .status == \"secure\"'", timeout=30)
    # Root diagnostics may reach this fixture; Unbound must now use a declared
    # upstream even in A, so its UID alone cannot reach an arbitrary DoT IP.
    # Other applications cannot step outside the resolver policy over 853. The
    # listener sits in the peer namespace, so this is a real public-range
    # destination rather than one of the private ranges the output chain
    # accepts unconditionally.
    machine.succeed("systemd-run --unit=netsec-dot-fixture --working-directory=/tmp ip netns exec outside ${pkgs.python3}/bin/python3 -m http.server 853 --bind 203.0.113.10")
    machine.wait_for_unit("netsec-dot-fixture.service")
    machine.wait_until_succeeds("nc -z -w 2 203.0.113.10 853", timeout=30)
    machine.fail("setpriv --reuid=983 --clear-groups nc -z -w 2 203.0.113.10 853")
    drops = dot_guard_drops()
    machine.fail("setpriv --reuid=1000 --clear-groups nc -z -w 2 203.0.113.10 853")
    assert dot_guard_drops() > drops, "the 853 drop counter did not move: the guard was not what refused the flow"
    # A real validation failure must revoke the old grant, and the host must not
    # lose DNS for it: the verdict is published and a bounded plaintext window
    # takes over while the encrypted path keeps being retried.
    machine.succeed("python3 /etc/netsec-dns.py lease 100.67.0.1 120; systemctl start dns-policy.service; nft get element inet lf_filter dns_plaintext4 '{ 100.67.0.1 }'")
    machine.succeed("rm -f /run/dns-upstream/budgets/*; mkdir -p /run/systemd/system/dns-upstream.service.d; printf '[Service]\\nEnvironment=NETSEC_DNSSEC_PROBE_NAME=bogus.signed.fixture.example.\\nEnvironment=NETSEC_DNSSEC_PROBE_TYPE=1\\nEnvironment=NETSEC_DOT_PRIME_ROUNDS=0\\n' >/run/systemd/system/dns-upstream.service.d/dnssec-test.conf; systemctl daemon-reload; systemctl start dns-upstream.service")
    machine.wait_until_succeeds("jq -e '.dnssec_status == \"validation-error\" and .mode == \"bootstrap-plaintext\" and .window_until > 0' /run/dns-upstream/state.json", timeout=60)
    machine.fail("nft get element inet lf_filter dns_plaintext4 '{ 100.67.0.1 }'")
    # Plaintext is billed against the pool one second per second, so a window
    # left open must visibly shrink the remaining allowance.
    pool_start = int(machine.succeed("jq -r .budget_remaining /run/dns-upstream/state.json"))
    assert 0 < pool_start <= 1800, pool_start
    machine.wait_until_succeeds(f"jq -e '.mode == \"bootstrap-plaintext\" and .budget_remaining < {pool_start - 4}' /run/dns-upstream/state.json", timeout=45)
    pool_spent = int(machine.succeed("jq -r .budget_remaining /run/dns-upstream/state.json"))
    assert pool_spent < pool_start - 4, (pool_start, pool_spent)
    machine.succeed("test $(jq -r .window_until /run/dns-upstream/state.json) -le $(( $(jq -r .monotonic_seconds /run/dns-upstream/state.json) + 120 )); rm /run/systemd/system/dns-upstream.service.d/dnssec-test.conf; systemctl daemon-reload; systemctl restart dns-upstream.service")
    machine.wait_until_succeeds("test $(jq -r .mode /run/dns-upstream/state.json) = dot && test $(jq -r .dnssec_status /run/dns-upstream/state.json) = secure", timeout=60)
    # A validated encrypted path earns the pool back, but a later failure must
    # continue from what is left instead of being handed a fresh 1800 s.
    machine.wait_until_succeeds(f"test $(jq -r .budget_remaining /run/dns-upstream/state.json) -gt {pool_spent}", timeout=90)
    assert int(machine.succeed("jq -r .budget_remaining /run/dns-upstream/state.json")) <= 1800
    machine.succeed("printf '[Service]\\nEnvironment=NETSEC_DNSSEC_PROBE_NAME=bogus.signed.fixture.example.\\nEnvironment=NETSEC_DNSSEC_PROBE_TYPE=1\\nEnvironment=NETSEC_DOT_PRIME_ROUNDS=0\\n' > /run/systemd/system/dns-upstream.service.d/dnssec-test.conf; systemctl daemon-reload; systemctl restart dns-upstream.service")
    machine.wait_until_succeeds("jq -e '.mode == \"bootstrap-plaintext\"' /run/dns-upstream/state.json", timeout=60)
    machine.wait_until_succeeds("jq -e '.mode == \"bootstrap-plaintext\" and .budget_remaining > 0 and .budget_remaining < 1800' /run/dns-upstream/state.json", timeout=45)
    flap_pool = int(machine.succeed("jq -r .budget_remaining /run/dns-upstream/state.json"))
    assert 0 < flap_pool < 1800, flap_pool
    with subtest("expired leases remain billed after coordinator restart"):
        machine.succeed("systemctl stop dns-upstream.service; nft flush set inet lf_filter dns_plaintext4; python3 /etc/netsec-dns.py budget 15; systemctl start dns-upstream.service")
        machine.wait_until_succeeds("jq -e '.mode == \"bootstrap-plaintext\" and .budget_remaining <= 15 and .budget_remaining > 0' /run/dns-upstream/state.json", timeout=20)
        machine.succeed("systemctl stop dns-upstream.service")
        machine.sleep(17)
        machine.succeed("systemctl start dns-upstream.service")
        machine.wait_until_succeeds("jq -e '.mode == \"degraded-dot-only\" and .budget_remaining == 0 and .window_until == 0' /run/dns-upstream/state.json", timeout=30)
        machine.succeed("nft -j list set inet lf_filter dns_plaintext4 | jq -e '[.nftables[].set.elem // [] | length] | all(. == 0)'")
    machine.succeed("rm /run/systemd/system/dns-upstream.service.d/dnssec-test.conf; systemctl daemon-reload; systemctl stop dns-upstream.service")
    # A slow/unreachable local validator is unknown, not a signature verdict. It
    # must revoke old grants without locking the host out of DNS.
    machine.succeed("rm -f /run/dns-upstream/budgets/*; python3 /etc/netsec-dns.py lease 100.67.0.1 120; systemctl start dns-policy.service")
    machine.succeed("mkdir -p /run/systemd/system/dns-upstream.service.d; printf '[Service]\\nEnvironment=NETSEC_DOT_PRIME_ROUNDS=0\\nEnvironment=NETSEC_PROBE_TRANSPORT_TIMEOUT=0.5\\n' >/run/systemd/system/dns-upstream.service.d/probe-test.conf; systemctl daemon-reload")
    machine.succeed("nft add table inet netsec_probe_blackhole; nft 'add chain inet netsec_probe_blackhole input { type filter hook input priority -195; policy accept; }'; nft add rule inet netsec_probe_blackhole input ip daddr 127.0.0.1 udp dport 1055 drop; systemctl start dns-upstream.service")
    machine.wait_until_succeeds("jq -e '.dnssec_probe.local.detail == \"local-timeout\" and (.dnssec_status == \"indeterminate\" or .dnssec_status == \"unavailable\") and .mode == \"bootstrap-plaintext\" and .window_until > 0' /run/dns-upstream/state.json", timeout=60)
    machine.fail("nft get element inet lf_filter dns_plaintext4 '{ 100.67.0.1 }'")
    machine.succeed("nft delete table inet netsec_probe_blackhole; rm /run/systemd/system/dns-upstream.service.d/probe-test.conf; systemctl daemon-reload")
    machine.wait_until_succeeds("jq -e '.mode == \"dot\" and .dnssec_probe.detail == \"authenticated\"' /run/dns-upstream/state.json", timeout=60)
    machine.succeed("systemctl stop dns-upstream.service")
    # Actual resolved link configuration, with an authenticated-tailnet CLI
    # fixture. No public route or unrelated suffix may survive reconciliation.
    machine.succeed("ip link add tailscale0 type dummy; mkdir -p /run/netsec-tailnet; printf '%s' '{\"BackendState\":\"Running\",\"Self\":{\"UserID\":321},\"CurrentTailnet\":{\"StableID\":\"fixture-tailnet\",\"MagicDNSSuffix\":\"tailfixture.ts.net\",\"MagicDNSEnabled\":true}}' >/run/netsec-tailnet-status.json")
    machine.succeed("python3 /etc/netsec-resolved-policy.py /etc/netsec-tailnet.json; python3 /etc/netsec-resolved-policy.py /etc/netsec-tailnet.json --check")
    machine.succeed("resolvectl domain tailscale0 | grep -q tailfixture.ts.net; resolvectl default-route tailscale0 | grep -q no")
    machine.succeed("resolvectl domain tailscale0 '~.'")
    machine.fail("python3 /etc/netsec-resolved-policy.py /etc/netsec-tailnet.json --check")
    machine.succeed("python3 /etc/netsec-resolved-policy.py /etc/netsec-tailnet.json; printf '%s' '{\"BackendState\":\"Stopped\"}' >/run/netsec-tailnet-status.json; python3 /etc/netsec-resolved-policy.py /etc/netsec-tailnet.json; test ! -e /run/netsec-tailnet/domain")
    machine.fail("resolvectl domain tailscale0 | grep -q tailfixture.ts.net")
    machine.succeed("ip link del tailscale0")
    for transport in ("", "+tcp"):
        machine.succeed("systemctl reload dnsmasq.service")
        for label, rrtype, expected in (("public", "A", "203.0.113.42"),
                                        ("public6", "AAAA", "2001:db8::42"),
                                        ("mapped-public", "AAAA", "::ffff:203.0.113.42"),
                                        ("allowed", "A", "192.168.1.2")):
            value = machine.succeed(f"dig {transport} +time=2 +tries=1 +short @127.0.0.1 -p 1054 {label}.rebind.fixture.example {rrtype}").strip()
            assert ipaddress.ip_address(value) == ipaddress.ip_address(expected), (label, value)
        for label, rrtype in (("private", "A"), ("cgnat", "A"), ("loopback", "A"),
                              ("unspecified", "A"), ("linklocal", "A"), ("ula", "AAAA"),
                              ("loopback6", "AAAA"), ("unspecified6", "AAAA"),
                              ("linklocal6", "AAAA"), ("mapped", "AAAA"), ("mapped-cgnat", "AAAA")):
            value = machine.succeed(f"dig {transport} +time=3 +tries=2 +short @127.0.0.1 -p 1054 {label}.rebind.fixture.example {rrtype}").strip()
            assert not value, (label, value)
        value = machine.succeed(f"dig {transport} +time=2 +tries=1 +short @127.0.0.1 -p 1054 alias.rebind.fixture.example A").strip()
        assert "192.168.1.1" not in value, value
    for transport in ["", "+tcp"]:
        machine.succeed(f"dig {transport} +time=1 +tries=1 +short @127.0.0.1 -p 1055 fixture.test A | grep -qx 192.0.2.42")
        machine.succeed(f"setpriv --reuid=985 --clear-groups dig {transport} +time=1 +tries=1 +short @127.0.0.1 -p 1055 fixture.test A | grep -qx 192.0.2.42")
        machine.fail(f"setpriv --reuid=1000 --clear-groups dig {transport} +time=1 +tries=1 @127.0.0.1 -p 1055 fixture.test A")
        machine.succeed(f"setpriv --reuid=1000 --clear-groups dig {transport} +time=1 +tries=1 +short @203.0.113.10 fixture.test A | grep -qx 192.0.2.42")

    # A failed required pre-sleep hook cancels the transaction. ExecStopPost
    # still queues recovery; a failed revoke keeps retrying without regranting.
    machine.succeed("touch /run/fail-sleep-nft")
    machine.fail("systemctl start netsec-test-sleep-hold.service")
    machine.succeed("test -e /run/dns-policy/sleeping")
    machine.fail("systemctl is-active --quiet sleep.target")
    machine.wait_until_succeeds("systemctl show -p NRestarts --value dns-policy-resume.service | grep -Eq '^[1-9][0-9]*$'")
    machine.succeed("test -e /run/dns-policy/sleeping")
    machine.succeed("rm /run/fail-sleep-nft")
    machine.wait_until_succeeds("test ! -e /run/dns-policy/sleeping")
    machine.wait_until_succeeds("test ! -e /run/netsec/alerts/dns-policy-sleep.service.json; test ! -e /run/netsec/alerts/dns-policy-resume.service.json")
    machine.succeed("systemctl start netsec-test-sleep-hold.service")
    machine.succeed("test -e /run/dns-policy/sleeping; systemctl start dns-policy.service; test $(jq -r .status /run/dns-policy/state.json) = suspended")
    machine.succeed("systemctl stop netsec-test-sleep-hold.service")
    machine.wait_until_succeeds("test ! -e /run/dns-policy/sleeping")
    machine.succeed("ip netns exec outside sh -c 'python3 -m http.server 8080 --bind 0.0.0.0 >/tmp/outside-http.log 2>&1 &'")
    machine.wait_until_succeeds("curl --noproxy '*' -fsS --connect-timeout 1 http://203.0.113.10:8080 >/dev/null")
    # A must reach a literal-IP HTTP portal without a proxy node or DNS verdict.
    machine.succeed("ip -n outside addr add 192.168.1.1/32 dev peer0; ip route add 192.168.1.1/32 via 100.67.0.1 dev ens1")
    machine.succeed("systemd-run --unit=netsec-portal-http ip netns exec outside /run/current-system/sw/bin/python3 -m http.server 80 --bind 0.0.0.0")
    machine.wait_until_succeeds("ip netns exec outside ss -Hltn 'sport = :80' | grep -q .", timeout=10)
    machine.succeed("curl --noproxy '*' -fsS --max-time 3 http://192.168.1.1/ >/dev/null")
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = direct && test $(jq -r .mode /run/gost-relay/state.json) = direct")
    machine.succeed("setpriv --reuid=1000 --clear-groups curl --noproxy= -x http://127.0.0.1:33332 -fsS --max-time 3 http://192.168.1.1/ >/dev/null")
    machine.succeed("ip link add virbr0 type bridge; ip addr add 192.168.122.1/24 dev virbr0; ip link set virbr0 up")
    machine.succeed("ip netns add guest; ip link add guest-host type veth peer name guest0; ip link set guest-host master virbr0; ip link set guest-host up; ip link set guest0 netns guest")
    machine.succeed("ip -n guest link set guest0 up; ip -n guest link set lo up")
    machine.succeed("systemd-run --unit=guest-dhcp-fixture /run/current-system/sw/bin/dnsmasq --keep-in-foreground --conf-file=/dev/null --pid-file=/run/guest-fixture.pid --bind-dynamic --interface=virbr0 --except-interface=lo --listen-address=192.168.122.1 --no-resolv --no-hosts --dhcp-range=192.168.122.10,192.168.122.20,1h --address=/fixture.test/192.0.2.10")
    machine.wait_until_succeeds("ss -uln | grep -q 192.168.122.1:53")
    machine.succeed("ip netns exec guest dhcpcd -B -1 -4 -t 10 --config /etc/guest-dhcpcd.conf guest0")
    machine.succeed("ip -n guest -4 addr show dev guest0 | grep -q 192.168.122.")
    machine.succeed("ip netns exec guest dig +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    machine.succeed("ip netns exec guest dig +tcp +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    machine.fail("ip netns exec guest curl --noproxy '*' -fsS --max-time 2 http://192.168.122.1:8080/")
    machine.succeed("systemd-run --unit=netsec-host-echo python3 /etc/netsec-guest-services.py server; systemd-run --unit=netsec-peer-echo ip netns exec outside /run/current-system/sw/bin/python3 /etc/netsec-guest-services.py server")
    machine.wait_until_succeeds("ss -ltn | grep -q ':18081 '", timeout=10)
    machine.wait_until_succeeds("ip netns exec outside ss -ltn | grep -q ':18081 '", timeout=10)
    machine.succeed("systemd-run --unit=netsec-guest-host ip netns exec guest /run/current-system/sw/bin/python3 /etc/netsec-guest-services.py client 192.168.122.1 guest-host; systemd-run --unit=netsec-guest-private ip netns exec guest /run/current-system/sw/bin/python3 /etc/netsec-guest-services.py client 100.67.0.1 guest-private")
    machine.wait_until_succeeds("test -e /tmp/guest-host.ready -a -e /tmp/guest-private.ready", timeout=15)
    machine.succeed("nft -f /etc/netsec-private-rules.nft; touch /tmp/guest-host.next /tmp/guest-private.next")
    machine.wait_until_succeeds("grep -qx blocked /tmp/guest-host.result && grep -qx blocked /tmp/guest-private.result", timeout=10)
    machine.succeed("ip netns exec guest curl --noproxy '*' -fsS --max-time 2 http://100.67.0.1:8080/ >/dev/null")
    machine.fail("ip netns exec guest curl --noproxy '*' -fsS --max-time 2 http://100.67.0.1:18081/")
    machine.succeed("ip netns exec guest dig +short +time=1 +tries=1 @192.168.122.1 fixture.test A | grep -qx 192.0.2.10; /etc/netsec-mode-script --reload")
    machine.succeed("ip -n guest addr flush dev guest0; ip -n guest addr add 192.168.122.2/24 dev guest0; ip -n guest route replace default via 192.168.122.1")

    # A DNS permission expires even while its controller is stopped. Both the
    # socket UID and the private destination are real kernel facts in this VM.
    machine.succeed("ip netns exec outside sh -c 'python3 /etc/netsec-dns.py server 53 --dns-answer 192.0.2.99 >/tmp/dns-peer.log 2>&1 &'")
    machine.wait_until_succeeds("ip netns exec outside ss -uln | grep -q ':53 '")
    machine.fail("python3 /etc/netsec-dns.py query 100.67.0.1 --uid 985")
    # Allow for service activation on loaded runners, then observe expiry
    # instead of assuming the grant itself finishes within three seconds.
    machine.succeed("python3 /etc/netsec-dns.py lease 100.67.0.1 15; systemctl start dns-policy.service")
    machine.succeed("python3 /etc/netsec-dns.py query 100.67.0.1 --uid 985")
    machine.wait_until_fails("python3 /etc/netsec-dns.py query 100.67.0.1 --uid 985", timeout=30)
    machine.succeed("python3 /etc/netsec-dns.py lease 100.67.0.1 120; systemctl start dns-policy.service")

    # Wi-Fi is an uplink, including for global v4/v6 replies. A marked fixture
    # models the core's transport without depending on an internet node. The v6
    # prefix must not overlap the test driver's own vlan network (2001:db8:1::/64).
    machine.succeed("ip link add wlo1 type veth peer name wifi-peer; ip link set wifi-peer netns outside; ip link set wlo1 up")
    machine.succeed("ip addr add 198.51.100.2/24 dev wlo1; ip -6 addr add 2001:db8:dead::2/64 dev wlo1 nodad")
    machine.succeed("ip -n outside link set wifi-peer up; ip -n outside addr add 198.51.100.1/24 dev wifi-peer; ip -n outside -6 addr add 2001:db8:dead::1/64 dev wifi-peer nodad")
    machine.succeed("ip route replace 192.168.1.1/32 via 198.51.100.1 dev wlo1")
    machine.succeed("setpriv --reuid=1000 --clear-groups curl --noproxy= -x http://127.0.0.1:33332 -fsS --max-time 3 http://192.168.1.1/ >/dev/null")
    machine.succeed("ip route replace 192.168.1.1/32 via 100.67.0.1 dev ens1")
    machine.succeed("ip addr add 10.1.2.2/24 dev wlo1; ip -n outside addr add 10.1.2.53/24 dev wifi-peer")
    machine.wait_for_unit("dns-private-split.service")
    machine.succeed("python3 /etc/netsec-split-test.py")
    machine.succeed("ip netns exec outside sh -c 'python3 /etc/netsec-dns.py server 15353 >/tmp/wifi-peer.log 2>&1 &'")
    machine.wait_until_succeeds("python3 /etc/netsec-dns.py query 198.51.100.1 15353 --mark 6666")
    machine.succeed("python3 /etc/netsec-dns.py query 2001:db8:dead::1 15353 --mark 6666")
    machine.wait_until_succeeds("ip netns exec guest curl --noproxy '*' -fsS --connect-timeout 1 http://203.0.113.10:8080 >/dev/null")
    machine.succeed("nft -f /etc/netsec-mode-b.nft")
    machine.succeed("python3 /etc/netsec-ntp.py 61")
    machine.fail("python3 /etc/netsec-ntp.py 1000")
    machine.succeed("ip netns exec guest dig +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    machine.succeed("ip netns exec guest dig +tcp +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    machine.fail("python3 /etc/netsec-dns.py query 100.67.0.1 --uid 985")
    machine.succeed("python3 /etc/netsec-dns.py query 198.51.100.1 15353 --mark 6666")
    machine.succeed("python3 /etc/netsec-dns.py query 2001:db8:dead::1 15353 --mark 6666")
    machine.succeed("systemd-run --unit=netsec-tproxy /run/current-system/sw/bin/python3 /etc/netsec-tproxy.py server")
    machine.wait_until_succeeds("ip netns exec guest curl --noproxy '*' -fsS --connect-timeout 1 http://203.0.113.10:8080 | grep -qx OK")
    machine.succeed("systemd-run --unit=netsec-guest ip netns exec guest /run/current-system/sw/bin/python3 /etc/netsec-tproxy.py client")
    machine.wait_until_succeeds("test -e /tmp/guest-ready")
    machine.succeed("nft -f /etc/netsec-mode-c.nft")
    machine.fail("python3 /etc/netsec-ntp.py 61")
    machine.succeed("ip netns exec guest dig +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    # TCP DNS replies come from the accepted socket, whose sk_uid is the
    # dropped dnsmasq uid: the reply rules must not be uid-scoped.
    machine.succeed("ip netns exec guest dig +tcp +time=1 +tries=1 @192.168.122.1 fixture.test A +short | grep -qx 192.0.2.10")
    machine.succeed("python3 /etc/netsec-dns.py query 2001:db8:dead::1 15353 --mark 6666")
    machine.succeed("touch /tmp/guest-next")
    machine.wait_until_succeeds("grep -qx blocked /tmp/guest-result")
    machine.fail("ip netns exec guest curl --noproxy '*' -fsS --connect-timeout 1 http://203.0.113.10:8080 >/dev/null")
    machine.succeed("ip netns exec guest curl --noproxy '*' -fsS --connect-timeout 1 http://100.67.0.1:8080 >/dev/null")
    machine.fail("su -s /bin/sh lfour -c \"curl --noproxy '*' -fsS --connect-timeout 1 http://203.0.113.10:8080\"")
    machine.fail("su -s /bin/sh lfour -c \"curl --noproxy '*' -fsS --connect-timeout 1 http://127.0.0.1:7897\"")
    machine.fail("setpriv --reuid=1000 --clear-groups curl --noproxy= -x http://127.0.0.1:33332 -fsS --max-time 2 http://192.168.1.1/")
    machine.succeed("echo proxy >/run/proxy-mode/intent; /etc/netsec-mode-script --reload; systemctl unmask --runtime proxy-mode.service; systemctl start proxy-mode.service nftables-verify-pending.path nftables-verify.timer")
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = blocked")
    machine.wait_until_succeeds("test $(jq -r .result /run/netsec/state.json) = ok && test $(jq -r .version /run/netsec/state.json) = $(jq -r .policy_version /run/proxy-mode/state.json)", timeout=90)
    # A commit and a second request during liveness checks must leave a rerun,
    # rather than being swallowed by an already-running oneshot service.
    machine.succeed("systemctl stop unbound.service; touch /run/netsec/requests/request.first")
    machine.wait_until_succeeds("pid=$(systemctl show -p MainPID --value nftables-verify.service); test \"$pid\" -gt 0 && pgrep -x -P \"$pid\" sleep", timeout=20)
    machine.succeed("touch /run/netsec/requests/request.second; /etc/netsec-mode-script --reload; systemctl start unbound.service")
    machine.wait_until_succeeds("test -z \"$(ls -A /run/netsec/requests)\"", timeout=90)
    machine.succeed("test $(jq -r .version /run/netsec/state.json) = $(jq -r .version /run/proxy-mode/state.json)")
    # Exercise core TUN/DNS and SOCKS behavior in isolated namespaces.
    for family in ("ipv4", "dual"):
        machine.succeed(f"ip netns add core-{family}")
        machine.succeed(f"NETSEC_CORE_PATH=${pkgs.lib.makeBinPath [ pkgs.iproute2 pkgs.nftables ]} ip netns exec core-{family} python3 /etc/netsec-core.py ${core}/bin/mihomo {family}")
        machine.succeed(f"ip netns delete core-{family}")

    # Real managed core, real supervisor and real listeners on the same stack.
    # Its SOCKS node and all destinations live in the outside namespace.
    machine.succeed("systemctl stop mihomo.service netsec-tproxy.service; python3 /etc/netsec-integration.py prepare")
    machine.succeed("ip route replace default via 100.67.0.1 dev ens1 metric 1")
    # Model remote public hosts, reached through defaults rather than connected
    # or explicit main-table routes (sing-tun intentionally preserves those).
    machine.succeed("ip route del 203.0.113.10/32; ip -n outside -6 addr add 2001:db8:ffff::10/128 dev wifi-peer nodad; ip -6 route replace default via 2001:db8:dead::1 dev wlo1 metric 1")
    machine.succeed("ip netns exec outside sh -c '${dnsPython}/bin/python3 /etc/netsec-dns.py server 15354 --dns-answer 203.0.113.10 --rebind --tailnet-record-label public >/tmp/integration-dns.log 2>&1 &'")
    machine.succeed("ip netns exec outside ss -ltn | grep -q ':80 '")
    machine.succeed("ip netns exec outside sh -c 'python3 /etc/netsec-integration.py http6 >/tmp/integration-http6.log 2>&1 &'")
    machine.wait_until_succeeds("ip netns exec outside curl --noproxy '*' -fsS http://[2001:db8:dead::1]:8080/ >/dev/null")
    machine.succeed("ip netns exec outside sh -c '${core}/bin/mihomo -d /run/netsec-node -f /run/netsec-node.json >/tmp/netsec-node.log 2>&1 &'")
    machine.wait_until_succeeds("ip netns exec outside ss -ltn | grep -q ':18080 '")
    machine.succeed("systemctl start mihomo.service dns-upstream.service")
    wait_proxy()
    # Tailscale's bypass routes precede Mihomo's rules. With the real TUN and
    # auto-redirect installed, transport SO_MARK must survive to our exact
    # socket+packet exception instead of being rewritten or proxied.
    machine.succeed("ip rule add pref 5210 fwmark 0x80000/0xff0000 lookup main; ip -6 rule add pref 5210 fwmark 0x80000/0xff0000 lookup main")
    # Reply from the destination IP, not a wildcard socket's primary address;
    # otherwise the input firewall correctly treats it as a different flow.
    machine.succeed("systemd-run --unit=netsec-tail-peer ip netns exec outside ${pkgs.python3}/bin/python3 /etc/netsec-tail.py server")
    machine.wait_until_succeeds("ip netns exec outside ss -uln | grep -q ':42424 '")
    def tail_transport_packets():
        # The core now checks socket mark too; select the Tailscale contract,
        # not the first socket expression or the core's non-counter accept.
        rules = [line for line in machine.succeed("nft list chain inet lf_filter proxymode_drops").splitlines() if "socket mark 0x00080000" in line]
        assert len(rules) == 1, rules
        rule = rules[0]
        return int(rule.split("counter packets ")[1].split()[0])
    before_tail = tail_transport_packets()
    try:
        for address in ("203.0.113.10", "2001:db8:ffff::10"):
            machine.succeed(f"ip netns exec outside python3 /etc/netsec-tail.py client {address} 42424")
            machine.succeed(f"python3 /etc/netsec-tail.py client {address} 42424 --mark 524288")
    except Exception:
        print(machine.execute("ip rule show; ip -6 rule show; ip route get 203.0.113.10 mark 0x80000; nft list chain inet lf_filter proxymode_drops; ip netns exec outside ss -uln"))
        raise
    assert tail_transport_packets() >= before_tail + 2, "Tailscale UDP did not traverse its direct transport exception with the real core"
    # A core started without proxy intent must never reach Mode B (A1/A2).
    machine.succeed("rm -f /run/proxy-mode/intent")
    machine.wait_until_succeeds("/etc/netsec-mode-script --reload", timeout=60)
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = blocked && grep -qx unauthorized-core /run/proxy-mode/reason", timeout=45)
    machine.succeed("echo proxy >/run/proxy-mode/intent")
    machine.wait_until_succeeds("/etc/netsec-mode-script --reload", timeout=60)
    wait_proxy()

    # The launcher is the only root path to the core: it refuses a non-root
    # caller and a root caller without proxy intent before touching the config.
    launcher = machine.succeed("cat /etc/netsec-launcher").strip()
    machine.fail(f"setpriv --reuid=1000 --clear-groups {launcher} -d /tmp -f /tmp/x -ext-ctl-unix /tmp/x.sock")
    machine.succeed("echo direct >/run/proxy-mode/intent")
    machine.fail(f"{launcher} -d /tmp -f /tmp/x -ext-ctl-unix /tmp/x.sock")
    machine.succeed("echo proxy >/run/proxy-mode/intent")
    machine.wait_until_succeeds("/etc/netsec-mode-script --reload", timeout=60)
    wait_proxy()

    # Actual launcher/helper credentials are covered by proxy-control-vm;
    # this broad packet suite deliberately retains its injectable root core.
    # Control-plane policy: reads and proxy selection pass; desktop control writes
    # are discarded by the core itself while configuration replacement and core
    # lifecycle mutations stay forbidden.
    def api(method, path, body=None):
        cmd = ("curl --noproxy '*' --unix-socket /run/mihomo-core/core/mihomo.sock "
               "-s -o /dev/null -w '%{http_code}' -X " + method)
        if body is not None:
            cmd += " -H 'Content-Type: application/json' -d '" + body + "'"
        return machine.succeed(cmd + " http://localhost" + path).strip()

    assert api("GET", "/configs") == "200"
    assert api("PUT", "/configs", '{}') == "204"
    assert api("POST", "/restart") == "403"
    assert api("POST", "/upgrade") == "403"
    assert api("PUT", "/providers/rules/Fixture") == "403"
    assert api("PATCH", "/rules/disable", '{"0":true}') == "403"
    for mode in ("rule", "global", "direct", "none"):
        assert api("PATCH", "/configs", '{"mode":"' + mode + '"}') == "204"
    for value in ("true", "false"):
        assert api("PATCH", "/configs", '{"tun":{"enable":' + value + '}}') == "204"

    machine.succeed("/etc/netsec-tun-check")
    # SO_BINDTODEVICE must survive transparent TCP DNAT. Redirecting these
    # sockets to loopback used to send 127/8 into the TUN and cause martians.
    martians_before = machine.succeed("journalctl -k --no-pager | grep 'martian destination' | grep -c Mihomo || true").strip()
    for family, address in ((4, "203.0.113.10"), (6, "[2001:db8:ffff::10]")):
        machine.succeed(f"setpriv --reuid=1000 --clear-groups curl -{family} --interface if!Mihomo --noproxy '*' -fsS --max-time 5 http://{address}:8080/ >/dev/null")
    assert machine.succeed("journalctl -k --no-pager | grep 'martian destination' | grep -c Mihomo || true").strip() == martians_before
    machine.succeed("test $(cat /proc/sys/net/ipv4/conf/all/route_localnet) = 0; test $(cat /proc/sys/net/ipv4/conf/Mihomo/route_localnet) = 0")
    for address in ("203.0.113.10", "[2001:db8:ffff::10]"):
        machine.succeed(f"setpriv --reuid=1000 --clear-groups curl --noproxy '*' -fsS --max-time 5 http://{address}:8080/ >/dev/null")
    for address in ("203.0.113.10", "2001:db8:ffff::10"):
        machine.succeed(f"python3 /etc/netsec-dns.py query {address} 15353 --uid 1000")
    machine.succeed("python3 /etc/netsec-integration.py check-node-log")
    machine.succeed("python3 /etc/netsec-integration.py connect-test")
    with subtest("Rules B uses the same private lease at the core DNS inlet"):
        machine.succeed("systemctl stop dns-upstream.service")
        try:
            machine.succeed("python3 /etc/netsec-split-test.py --core")
        finally:
            machine.succeed("systemctl start dns-upstream.service")
    with subtest("only the authenticated suffix reaches MagicDNS from resolved and the core"):
        machine.wait_until_succeeds("jq -e '.mode == \"proxy\"' /run/dns-upstream/state.json")
        machine.succeed("ip netns add magic-outside; ip link add tailscale0 type veth peer name magic-peer; "
                        "ip link set magic-peer netns magic-outside; "
                        "ip addr add 100.100.100.101/24 dev tailscale0; ip link set tailscale0 up; "
                        "ip -n magic-outside addr add 100.100.100.100/24 dev magic-peer; ip -n magic-outside link set magic-peer up")
        machine.succeed("systemd-run --unit=netsec-magic-peer ip netns exec magic-outside ${dnsPython}/bin/python3 "
                        "/etc/netsec-dns.py server 53 --listen-address 100.100.100.100 "
                        "--dns-answer 100.100.100.117 --tailnet-record-label magic")
        machine.wait_until_succeeds("ip netns exec magic-outside ss -uln | grep -q '100.100.100.100:53 '", timeout=20)

        def tailnet_status(suffix):
            status = {"BackendState": "Stopped"}
            observed = "test ! -e /run/netsec-tailnet/domain"
            if suffix:
                status = {"BackendState": "Running", "Self": {"UserID": 321}, "CurrentTailnet": {
                    "StableID": suffix, "MagicDNSEnabled": True, "MagicDNSSuffix": suffix,
                }}
                observed = f"jq -r .suffix /run/netsec-tailnet/domain | grep -Fxq {shlex.quote(suffix)}"
            machine.succeed(f"printf '%s' {shlex.quote(json.dumps(status))} >/run/netsec-tailnet-status.new; "
                            "mv /run/netsec-tailnet-status.new /run/netsec-tailnet-status.json")
            machine.wait_until_succeeds(
                f"systemctl start dns-resolved-policy.service && {observed}", timeout=35,
            )

        def check_magic(name, address, port):
            for kind, answer in (("A", "100.100.100.117"), ("AAAA", "fd7a:115c:a1e0::117"),
                                 ("HTTPS", "magic.fixture.example."), ("TXT", '"magic"')):
                result = machine.succeed(f"dig +time=3 +tries=1 +short @{address} -p {port} {name} {kind}")
                assert answer in result, (address, name, kind, result)
                machine.wait_until_succeeds(f"journalctl -u netsec-magic-peer -o cat | grep -Fx 'magic {name}. {kind}'", timeout=10)

        def check_public(name, address, port):
            for kind, answer in (("A", "198.18."), ("HTTPS", "public.fixture.example."), ("TXT", '"public"')):
                result = machine.succeed(f"dig +time=3 +tries=1 +short @{address} -p {port} {name} {kind}")
                assert answer in result, (address, name, kind, result)
            machine.succeed(f"dig +time=3 +tries=1 @{address} -p {port} {name} AAAA | grep -q 'status: NOERROR'")
            machine.fail(f"journalctl -u netsec-magic-peer -o cat | grep -F 'magic {name}. '")
            for kind in ("HTTPS", "TXT"):
                machine.succeed(f"grep -Fx 'public {name}. {kind}' /tmp/integration-dns.log")

        def check_private(name, address, port):
            for kind in ("A", "AAAA", "HTTPS", "TXT"):
                result = machine.succeed(f"dig +time=3 +tries=1 @{address} -p {port} {name} {kind}")
                assert "status: NXDOMAIN" in result, (address, name, kind, result)
            machine.fail(f"grep -F 'public {name}. ' /tmp/integration-dns.log")
            machine.fail(f"journalctl -u netsec-magic-peer -o cat | grep -F 'magic {name}. '")

        core_dns = ("127.0.0.1", 1053)
        system_dns = ("127.0.0.53", 53)
        tailnet_status("tailfixture.ts.net")
        # The public forwarder can publish a fresh B observation while the
        # conditional resolver's job is still waiting.
        machine.succeed("touch /run/netsec-tailnet/hold-reconcile")
        try:
            machine.wait_until_succeeds("systemctl start --no-block dns-resolved-policy.service && "
                                        "test -e /run/netsec-tailnet/reconcile-waiting", timeout=12)
            previous_dns = machine.succeed("jq -r .monotonic_seconds /run/dns-upstream/state.json").strip()
            machine.wait_until_succeeds(
                "systemctl kill -s WINCH --kill-whom=main dns-upstream.service && "
                f"jq -e --argjson before {previous_dns} "
                "'.mode == \"proxy\" and .monotonic_seconds > $before' /run/dns-upstream/state.json && "
                "systemctl show -p SubState --value dns-resolved-policy.service | grep -qx start-pre",
                timeout=12,
            )
        finally:
            machine.succeed("rm -f /run/netsec-tailnet/hold-reconcile /run/netsec-tailnet/reconcile-waiting")
        check_magic("core.tailfixture.ts.net", *core_dns)
        check_magic("system.tailfixture.ts.net", *system_dns)
        check_public("core.other.ts.net", *core_dns)
        check_public("system.other.ts.net", *system_dns)
        check_public("sibling.nottailfixture.ts.net", *core_dns)
        machine.succeed("printf 'unreadable status' >/run/netsec-tailnet-status.json; systemctl start dns-resolved-policy.service")
        check_magic("status-miss.tailfixture.ts.net", *core_dns)
        check_magic("status-system.tailfixture.ts.net", *system_dns)
        # Simulate a suspend or a missed polling window without waiting for
        # every real lease interval. Core expiry takes effect before polling.
        machine.succeed("jq '.until = 0' /run/netsec-tailnet/domain >/run/netsec-tailnet/expired; mv /run/netsec-tailnet/expired /run/netsec-tailnet/domain")
        check_private("deadline.tailfixture.ts.net", *core_dns)
        machine.wait_until_succeeds("systemctl start dns-resolved-policy.service && test ! -e /run/netsec-tailnet/domain")
        check_private("deadline-system.tailfixture.ts.net", *system_dns)
        check_public("deadline-public.somepublic.ts.net", *system_dns)
        tailnet_status("tailfixture.ts.net")
        tailnet_status("other.ts.net")
        check_private("rotated.tailfixture.ts.net", *core_dns)
        check_private("rotated-system.tailfixture.ts.net", *system_dns)
        check_magic("core.other.ts.net", *core_dns)
        check_magic("system.other.ts.net", *system_dns)
        tailnet_status(None)
        check_private("logout.other.ts.net", *core_dns)
        check_private("logout-system.other.ts.net", *system_dns)
        tailnet_status("tailfixture.ts.net")
        machine.succeed("systemctl stop netsec-magic-peer; ip link del tailscale0; ip netns del magic-outside")
        machine.wait_until_succeeds(
            "systemctl start dns-resolved-policy.service && test ! -e /run/netsec-tailnet/domain", timeout=35,
        )
        check_private("link-gone.tailfixture.ts.net", *core_dns)
        check_private("link-gone-system.tailfixture.ts.net", *system_dns)
        check_public("link-gone-public.somepublic.ts.net", *core_dns)
    for name in ("private.core.fixture.example", "mixed.core.fixture.example"):
        machine.fail(f"setpriv --reuid=1000 --clear-groups curl --noproxy \"\" --socks5-hostname 127.0.0.1:7897 -fsS --max-time 3 http://{name}:8080/")
        fake = machine.succeed(f"dig +short @127.0.0.1 -p 1053 {name} A").strip()
        assert ipaddress.ip_address(fake) in ipaddress.ip_network("198.18.0.0/16"), fake
        machine.fail(f"setpriv --reuid=1000 --clear-groups curl --noproxy '*' -fsS --max-time 3 http://{fake}:8080/")
    machine.succeed("curl --noproxy \"\" --socks5-hostname 127.0.0.1:7897 -fsS --max-time 5 http://allowed.home.arpa:8080/ >/dev/null; python3 /etc/netsec-integration.py guarded-udp")
    # Core-mode writes are discarded; the managed core stays in rule mode.
    socket = "/run/user/1000/mihomo/controller.sock"
    machine.succeed(f"curl --noproxy '*' -fsS --unix-socket {socket} -X PATCH -H 'Content-Type: application/json' -d '{{\"mode\":\"global\"}}' http://localhost/configs")
    machine.succeed(f"curl --noproxy '*' -fsS --unix-socket {socket} http://localhost/configs | jq -e '.mode == \"rule\"'")
    machine.fail("curl --noproxy \"\" --socks5-hostname 127.0.0.1:7897 -fsS --max-time 3 http://private.core.fixture.example:8080/")
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = proxy && test $(jq -r .ok /run/proxy-mode/health.json) = true", timeout=90)
    machine.succeed(f"curl --noproxy '*' -fsS --unix-socket {socket} -X PATCH -H 'Content-Type: application/json' -d '{{\"mode\":\"rule\"}}' http://localhost/configs")
    # Keep the original table/rules, but make a higher-priority rule win.
    machine.succeed("ip -6 rule add pref 100 lookup main")
    machine.fail("/etc/netsec-tun-check")
    machine.wait_until_succeeds("test $(jq -r .mode /run/proxy-mode/state.json) = blocked && grep -qx no-tun /run/proxy-mode/reason", timeout=45)
    machine.succeed("ip -6 rule show | grep -q 'lookup 2022' && ip -6 route show table 2022 | grep -q 'dev Mihomo'")
    machine.fail("python3 /etc/netsec-dns.py query 2001:db8:ffff::10 15353")
    machine.fail("python3 /etc/netsec-dns.py query 2001:db8:ffff::10 15353 --uid 1000")
    machine.fail("setpriv --reuid=1000 --clear-groups curl --noproxy '*' -fsS --max-time 2 http://[2001:db8:ffff::10]:8080/")
    for family, address in ((4, "203.0.113.10"), (6, "[2001:db8:ffff::10]")):
        machine.fail(f"setpriv --reuid=1000 --clear-groups curl -{family} --interface if!Mihomo --noproxy '*' -fsS --max-time 2 http://{address}:8080/")
    machine.succeed("ip -6 rule del pref 100 lookup main")
    wait_proxy()
    machine.wait_until_succeeds("test $(jq -r .result /run/netsec/state.json) = ok && test $(jq -r .version /run/netsec/state.json) = $(jq -r .policy_version /run/proxy-mode/state.json)", timeout=90)
    machine.succeed("jq -e '.boot_id and (.monotonic_seconds > 0)' /run/netsec/state.json")
    machine.succeed("python3 /etc/netsec-strict-core.py ${core}/bin/mihomo")
  '';
}
