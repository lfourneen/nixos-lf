{ pkgs, config, lib, ... }:

let
  testPolicy = policy: policy // {
    lf-private-targets = policy.lf-private-targets // {
      blocked-domains-file = if config.my.proxy.dnsBlocklistFile == null then ""
        else toString config.my.proxy.dnsBlocklistFile;
    };
  };

  # HTTP-only policy used by the core checks.
  httpOnlyConfig = config // {
    my = config.my // {
      proxy = config.my.proxy // {
        tunMode = false;
        managedDns = config.my.proxy.managedDns // {
          enhanced-mode = "redir-host";
          fake-ip-disable-mapping = false;
        };
      };
    };
  };

  httpOnlyPolicy = (import ../../config/network/proxy/profile.nix {
    inherit lib;
    config = httpOnlyConfig;
  }).options.my.proxy.managedProfile.default;

  # Rebuild the core only when its source patches change.
  mihomoDir = ./mihomo;
  managedSources = lib.fileset.toSource {
    root = mihomoDir;
    fileset = lib.fileset.unions [
      ./mihomo/patches ./mihomo/guard ./mihomo/config
      ./mihomo/controller ./mihomo/tests
    ];
  };

  managedCore = pkgs.mihomo.overrideAttrs (old: {
    # Controlled sources do not admit Naive. Omit its Chromium client too.
    tags = old.tags ++ [ "no_naive" ];
    doCheck = true;
    checkPhase = ''
      runHook preCheck
      export GOFLAGS="$GOFLAGS -tags=$(concatStringsSep , tags) -p=$NIX_BUILD_CORES"
      export LF_MANAGED_TEST_POLICY=${pkgs.writeText "mihomo-managed-test-policy.json" (builtins.toJSON (testPolicy config.my.proxy.managedProfile))}
      export LF_MANAGED_TEST_HTTP_POLICY=${pkgs.writeText "mihomo-managed-test-http-policy.json" (builtins.toJSON (testPolicy httpOnlyPolicy))}
      export LF_MANAGED_TEST_TRANSPORT=${../../../tests/network/proxy/protected-transport.json}
      go test -mod=vendor ./config ./hub/route -run '^(TestLFManaged|TestLFUnmanaged|TestGetGroupDelayKeepFixed)' -count=1
      go test -mod=vendor ./common/utils -run '^TestNew(Unsigned|Signed)RangesOutOfRange$' -count=1
      go test -mod=vendor ./listener/sing_tun -run '^TestLFManaged' -count=1
      go test -mod=vendor ./adapter/inbound ./transport/socks5 -count=1
      go test -mod=vendor github.com/metacubex/sing-tun -run '^TestLFManaged' -count=1
      go test -mod=vendor ./component/lfguard -count=1
      go test -mod=vendor ./component/fakeip -count=1
      go test -mod=vendor ./adapter ./adapter/provider -run '^TestLFManaged' -count=1
      go test -mod=vendor ./dns -run '^TestLFManaged' -count=1
      go test -mod=vendor ./adapter/outbound -run '^TestLFManagedDirect' -count=1
      go test -mod=vendor ./tunnel -run '^TestLFManaged' -count=1
      runHook postCheck
    '';

    postConfigure = (old.postConfigure or "") + ''
      chmod -R u+w vendor/github.com/metacubex/sing-tun
      ${pkgs.python3}/bin/python3 ${managedSources}/patches/patch_mihomo.py .
      ${pkgs.python3}/bin/python3 ${managedSources}/patches/patch_sing_tun.py .
    '';
  });

in
{
  options.my.proxy.managedCore = lib.mkOption {
    type = lib.types.package;
    internal = true;
  };

  config.my.proxy = {
    managedCoreEnabled = true;
    managedCore = lib.mkDefault managedCore;
  };
}
