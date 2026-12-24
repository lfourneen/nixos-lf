{ pkgs, config, uniformProxyConfig, restrictedConfig, privateProxyConfig }:

let
  inherit (pkgs) lib;
  proxyOptions = osConfig: (import ../../../system/config/network/proxy/profile.nix {
    inherit lib;
    config = osConfig;
  }).options.my.proxy;
  blocklistPolicy = file: (proxyOptions (config // {
    my = config.my // { proxy = config.my.proxy // { dnsBlocklistFile = file; }; };
  })).managedProfile.default;

  render = { name, overrides ? { }, baseConfig ? config, ipv6 ? baseConfig.networking.enableIPv6 }:
    let
      proxy = baseConfig.my.proxy // overrides;
      osConfig = baseConfig // {
        my = baseConfig.my // {
          proxy = proxy // {
            managedDns = options.managedDns.default;
            managedDnsTransport = options.managedDnsTransport.default;
          };
        };
        networking = baseConfig.networking // { enableIPv6 = ipv6; };
      };
      options = proxyOptions osConfig;
      policy = options.managedProfile.default;

    in {
      inherit name policy;
      health = baseConfig.my.proxy.healthSettings;
      expected = {
        inherit ipv6;
        tun = proxy.tunMode;
        stack = proxy.tunStack;
        mtu = proxy.tunMtu;
        device = proxy.tunDev;
        address = proxy.tunIpv6Address;
        mixed = osConfig.my.machine.ports.mihomoMixed;
        tproxy = if proxy.transparentGuestInterfaces == [ ] then 0 else osConfig.my.machine.ports.mihomoTproxy;
        probeDomains = proxy.probeDomains;
        routing = proxy.tunRouting;
        delayUrl = proxy.delayTestUrl;
        proxyOnly = proxy.proxyOnly;
        remoteOnlyCatchAll = proxy.remoteOnlyCatchAll;
        privateRoutes = osConfig.my.hardening.directEgress.privateRoutes;
        privateV4 = osConfig.my.machine.privateV4;
        fakeIpRange = proxy.fakeIpRange;
        realTimeNames = osConfig.my.machine.ntsUpstreams ++ osConfig.my.hardening.directEgress.timeServerNames;
      };
    };

  manifest = pkgs.writeText "proxy-profile-tests.json" (builtins.toJSON (map render [
    { name = "default"; }
    { name = "subscription-groups"; overrides.remoteOnlyCatchAll = false; }
    { name = "uniform-proxy"; baseConfig = uniformProxyConfig; }
    { name = "restricted-host"; baseConfig = restrictedConfig; }
    { name = "legacy-private-proxy"; baseConfig = privateProxyConfig; }
    { name = "mips"; overrides.tunStack = "mips"; }
    { name = "ipv4"; ipv6 = false; }
    { name = "http-only"; overrides.tunMode = false; }
    { name = "guest-tproxy"; overrides.transparentGuestInterfaces = [ config.my.machine.vmBridge ]; }
  ]));

in
assert blocklistPolicy /nix/store/old-blocklist == blocklistPolicy /nix/store/new-blocklist;
assert (blocklistPolicy null).lf-private-targets.blocked-domains-file == "";
pkgs.runCommand "proxy-profile-tests" {
  nativeBuildInputs = [ (pkgs.python3.withPackages (p: [ p.pyyaml ])) ];
} ''
  python3 ${./test_profile.py} ${manifest} ${../../../system/programs/mihomo/service/source_worker.py} "$TMPDIR"
  ln -s ${pkgs.v2ray-domain-list-community}/share/v2ray/geosite.dat "$TMPDIR/GeoSite.dat"
  ln -s ${pkgs.v2ray-geoip}/share/v2ray/geoip.dat "$TMPDIR/GeoIP.dat"
  LF_MANAGED_PROXY_POLICY="$TMPDIR/policy.json" ${lib.getExe config.my.proxy.managedCore} -t -d "$TMPDIR" -f "$TMPDIR/profile.yaml"
  touch "$out"
''
