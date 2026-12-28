{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;
  topology = p.coreTopology;

  settings = pkgs.writeText "mihomo-network.json" (builtins.toJSON (topology // {
    interface = p.tunDev;
    table = p.routeTable;
    rule = p.tunRouting.iproute2-rule-index;
    mtu = p.tunMtu;
    ipv6 = config.networking.enableIPv6;
    tun = p.tunMode;
    strictDns = p.dnsEncryption == "strict";
    localDnssec = p.localDnssec;
    validatorUid = config.users.users.unbound.uid;
    localTargets = p.localTargetCidrs;
    nat64 = p.nat64Prefixes;
    fake = p.fakeIpNet;
    private4 = m.privateV4 ++ [ m.vmSubnet m.waydroidSubnet ];
    private6 = m.linkLocalV6 ++ m.ulaV6;

    routeExclude = lib.optionals config.my.hardening.directEgress.privateRoutes
      (m.privateV4 ++ m.ulaV6 ++ m.linkLocalV6)
      ++ m.multicastV4 ++ [ "${m.limitedBroadcastV4}/32" ] ++ m.multicastV6
      ++ [ topology.subnet4 topology.subnet6 ];

    ports = m.ports;
    reservedPorts = map lib.toInt (import ../lib/reserved-ports.nix {
      inherit lib;
      inherit (m) ports;
      sourceRecovery = p.runtimeRouting;
      privateSplit = p.privateSplitDns != { };
      extra = lib.optional (p.ipTunnel != null) p.ipTunnel.listenPort;
    });
    uplinks = [ m.wired.name m.wireless.name ];

    magicDns = if config.services.tailscale.enable && config.my.hardening.tailscale.magicDns
      then { address = m.magicDns; interface = config.services.tailscale.interfaceName; } else null;

    bypassUids = map (name: config.users.users.${name}.uid) [ "dnsmasq" "unbound" "chrony" ]
      ++ lib.optional (config.my.hardening.socketGuestUsers != [ ] || p.controlledSources) m.uids.unboundInfrastructure
      ++ lib.optional p.runtimeRouting m.uids.mihomoExitProbe;
    coreMark = m.mihomoMark;
    inherit (p) coreLinkConnmarkBit;
    tailscaleMark = config.my.hardening.tailscale.transportMark;
    coreUid = m.uids.mihomoCore;
    loopbackUid = m.uids.mihomoLoopback;
    loopbackDirectory = "/run/mihomo-loopback";
    loopbackReplyMark = lib.fromHexString p.firewallMarks.loopbackReplyMark;
    desktopUid = config.users.users.${m.desktopUser}.uid;
    relayUid = m.uids.gost;

    guests = map (iface: {
      interface = iface;
      sources = config.my.hardening.guestNetworks.${iface}.sourceCidrs;
    }) p.transparentGuestInterfaces;
    ip = "${pkgs.iproute2}/bin/ip";
    ss = "${pkgs.iproute2}/bin/ss";
    nft = "${pkgs.nftables}/bin/nft";
    sysctl = "${pkgs.procps}/bin/sysctl";
    systemctl = "${pkgs.systemd}/bin/systemctl";
    listenersModule = ./listeners.py;
    inherit (p) coreListenerPorts;
    rpdbModule = ./rpdb.py;
    tunModule = ./tun.py;
  } // lib.optionalAttrs p.runtimeRouting {
    tc = "${pkgs.iproute2}/bin/tc";
    microvmNetworkModule = "${./microvm}/network.py";
    splitUid = if p.privateSplitDns != { } then m.uids.dnsmasq else null;
  }));

  vm = import ./microvm/image.nix {
    inherit pkgs;
    core = p.managedCore;
    unbound = config.services.unbound.package;
    recoverExits = p.recoverStrictExit || p.recoverApplicationExit;
  };
  vmSettings = pkgs.writeText "mihomo-microvm.json" (builtins.toJSON (vm // {
    network = settings;
    firewall = "${policy}/namespace.nft";
    validators = p.microvmValidators;
  }));
  launcher = pkgs.writeShellScript "mihomo-microvm" ''
    exec ${pkgs.python3}/bin/python3 -I ${./microvm}/launch.py ${vmSettings} "$@"
  '';

  policy = pkgs.runCommand "mihomo-network-policy" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    python3 ${./core_network.py} ${settings} render "$out"
    LD_PRELOAD="${pkgs.lklWithFirewall.lib}/lib/liblkl-hijack.so" ${pkgs.nftables}/bin/nft -c -f "$out/namespace.nft"
  '';

  command = pkgs.writeShellScript "mihomo-network" ''
    exec ${pkgs.python3}/bin/python3 ${./core_network.py} ${settings} "$@"
  '';

in
{
  imports = [ ../dns/core-validator.nix ];

  options.my.proxy = {
    microvmValidators = lib.mkOption {
      type = lib.types.attrsOf lib.types.path;
      internal = true;
      default = p.coreValidatorConfigs;
    };
    microvmLauncher = lib.mkOption { type = lib.types.path; internal = true; };
    coreExecutable = lib.mkOption { type = lib.types.str; internal = true; };
    coreNetworkSettings = lib.mkOption { type = lib.types.path; internal = true; };
    coreNetworkPolicy = lib.mkOption { type = lib.types.path; internal = true; };
    coreNetworkCommand = lib.mkOption { type = lib.types.path; internal = true; };
  };

  config = {
    my.proxy.microvmLauncher = launcher;
    my.proxy.coreExecutable = if p.runtimeRouting then vm.qemu else lib.getExe p.managedCore;
    my.proxy.coreNetworkSettings = settings;
    my.proxy.coreNetworkPolicy = policy;
    boot.kernelModules = lib.optionals p.runtimeRouting [ "tun" "sch_ingress" "cls_matchall" "act_mirred" ];
    my.proxy.coreNetworkCommand = command;
    users.groups.mihomo-loopback = lib.mkIf p.coreNetns { };
    users.users.mihomo-loopback = lib.mkIf p.coreNetns {
      isSystemUser = true;
      uid = m.uids.mihomoLoopback;
      group = "mihomo-loopback";
    };

    assertions = lib.optionals p.coreNetns [{
      assertion = m.uids.mihomoLoopback > 0
        && lib.count (u: u.uid == m.uids.mihomoLoopback) (lib.attrValues config.users.users) == 1;
      message = "The host loopback relay requires its own fixed identity, separate from the core.";
    }];

    networking.networkmanager.unmanaged = lib.mkIf p.coreNetns [ "interface-name:${p.tunDev}" "interface-name:${topology.peer}" ];
    systemd.network.links."05-mihomo-core" = lib.mkIf p.coreNetns {
      matchConfig = { OriginalName = "${p.tunDev} ${topology.peer}"; Driver = "veth"; };
      linkConfig.MACAddressPolicy = "none";
    };

    systemd.services.mihomo-core-network = lib.mkIf p.coreNetns {
      description = "Fixed network namespace and host routes for the managed core";
      wantedBy = [ "multi-user.target" ];
      requires = [ "nftables.service" ];
      after = [ "nftables.service" ];
      before = [ "mihomo.service" "mihomo-network-observer.service" ];
      restartTriggers = [ settings policy ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${command} setup ${policy}/namespace.nft";
        ExecStop = "${command} teardown";
        TimeoutStartSec = "30s";
        # ip netns creates the fixed bind mount in the host mount namespace.
        # No path or command supplied by an application reaches this unit.
      };
    };

    systemd.services.mihomo-core-uplink-watch = lib.mkIf p.coreNetns {
      description = "Refresh isolated core transports after physical uplink changes";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" "proxy-mode.service" ];
      serviceConfig = {
        ExecStart = "${command} watch";
        RuntimeDirectory = "mihomo-core-uplink-watch";
        RuntimeDirectoryMode = "0700";
        RuntimeDirectoryPreserve = true;
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_NETLINK" "AF_UNIX" ];
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        MemoryMax = "64M";
        TasksMax = 8;
        Restart = "always";
        RestartSec = "3s";
      };
    };

    systemd.services.mihomo-network-observer = lib.mkIf p.coreNetns {
      description = "Read-only kernel observations inside the core namespace";
      wantedBy = [ "multi-user.target" ];
      requires = [ "mihomo-core-network.service" ];
      after = [ "mihomo-core-network.service" ];
      bindsTo = [ "mihomo-core-network.service" ];
      serviceConfig = {
        ExecStart = "${command} observe";
        NetworkNamespacePath = topology.namespacePath;
        RuntimeDirectory = "mihomo-network";
        RuntimeDirectoryMode = "0755";
        UMask = "0077";
        SupplementaryGroups = [ "gost" ];
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ] ++ lib.optional p.runtimeRouting "AF_INET";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        MemoryMax = "96M";
        TasksMax = 16;
        Restart = "on-failure";
      };
    };

    systemd.services.mihomo-core-loopback = lib.mkIf p.coreNetns {
      description = "Preserve authorized host loopback targets for the isolated core";
      wantedBy = [ "multi-user.target" ];
      requires = [ "mihomo-core-network.service" ];
      after = [ "mihomo-core-network.service" ];
      bindsTo = [ "mihomo-core-network.service" ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 ${./core_loopback.py} ${settings}";
        User = "mihomo-loopback";
        Group = "mihomo-core";
        RuntimeDirectory = "mihomo-loopback";
        RuntimeDirectoryMode = "0750";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        MemoryMax = "128M";
        TasksMax = 160;
        LimitNOFILE = 1024;
        Restart = "on-failure";
      };
    };

    systemd.services.mihomo-core-localhost = lib.mkIf p.coreNetns {
      description = "Keep localhost packets local to the core namespace";
      requires = [ "mihomo-core-network.service" ];
      after = [ "mihomo-core-network.service" ];
      bindsTo = [ "mihomo-core-network.service" ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 ${./core_loopback.py} ${settings} namespace";
        NetworkNamespacePath = topology.namespacePath;
        User = "mihomo-core";
        Group = "mihomo-core";
        NoNewPrivileges = true;
        # Transparent UDP metadata and replies are confined to this netns.
        CapabilityBoundingSet = if p.runtimeRouting then "" else "CAP_NET_ADMIN";
        AmbientCapabilities = lib.optional (!p.runtimeRouting) "CAP_NET_ADMIN";
        RestrictNamespaces = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        MemoryMax = "128M";
        TasksMax = 160;
        LimitNOFILE = 1024;
        Restart = "on-failure";
      };
    };
  };
}
