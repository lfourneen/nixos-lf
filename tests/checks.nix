{ self, nixpkgs, system }:

let
      pkgs = nixpkgs.legacyPackages.${system};
      desktopUser = self.nixosConfigurations.lfour.config.my.machine.desktopUser;
      runtimeFixture = c: {
        inherit (c.my.proxy) managedCore;
        desktopIdentity = c.my.proxy.desktopIdentity // {
          guiData = "${c.my.proxy.desktopIdentity.home}/.local/share/mihomo-fixture";
        };
      };

      # One source tree for tests that resolve paths relative to their own
      # location. Secrets and the blocklist snapshot are already build inputs
      # of the flake.
      repoSource = pkgs.lib.fileset.toSource {
        root = ../.;
        fileset = pkgs.lib.fileset.unions [
          ../flake.nix ../flake.lock ../.sops.yaml
          ../home ../maintenance ../local-data ../overlays ../scripts ../system ../tests
        ];
      };

      compatibilityBrowser = (self.nixosConfigurations.lfour.extendModules {
        modules = [ ({ lib, ... }: {
          my.proxy.strictBrowser = lib.mkForce false;
          my.proxy.transparentApplications = lib.mkForce false;
        }) ];
      }).config.home-manager.users.${desktopUser}.programs.firefox.finalPackage;
      strictRuntime = runtimeFixture (self.nixosConfigurations.lfour.extendModules {
        modules = [ ({ lib, ... }: {
          my.proxy.subscriptionTrust = lib.mkForce "source";
          my.proxy.controlledSources = lib.mkForce false;
          my.proxy.runtimeRouting = lib.mkForce false;
          my.proxy.strictBrowser = lib.mkForce false;
          my.proxy.profileRefreshPolicy = lib.mkForce "strict";
          my.proxy.subscriptionAudit = lib.mkForce "warn";
          my.proxy.subscriptionAuditAllowedHosts = lib.mkForce { };
          my.proxy.localDnssec = lib.mkForce false;
        }) ];
      }).config;

      refreshRuntime = runtimeFixture (self.nixosConfigurations.lfour.extendModules {
        modules = [ ({ lib, ... }: {
          my.proxy.controlledSources = lib.mkForce false;
          my.proxy.runtimeRouting = lib.mkForce false;
          my.proxy.strictBrowser = lib.mkForce false;
          my.proxy.subscriptionTrust = lib.mkForce "source";
          my.proxy.profileRefreshPolicy = lib.mkForce "auto";
          my.proxy.localDnssec = lib.mkForce false;
          my.proxy.subscriptionAudit = lib.mkForce "enforce";
          my.proxy.subscriptionAuditServerCidrs = [ "100.67.0.1/32" ];
          my.proxy.subscriptionAuditAllowedHosts = lib.mkForce {
            "fallback.fixture.example" = [ "203.0.113.11" "203.0.113.10" ];
            "fallback6.fixture.example" = [ "203.0.113.11" "2001:db8:ffff::10" ];
            "fallback-mixed.fixture.example" = [ "203.0.113.10" "100.67.0.1" ];
          };
          my.proxy.subscriptionAuditProtectedRoutes = lib.mkForce {
            "node.fixture.example" = "proxy";
            "tun.fixture.example" = "direct";
          };
        }) ];
      }).config;

      managedRuntimeFor = runtimeRouting: runtimeFixture (self.nixosConfigurations.lfour.extendModules {
        modules = [ ({ lib, ... }: {
          my.proxy.runtimeRouting = lib.mkForce runtimeRouting;
          my.proxy.nodeProbeUrls = lib.mkForce [ "http://node.fixture.example:8080/" ];
          my.proxy.tunProbeName = lib.mkForce "tun.fixture.example";
          my.proxy.tunProbeNames = lib.mkForce [ "tun.fixture.example" "cp.cloudflare.com" ];
        }) ];
      }).config;

      strictDnsConfig = (self.nixosConfigurations.lfour.extendModules {
        modules = [ { my.proxy.dnsEncryption = "strict"; } ];
      }).config;

      uniformProxyConfig = (self.nixosConfigurations.lfour.extendModules {
        modules = [ ({ lib, ... }: { my.proxy.proxyOnly = true; my.proxy.runtimeRouting = lib.mkForce false; }) ];
      }).config;

      identityConfig = (self.nixosConfigurations.lfour.extendModules {
        modules = [ {
          my.hardening.wired.clonedMacAddress = "random";
          my.hardening.wifi.identities = {
            "11111111-1111-4111-8111-111111111111" = { mode = "stable"; };
            "22222222-2222-4222-8222-222222222222" = { mode = "stable"; };
            "33333333-3333-4333-8333-333333333333" = { mode = "random"; };
            "44444444-4444-4444-8444-444444444444" = { mode = "fixed"; address = "02:11:22:33:44:55"; };
            "55555555-5555-4555-8555-555555555555" = { mode = "permanent"; };
          };
        } ];
      }).config;

      guestConfig = (self.nixosConfigurations.lfour.extendModules {
        modules = [ {
          users.users.guestnet = { isNormalUser = true; uid = 1100; };
          my.hardening = {
            hotspot.enable = true;
            guestNetworks = {
              virbr0.trust = "trusted";
              waydroid0.sourceCidrs = [ "192.168.240.0/24" "fd42:240::/64" ];
            };
            socketGuestUsers = [ "guestnet" ];
            guestPrivateExceptions = [{ interface = "ap0"; cidr = "10.0.0.1/32"; tcpPorts = [ 443 ]; }];
            socketGuestPrivateExceptions = [{ user = "guestnet"; interface = "ens1"; cidr = "10.0.0.1/32"; tcpPorts = [ 443 ]; }];
          };
          my.proxy.transparentGuestInterfaces = [ "virbr0" ];
        } ];
      }).config;

    in
    {
      flatpak-proxy-sync = let
        c = self.nixosConfigurations.lfour.config;
      in assert pkgs.lib.any (pkgs.lib.hasInfix "sync-proxy-override.py")
        c.systemd.services.flatpak-managed-install.serviceConfig.ExecStartPre;
      pkgs.runCommand "flatpak-proxy-sync" {
        nativeBuildInputs = [ pkgs.flatpak pkgs.python3 ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${./system/test_flatpak_proxy.py} ${../system/programs/flatpak/sync-proxy-override.py}
        touch "$out"
      '';

      proxy-regressions = pkgs.runCommand "proxy-regressions" {
        nativeBuildInputs = [ (pkgs.python3.withPackages (p: [ p.dnspython ])) pkgs.bash pkgs.jq pkgs.util-linux ];
      } ''
        export NETWORK_SOURCES=${pkgs.lib.fileset.toSource {
          root = ../.;
          fileset = pkgs.lib.fileset.unions [
            ../system/config/network ../system/programs/mihomo/service/preflight.py
            ../home/config/mihomo/status.py
          ];
        }}
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${./network/unit/test_netsec.py}
        python3 ${./network/unit/test_private_split.py} ${../system/config/network/dns/private_split.py}
        touch "$out"
      '';

      hotspot-regressions = let
        c = self.nixosConfigurations.lfour.config;
        clients = "${../system/config/network/hotspot-clients.py}";
        # Running the Python tests alone would supply the missing script.
        retainsClients = name: let
          start = c.systemd.services.${name}.serviceConfig.ExecStart;
        in builtins.elem clients (builtins.attrNames (builtins.getContext start));
      in assert !c.my.hardening.hotspot.managed ||
        pkgs.lib.all retainsClients [ "hotspot-client-policy" "hotspot-client-control" ];
      pkgs.runCommand "hotspot-regressions" { nativeBuildInputs = [ pkgs.python3 ]; } ''
        python3 ${./network/unit/test_hotspot.py} \
          ${../system/config/network/hotspotctl.py} ${../system/config/network/hotspot-dhcp.py} \
          ${clients}
        touch "$out"
      '';

      proxy-upgrade-review = let
        review = builtins.fromJSON (builtins.readFile ../system/config/network/maintenance/sources.json);
        required = pkgs.lib.unique (pkgs.lib.concatMap (entry: entry.checks) (builtins.attrValues review.components));
      in assert pkgs.lib.all (name: builtins.hasAttr name self.checks.${system}) required;
      pkgs.runCommand "proxy-upgrade-review" { } ''
        test -e ${self.nixosConfigurations.lfour.config.my.proxy.upgradeCheck}
        ${pkgs.python3}/bin/python3 ${./network/maintenance/test_upgrades.py} \
          ${../system/config/network/maintenance/upgrades.py} ${../system/config/network/maintenance/sources.json}
        touch "$out"
      '';

      proxy-validation-tools = pkgs.runCommand "proxy-validation-tools" { } ''
        ${pkgs.python3}/bin/python3 ${./network/maintenance/test_network_tools.py} ${../.}
        touch "$out"
      '';

      proxy-rules = self.nixosConfigurations.lfour.config.my.proxy.expectedRules;
      network-policy-config = import ./network/policy-config.nix { inherit self pkgs; };
      network-identity-config = import ./network/identity/identity-config.nix {
        inherit pkgs identityConfig;
        config = self.nixosConfigurations.lfour.config;
        fixedConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ {
            my.hardening.wired.clonedMacAddress = "02:11:22:33:44:55";
            my.hardening.wired.persistDhcpIdentity = true;
          } ];
        }).config;
      };

      network-identity-vm = import ./network/identity/identity-vm.nix { inherit pkgs; };
      proxy-firewall-vm = import ./network/firewall/firewall-vm.nix { inherit pkgs; };
      proxy-strict-rules-vm = import ./network/firewall/strict-rules-vm.nix {
        inherit pkgs;
        config = self.nixosConfigurations.lfour.config;
      };
      proxy-dns-strict-rules = strictDnsConfig.my.proxy.expectedRules;

      proxy-dns-config = let
        dual = (self.nixosConfigurations.lfour.extendModules { modules = [ ({ lib, ... }: {
          my.machine.dotEndpoints = lib.mkForce [
            { address = "192.0.2.53"; authName = "dot.fixture.test"; }
            { address = "2001:db8::53"; authName = "other.fixture.test"; }
          ];
        }) ]; }).config;

        v6 = (self.nixosConfigurations.lfour.extendModules { modules = [ ({ lib, ... }: {
          my.machine.dotEndpoints = lib.mkForce [{ address = "2001:db8::53"; authName = "v6.fixture.test"; }];
        }) ]; }).config;

        httpOnly = (self.nixosConfigurations.lfour.extendModules { modules = [ ({ lib, ... }: {
          my.proxy.runtimeRouting = lib.mkForce false;
          my.proxy.transparentApplications = lib.mkForce false;
          my.proxy.localDnssec = lib.mkForce false;
          my.proxy.tunMode = lib.mkForce false;
          home-manager.users.${desktopUser}.my.firefox.networkPath = lib.mkForce "http-proxy";
        }) ]; }).config;

        variants = [ self.nixosConfigurations.lfour.config strictDnsConfig dual v6 httpOnly ];
        settings = pkgs.writeText "dns-endpoint-configs.json" (builtins.toJSON (map (c: {
          endpoints = c.my.machine.dotEndpoints;
          port = c.my.machine.ports.dot;
          zones = c.services.unbound.settings.forward-zone;
          script = c.systemd.services.dns-upstream.serviceConfig.ExecStart;
        }) variants));

      in
      pkgs.runCommand "dns-policy-config" { } ''
        ${pkgs.python3}/bin/python3 ${./network/dns/check_dns_endpoints.py} ${settings}
        ${pkgs.lib.concatMapStrings (c: "${pkgs.bash}/bin/bash -n ${c.systemd.services.dns-upstream.serviceConfig.ExecStart}\n") variants}
        ${pkgs.lib.concatMapStrings (c: "${pkgs.bash}/bin/bash -n ${c.systemd.services.nftables-verify.serviceConfig.ExecStart}\n") variants}
        ${pkgs.bash}/bin/bash -n ${../system/config/network/firewall/client_dns.sh}
        test -e ${dual.my.proxy.expectedRules}
        test -e ${v6.my.proxy.expectedRules}
        touch "$out"
      '';

      proxy-dns-startup-config = let
        host = self.nixosConfigurations.lfour.config;
        upstream = host.systemd.services.dns-upstream;
        dhcpcdHook = pkgs.writeText "dhcpcd.exit-hook" host.environment.etc."dhcpcd.exit-hook".text;
      in assert builtins.elem "dnsmasq.service" upstream.wants;
      assert builtins.elem "dnsmasq.service" upstream.after;
      assert builtins.elem "unbound.service" upstream.after;
      assert !(builtins.elem "dns-upstream.service" host.systemd.services.dnsmasq.after);
      assert builtins.elem "nftables.service" host.systemd.services.dnsmasq.after;
      assert builtins.elem "f /run/dns-upstream/servers.conf 0644 root root -" host.systemd.tmpfiles.rules;
      assert builtins.elem "f /run/dns-upstream/base-servers.conf 0644 root root -" host.systemd.tmpfiles.rules;
      pkgs.runCommand "dns-startup-config" { } ''
        ${pkgs.bash}/bin/bash -n ${upstream.serviceConfig.ExecStart}
        ${pkgs.bash}/bin/bash -n ${dhcpcdHook}
        export mirror="$TMPDIR/dhcpcd"
        mkdir "$mirror"
        cat > "$TMPDIR/systemctl" <<'EOF'
        #!${pkgs.runtimeShell}
        if [ "$*" = '--no-ask-password start --no-block proxy-net-wake.service' ]; then
          cat "$mirror/dns-$interface" > "$mirror/at-wake" 2>/dev/null || true
        fi
        EOF
        chmod +x "$TMPDIR/systemctl"
        sed -e "s|/run/dhcpcd/|$mirror/|g" \
          -e "s|${pkgs.systemd}/bin/systemctl|$TMPDIR/systemctl|g" ${dhcpcdHook} > hook
        event() {
          interface=ens1 reason="$1" new_domain_name_servers="$2" ${pkgs.bash}/bin/bash hook
        }
        for bind in BOUND RENEW REBIND REBOOT INFORM TIMEOUT STATIC; do
          event "$bind" '192.0.2.53 192.0.2.54'
          test "$(stat -c %a "$mirror/dns-ens1")" = 644
          test "$(cat "$mirror/at-wake")" = "domain_name_servers='192.0.2.53 192.0.2.54'"
        done
        event BOUND6 '2001:db8::53'
        event CARRIER ""
        test "$(cat "$mirror/dns-ens1")" = "domain_name_servers='192.0.2.53 192.0.2.54'"
        event RENEW '198.51.100.53'
        test "$(cat "$mirror/at-wake")" = "domain_name_servers='198.51.100.53'"
        event RENEW ""
        test ! -e "$mirror/dns-ens1"
        test ! -s "$mirror/at-wake"
        for drop in EXPIRE FAIL NAK NOCARRIER STOP RELEASE DEPARTED PREINIT; do
          event BOUND '192.0.2.53'
          event "$drop" ""
          test ! -e "$mirror/dns-ens1"
        done
        touch "$out"
      '';

      proxy-egress-config = self.nixosConfigurations.lfour.config.my.hardening.directEgress.configCheck;
      proxy-guest-config = let
        c = self.nixosConfigurations.lfour.config;
        account = c.users.users.hermes-containers;
        service = c.systemd.services.hermes-containers;
      in assert account.uid == c.my.machine.uids.hermesContainers;
      assert builtins.elem "hermes-containers" c.my.hardening.socketGuestUsers;
      assert account.extraGroups == [ "hermes-container-clients" ];
      assert pkgs.lib.sort builtins.lessThan c.users.groups.hermes-container-clients.members == [ "hermes" "hermes-containers" ];
      assert service.serviceConfig.User == "hermes-containers";
      assert builtins.elem "HTTP_PROXY" service.serviceConfig.UnsetEnvironment;
      assert builtins.elem "nftables.service" service.requires;
      assert builtins.elem "socket-guest-dns.service" service.requires;
      assert c.systemd.services.hermes-agent.environment.DOCKER_HOST == "unix:///run/hermes-containers/docker.sock";
      pkgs.runCommand "guest-policy-config" { } ''
        test -e ${self.nixosConfigurations.lfour.config.my.hardening.guestConfigCheck}
        test -e ${guestConfig.my.hardening.guestConfigCheck}
        ${pkgs.bash}/bin/bash -n ${guestConfig.systemd.user.services.docker.serviceConfig.ExecStart}
        touch "$out"
      '';

      proxy-guest-rules = guestConfig.my.proxy.expectedRules;

      tailscale-transport = self.nixosConfigurations.lfour.config.my.hardening.tailscale.transportCheck;

      proxy-tailscale-vm = import ./network/tailscale/tailscale-vm.nix {
        inherit pkgs;
        tailscale = self.nixosConfigurations.lfour.config.services.tailscale.package;
      };

      proxy-egress-vm = import ./network/tailscale/tailscale-vm.nix {
        inherit pkgs;
        tailscale = self.nixosConfigurations.lfour.config.services.tailscale.package;
        restricted = true;
      };

      proxy-egress-rules = (self.nixosConfigurations.lfour.extendModules {
        modules = [ {
          my.hardening.allowPrivateEgress = false;
          my.hardening.directEgress = {
            mode = "restricted";
            unboundDotInProxy = false;
            timeServerCidrs = [ "203.0.113.10/32" "2001:db8::10/128" ];
            exceptions = [
              { interface = "ens1"; cidr = "10.0.0.1/32"; uids = [ 1000 ]; tcpPorts = [ 443 ]; }
              { interface = "wlo1"; cidr = "ff02::fb/128"; uids = [ ]; udpPorts = [ 5353 ]; }
            ];
          };
        } ];
      }).config.my.proxy.expectedRules;

      waywallen-vm = import ./home/waywallen-vm.nix {
        inherit pkgs;
        inherit (self.inputs) home-manager;
      };

      browser-privacy = import ./home/firefox/firefox.nix {
        inherit pkgs;
        config = (self.nixosConfigurations.lfour.extendModules {
          modules = [ ({ lib, ... }: {
            my.proxy.transparentApplications = lib.mkForce false;
            home-manager.users.${desktopUser}.my.firefox.videoSiteCompat = false;
          }) ];
        }).config;
        compatConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ ({ lib, ... }: {
            my.proxy.transparentApplications = lib.mkForce false;
            home-manager.users.${self.nixosConfigurations.lfour.config.my.machine.desktopUser} = {
              my.firefox.videoSiteCompat = true;
            };
          }) ];
        }).config;
        windowsConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ ({ lib, ... }: {
            my.proxy.transparentApplications = lib.mkForce false;
            # Also exercise the supervisor's one-shot listener check.
            my.proxy.residentChecks = lib.mkForce false;
            home-manager.users.${desktopUser}.my.firefox = {
              videoSiteCompat = false;
              windowsUserAgentDomains = [ "windows-ua.invalid" ];
            };
          }) ];
        }).config;
      };

      browser-sandbox-vm = let
        fixtureConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ ({ lib, ... }: {
            my.proxy.transparentApplications = lib.mkForce false;
            # The VM simulates the controller without starting the proxy core.
            my.proxy.listenerCheck = lib.mkForce (pkgs.writeShellScript "fixture-firefox-listeners" ''
              [[ $# == 1 && $1 == core ]] || exit 1
              [[ -f /run/fixture-firefox-listeners-ready ]] || exit 2
            '');
          }) ];
        }).config;
        home = fixtureConfig.home-manager.users.${desktopUser};
        launcher = name: pkgs.lib.findFirst (pkg: pkgs.lib.getName pkg == "firefox-${name}")
          (throw "Missing firefox-${name} launcher") home.home.packages;
      in import ./home/firefox/firefox-sandbox-vm.nix {
        inherit pkgs;
        firefox = home.programs.firefox.finalPackage;
        identity = launcher "identity";
        portal = launcher "portal";
        inherit (fixtureConfig.my.proxy) routingPolicies;
        desktopIdentity = self.nixosConfigurations.lfour.config.my.proxy.desktopIdentity;
      };

      browser-ech-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        ech = {
          http-proxy = compatibilityBrowser;
          transparent = (self.nixosConfigurations.lfour.extendModules {
            modules = [ {
              home-manager.users.${desktopUser}.my.firefox = {
                networkPath = "transparent";
                dailyRequireProxy = false;
              };
            } ];
          }).config.home-manager.users.${desktopUser}.programs.firefox.finalPackage;
        };
      };

      browser-ech-uniform-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        uniformProxy = true;
        ech = {
          http-proxy = (self.nixosConfigurations.lfour.extendModules {
            modules = [ ({ lib, ... }: {
              my.proxy.proxyOnly = true;
              my.proxy.transparentApplications = lib.mkForce false;
              home-manager.users.${desktopUser}.my.firefox.dailyRequireProxy = false;
            }) ];
          }).config.home-manager.users.${desktopUser}.programs.firefox.finalPackage;
          transparent = (self.nixosConfigurations.lfour.extendModules {
            modules = [ {
              my.proxy.proxyOnly = true;
              home-manager.users.${desktopUser}.my.firefox = {
                networkPath = "transparent";
                dailyRequireProxy = false;
              };
            } ];
          }).config.home-manager.users.${desktopUser}.programs.firefox.finalPackage;
        };
      };

      proxy-profile = import ./network/proxy/profile.nix {
        inherit pkgs;
        config = self.nixosConfigurations.lfour.config;
        inherit uniformProxyConfig;

        restrictedConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ {
            my.hardening.allowPrivateEgress = false;
            my.hardening.directEgress = {
              mode = "restricted";
              timeServerCidrs = [ "203.0.113.10/32" ];
              timeServerNames = [ "ntp.fixture.example" ];
            };
          } ];
        }).config;

        privateProxyConfig = (self.nixosConfigurations.lfour.extendModules {
          modules = [ { my.hardening.allowPrivateEgress = false; } ];
        }).config;
      };

      proxy-network-vm = import ./network/integration/vm.nix {
        inherit pkgs;
        core = self.nixosConfigurations.lfour.config.my.proxy.managedCore;
      };

      proxy-refresh-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = refreshRuntime;
        refresh = true;
      };

      proxy-control-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
      };

      proxy-arp-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        arpProtection = true;
      };

      proxy-uniform-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        uniformProxy = true;
      };

      proxy-target-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        targetPolicy = true;
      };

      proxy-guest-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        guests = true;
      };

      proxy-hermes-containers-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        guests = true;
        hermesContainers = true;
      };

      proxy-core-netns-vm = import ./network/proxy/core-netns-vm.nix {
        inherit pkgs;
        core = self.nixosConfigurations.lfour.config.my.proxy.managedCore;
      };

      proxy-managed-netns-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor false;
        managedSources = true;
        sourceAuditAutoApproveIdentity = true;
      };

      proxy-routing = pkgs.runCommand "proxy-routing-transactions" {
        nativeBuildInputs = [ (pkgs.python3.withPackages (p: [ p.pyyaml ])) pkgs.iproute2 ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${./network/proxy/test_routing.py} ${repoSource}
        python3 ${./network/proxy/test_microvm.py} ${repoSource}
        python3 ${./network/proxy/chain_udp.py} ${pkgs.lib.getExe self.nixosConfigurations.lfour.config.my.proxy.managedCore}
        touch "$out"
      '';

      proxy-connmarks = let
        host = self.nixosConfigurations.lfour;
        p = host.config.my.proxy;
        registry = pkgs.writeText "firewall-marks.json" (builtins.toJSON p.firewallMarks);
        invalid = (host.extendModules {
          modules = [ { my.proxy.coreLinkConnmarkBit = 1; } ];
        }).config;
        flagAssertion = pkgs.lib.findFirst (a: pkgs.lib.hasPrefix "The core veth conntrack flag" a.message)
          null invalid.assertions;
      in assert flagAssertion != null && !flagAssertion.assertion;
      pkgs.runCommand "proxy-connmarks" { nativeBuildInputs = [ pkgs.python3 ]; } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${./network/proxy/test_connmarks.py} ${repoSource}/system/config/network \
          ${registry} ${p.expectedRules} ${p.routingSettings} ${p.coreNetworkPolicy}/namespace.nft \
          ${host.pkgs.nftables}/bin/nft ${host.pkgs.lklWithFirewall.lib}/lib/liblkl-hijack.so
        touch "$out"
      '';

      proxy-routing-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        sourceAuditAutoApproveIdentity = true;
      };

      proxy-routing-recovery-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        recoveryOnly = true;
      };

      proxy-routing-automatic-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        recoveryOnly = true;
        automaticRecovery = true;
      };

      proxy-microvm-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        chain = true;
      };

      proxy-single-egress-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        # This VM also runs the same one-node rotation as proxy-routing-vm.
        sourceAuditAutoApproveIdentity = true;
        egressBrowser = self.nixosConfigurations.lfour.config.home-manager.users.${desktopUser}.programs.firefox.finalPackage;
        evidenceIdentity = {
          source = builtins.hashString "sha256" (toString repoSource);
          lock = builtins.hashFile "sha256" ../flake.lock;
        };
      };

      proxy-ip-tunnel-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = managedRuntimeFor true;
        managedSources = true;
        assurance = true;
        routing = true;
        ipTunnelRelay = self.inputs.nixpkgs-unstable.legacyPackages.${system}.mihomo;
      };

      proxy-dns-strict-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        strictDns = true;
      };

      proxy-assurance-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        assurance = true;
      };

      proxy-egress-control-vm = import ./network/proxy/control-vm.nix {
        inherit pkgs;
        runtime = strictRuntime;
        restricted = true;
      };

      proxy-control = pkgs.runCommand "proxy-control-regressions" {
        nativeBuildInputs = [ pkgs.python3 pkgs.yq-go ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        export LF_TEST_YQ=${pkgs.yq-go}/bin/yq
        python3 ${./network/proxy/test_control.py} ${../system/programs/mihomo/service/mihomo-stage.py} \
          ${../system/config/network/proxy/health.py} ${../system/programs/mihomo/service/preflight.py}
        python3 ${./network/proxy/test_authorization.py} ${../system/config/network/proxy/authorization.py}
        python3 ${./network/proxy/test_desktop.py} ${./network/proxy/desktop.py}
        touch "$out"
      '';

      proxy-source-config = import ./network/proxy/source-config.nix {
        inherit pkgs;
        config = self.nixosConfigurations.lfour.config;
      };
      proxy-source = import ./network/proxy/source-check.nix { inherit pkgs; };
      proxy-webui = pkgs.runCommand "proxy-webui" {
        nativeBuildInputs = [ pkgs.python3 ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${../system/programs/mihomo/webui}/test_console.py -v
        touch "$out"
      '';
      proxy-isolation-vm = import ./network/proxy/isolation-vm.nix {
        inherit pkgs;
        core = self.nixosConfigurations.lfour.config.my.proxy.managedCore;
      };

      proxy-refresh = pkgs.runCommand "proxy-refresh-regressions" {
        nativeBuildInputs = [ (pkgs.python3.withPackages (python: [ python.pyyaml ])) ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${./network/proxy/test_audit.py} ${../system/programs/mihomo/service/subscription_audit.py}
        python3 ${./network/proxy/test_subscription_check.py} ${../system/config/network/diagnostics/subscription_check.py}
        python3 ${./network/unit/test_state_views.py} ${../system/config/network/proxy/state.py}
        python3 ${./home/mihomo/test_refresh_notify.py} ${../home/config/mihomo/refresh_notify.py}
        touch "$out"
      '';

      proxy-control-config = let
        c = self.nixosConfigurations.lfour.config;
        small = self.checks.${system}.proxy-control-vm.config.nodes.machine;
        uid = c.my.machine.uids.mihomoCore;
        observer = "mihomo-network-observer.service";
      in assert builtins.isInt uid && uid > 0 && c.users.users.mihomo-core.uid == uid;
      assert pkgs.lib.count (u: u.uid == uid) (pkgs.lib.attrValues c.users.users) == 1;
      assert small.users.users.mihomo-core.uid == uid;
      assert small.my.proxy.managedCore == strictRuntime.managedCore;
      assert c.my.proxy.managedCore.src == strictRuntime.managedCore.src;
      # Static fixtures run the TUN in the namespace. In managed routing
      # only the guest needs those network capabilities.
      assert small.systemd.services.mihomo.serviceConfig.CapabilityBoundingSet
        == c.systemd.services.mihomo.serviceConfig.CapabilityBoundingSet ++ [ "CAP_NET_ADMIN" "CAP_NET_RAW" ];
      assert !(c.systemd.services ? mihomo-dns-application || c.systemd.services ? mihomo-dns-infrastructure);
      assert c.systemd.services.mihomo-entry.serviceConfig.ExecStart == "${c.my.proxy.microvmLauncher} entry";
      assert c.systemd.services.mihomo.serviceConfig.NetworkNamespacePath == "/run/netns/lf-mihomo-core";
      assert small.systemd.services.mihomo.serviceConfig.NetworkNamespacePath
        == c.systemd.services.mihomo.serviceConfig.NetworkNamespacePath;
      assert c.systemd.services.mihomo-network-observer.serviceConfig.CapabilityBoundingSet == "";
      assert builtins.elem observer c.systemd.services.mihomo.wants;
      assert !(builtins.elem observer (c.systemd.services.mihomo.requires ++ c.systemd.services.mihomo.bindsTo));
      assert c.systemd.services.mihomo-core-loopback.serviceConfig.User != "mihomo-core";
      assert c.systemd.services.mihomo-core-loopback.serviceConfig.CapabilityBoundingSet == "";
      assert c.systemd.services.mihomo-core-localhost.serviceConfig.NetworkNamespacePath
        == c.systemd.services.mihomo.serviceConfig.NetworkNamespacePath;

      pkgs.runCommand "proxy-control-config" { nativeBuildInputs = [ pkgs.python3 ]; } ''
        python3 - ${c.my.proxy.listenerSettings} ${toString uid} ${c.my.proxy.coreNetworkSettings} <<'PY'
        import json
        import sys
        settings = json.load(open(sys.argv[1]))
        ports = {item['port'] for group in settings['groups'].values() for item in group if item['namespace']}
        assert ports and set(json.load(open(sys.argv[3]))['coreListenerPorts']) == ports
        for name in ('core', 'core-dns', 'core-mixed'):
            for listener in settings['groups'][name]:
                if listener['cgroup'] in ('/system.slice/mihomo-dns-application.service', '/system.slice/mihomo-dns-infrastructure.service'):
                    assert listener['uids'] == [${toString c.users.users.unbound.uid}], listener
                    assert listener['namespace'] is True, listener
                    continue
                assert listener['uids'] == [int(sys.argv[2])], listener
                assert listener['cgroup'] == '/system.slice/mihomo.service', listener
                assert listener['namespace'] is True, listener
        PY
        touch "$out"
      '';

      security-policy-config = let
        host = self.nixosConfigurations.lfour;
        c = host.config;
        ports = c.my.machine.ports;
        activation = c.system.activationScripts."hermes-agent-setup".text;
        policyAssertion = cfg: message:
          (pkgs.lib.findFirst (check: check.message == message) { assertion = false; } cfg.assertions).assertion;
        noSsh = "The desktop host does not provide OpenSSH.";
        noSshIngress = "The desktop host does not declare TCP/22 ingress.";
        withSsh = (host.extendModules { modules = [ { services.openssh.enable = true; } ]; }).config;
        withTailnetSsh = (host.extendModules {
          modules = [ { my.hardening.tailnetTcpPorts = [ "21-23" ]; } ];
        }).config;
        withGuestSsh = (host.extendModules {
          modules = [ { my.hardening.guestNetworks.${c.my.machine.vmBridge}.hostTcpPorts = [ 22 ]; } ];
        }).config;
      in
      assert policyAssertion c noSsh && policyAssertion c noSshIngress;
      assert !(policyAssertion withSsh noSsh);
      assert !(policyAssertion withTailnetSsh noSshIngress);
      assert !(policyAssertion withGuestSsh noSshIngress);
      assert c.services.usbguard.presentDevicePolicy == "allow";
      assert c.services.usbguard.insertedDevicePolicy == "apply-policy";
      assert c.services.usbguard.implicitPolicyTarget == "block";
      assert c.services.usbguard.IPCAllowedUsers == [ "root" ];
      assert c.services.usbguard.IPCAllowedGroups == [ "usbguard-admin" ];
      assert builtins.hasAttr "usbguard-admin" c.users.groups;
      assert builtins.hasAttr "adbusers" c.users.groups;
      assert !(builtins.elem "input" c.users.users.lfour.extraGroups);
      assert !(builtins.elem "tty" c.users.users.lfour.extraGroups);
      assert c.systemd.coredump.settings.Coredump.Storage == "none";
      assert c.systemd.coredump.settings.Coredump.ProcessSizeMax == "0";
      assert !(builtins.hasAttr "coredump-clean" c.systemd.services);
      assert c.virtualisation.libvirtd.qemu.runAsRoot == false;
      assert c.virtualisation.containerd.enable == true;
      assert c.systemd.services.hermes-agent.serviceConfig.Slice == "hermes.slice";
      assert !(c.systemd.services ? hermes-backend);
      assert c.services.hermes-agent.package.outPath == self.inputs.llm-agents.packages.${system}.hermes-agent.outPath;
      assert builtins.attrNames c.services.hermes-agent.settings.mcp_servers
        == [ "context7" "fetch" "nixos" "playwright" "time" ];
      assert c.systemd.services.hermes-containers.serviceConfig.Slice == "hermes.slice";
      assert c.services.comfyui.enable;
      assert c.systemd.services.comfyui.serviceConfig.StateDirectoryMode == "0710";
      assert pkgs.lib.sort builtins.lessThan c.users.groups.comfyui.members
        == pkgs.lib.sort builtins.lessThan [ desktopUser c.services.hermes-agent.user ];
      assert c.systemd.services."hermes-time@".serviceConfig.Slice == "untrusted.slice";
      assert c.systemd.services."hermes-time@".serviceConfig.RestrictAddressFamilies == [ "AF_UNIX" ];
      assert c.users.groups.hermes-time-clients.members == [ c.services.hermes-agent.user ];
      assert !(builtins.elem "hermes-time" c.my.hardening.socketGuestUsers);
      assert c.systemd.slices.hermes.sliceConfig.SocketBindDeny
        == c.systemd.slices.user.sliceConfig.SocketBindDeny;
      assert c.my.secrets.systemAgeKey.enable == true;
      assert c.sops.age.keyFile == "/persist/secrets/age/system.key";
      assert builtins.hasAttr "system-secrets-key" c.system.activationScripts;
      assert builtins.elem (toString ports.coreDnsTransport)
        c.systemd.slices.hermes.sliceConfig.SocketBindDeny;
      assert builtins.elem (toString ports.coreDnsBootstrapTransport)
        c.systemd.slices.hermes.sliceConfig.SocketBindDeny;
      assert pkgs.lib.hasInfix "hermes-state.py" activation;
      assert pkgs.lib.hasInfix "--managed-file" activation;
      assert pkgs.lib.hasInfix "skills/agently-mail/SKILL.md" activation;
      assert !pkgs.lib.hasInfix "find /var/lib/hermes/home" activation;
      assert builtins.pathExists ../local-data/dns-blocklist.manifest.json;
      pkgs.runCommand "security-policy-config" { } ''
        touch "$out"
      '';

      deployment-tests = pkgs.runCommand "deployment-tests" {
        nativeBuildInputs = with pkgs; [
          python3 bash rsync coreutils findutils util-linux git
        ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${repoSource}/tests/deployment/test_deployment.py ${repoSource}/scripts/push-to-dir.sh
        python3 ${repoSource}/tests/deployment/test_sync_to_git.py ${repoSource}/scripts/sync-to-git.sh
        python3 ${repoSource}/tests/deployment/test_verify_network.py ${repoSource}/scripts/verify-network.py
        touch "$out"
      '';

      maintenance-ledger = pkgs.runCommand "maintenance-ledger" {
        nativeBuildInputs = [ pkgs.python3 ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${repoSource}/scripts/maintainer.py --check --json
        python3 ${repoSource}/tests/network/maintenance/test_maintenance_inventory.py
        touch "$out"
      '';

      blocklist-tests = pkgs.runCommand "blocklist-tests" {
        nativeBuildInputs = [ pkgs.python3 pkgs.xz ];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${repoSource}/tests/network/maintenance/test_blocklist.py
        touch "$out"
      '';

      device-policy = pkgs.runCommand "device-policy" {
        nativeBuildInputs = [ pkgs.python3 ];
      } ''
        python3 ${repoSource}/tests/system/test_device_policy.py
        python3 ${repoSource}/tests/system/test_usbguard_policy.py
        touch "$out"
      '';

      hermes-activation-vm = import ./system/hermes-activation-vm.nix { inherit self; };
      hermes-matrix-vm = import ./system/hermes-matrix-vm.nix { inherit self; };

      skill-path-audit = pkgs.runCommand "skill-path-audit-tests" {
        nativeBuildInputs = [ (pkgs.python3.withPackages (ps: [ ps.pyyaml ])) ];
      } ''
        python3 ${repoSource}/tests/system/test_skill_path_audit.py
        touch "$out"
      '';

      security-behavior-vm = import ./system/security-behavior-vm.nix {
        inherit pkgs;
        ports = self.nixosConfigurations.lfour.config.my.machine.ports;
      };

      system-age-key = pkgs.runCommand "system-age-key" {
        nativeBuildInputs = [ pkgs.python3 pkgs.age ];
      } ''
        python3 ${repoSource}/tests/system/test_system_age_key.py
        touch "$out"
      '';

      proxy-core = self.nixosConfigurations.lfour.config.my.proxy.managedCore;
      proxy-gost = self.nixosConfigurations.lfour.config.my.proxy.gostPackage;
    }
