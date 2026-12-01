{ pkgs }:

pkgs.runCommand "controlled-source-checks" {
  nativeBuildInputs = [ (pkgs.python3.withPackages (p: [ p.pyyaml p.dnspython ])) ];
} ''
  export PYTHONDONTWRITEBYTECODE=1
  export SOURCE_AUDIT=${../../../system/programs/mihomo/service/subscription_audit.py}
  export SOURCE_BROKER=${../../../system/programs/mihomo/service/source_broker.py}
  export SOURCE_CONTROL=${../../../system/programs/mihomo/control/broker.py}
  export SOURCE_WORKER=${../../../system/programs/mihomo/service/source_worker.py}
  export SOURCE_RECOVERY=${../../../system/programs/mihomo/service/source_recovery.py}
  python3 ${./test_source.py} ${../../../system/programs/mihomo/service/source_worker.py}
  python3 ${./test_source_registry.py} ${../../../system/programs/mihomo/service/source_broker.py} ${../../../system/programs/mihomo/service/source_worker.py} \
    ${../../../system/programs/mihomo/service/source_refresh.py} ${../../../system/programs/mihomo/service/clash-verge-stage.py}
  python3 ${./test_source_review.py} ${../../../system/programs/mihomo/service/source_review.py} ${../../../system/programs/mihomo/service/source_broker.py}
  python3 ${./test_source_refresh.py} ${../../../system/programs/mihomo/service/clash-verge-stage.py} \
    ${../../../system/programs/mihomo/service/source_refresh.py} ${../../../system/config/network/proxy/state.py}
  python3 ${./test_isolation.py} ${../../../home/programs/firefox/network.py}
  touch "$out"
''
