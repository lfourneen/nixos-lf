{ lib, config, ... }:

# Everything specific to this machine: interfaces and their match keys, the TUN
# device, the uids the nft rules match, the ports the ruleset and its services
# share, and the address blocks treated as local.
#
# Porting: set hostName, wired/wireless (name plus MAC or PCI path), the hotspot
# and VM subnets if they differ, and the DoT upstreams.
{
  options.my.machine = {
    hostName = lib.mkOption { type = lib.types.str; default = "nixos"; };

    desktopUser = lib.mkOption {
      type = lib.types.str;
      default = "lfour";
      description = ''
        Desktop login user. Its runtime holds the unprivileged desktop controller forwarder
        socket under /run/user/<uid>/. Supervisors use and watch the real core
        control socket under /run/mihomo-core/core/.
      '';
    };

    wired = {
      name = lib.mkOption {
        type = lib.types.str;
        default = "ens1";
        description = "Wired uplink; pinned by permanent MAC because PCIe bus numbers can shift. Independent of the configured link address.";
      };
      mac = lib.mkOption {
        type = lib.types.str;
        default = "fc:5c:ee:c5:db:de";
        description = "Hardware permanent MAC used only to identify the NIC; wired.clonedMacAddress controls its on-link address.";
      };
      driver = lib.mkOption { type = lib.types.str; default = "r8169"; };
    };

    wireless = {
      name = lib.mkOption {
        type = lib.types.str;
        default = "wlo1";
        description = "Wireless interface; pinned by PCI path so MAC randomisation cannot move it.";
      };
      path = lib.mkOption { type = lib.types.str; default = "pci-0000:03:00.0"; };
      driver = lib.mkOption { type = lib.types.str; default = "mt7921e"; };
    };

    vmBridge = lib.mkOption { type = lib.types.str; default = "virbr0"; };

    # Waydroid's container bridge and its LXC subnet; the firewall treats it as a
    # guest exactly like the libvirt bridge.
    waydroidBridge = lib.mkOption { type = lib.types.str; default = "waydroid0"; };
    waydroidAddress = lib.mkOption { type = lib.types.str; default = "192.168.240.1"; };
    tunDevice = lib.mkOption { type = lib.types.str; default = "Mihomo"; };

    # Packet mark mihomo sets on its own outbound sockets (its `routing-mark`).
    # The kill switch exempts the proxy core by this mark instead of by uid 0, so
    # unmarked root traffic is dropped/redirected like everything else. Pinned in
    # the Mihomo merge template so the two cannot drift apart.
    mihomoMark = lib.mkOption {
      type = lib.types.int;
      default = 6666;
      description = "mihomo routing-mark (decimal); the kill switch exempts the core by this mark.";
    };

    uids = {
      mihomoFetch = lib.mkOption { type = lib.types.int; default = 981; };
      mihomoRecoveryDns = lib.mkOption { type = lib.types.int; default = 980; };
      mihomoCore = lib.mkOption { type = lib.types.int; default = 982; };
      mihomoValidate = lib.mkOption { type = lib.types.int; default = 1197; };
      mihomoEntry = lib.mkOption { type = lib.types.int; default = 1196; };
      mihomoExitProbe = lib.mkOption { type = lib.types.int; default = 1198; };
      unbound = lib.mkOption { type = lib.types.int; default = 983; };
      unboundInfrastructure = lib.mkOption { type = lib.types.int; default = 979; };
      dnsmasq = lib.mkOption { type = lib.types.int; default = 985; };
      socketGuestDns = lib.mkOption { type = lib.types.int; default = 978; };
      dhcpcd = lib.mkOption { type = lib.types.int; default = 986; };
      gost = lib.mkOption { type = lib.types.int; default = 987; };
      mihomoLoopback = lib.mkOption { type = lib.types.int; default = 1199; };
      hermesContainers = lib.mkOption { type = lib.types.int; default = 1200; };
      hermesTime = lib.mkOption { type = lib.types.int; default = 1201; };
    };

    # Ports the nftables rules and the services behind them must agree on.
    ports = {
      mihomoDns = lib.mkOption { type = lib.types.port; default = 1053; };
      dnsmasq = lib.mkOption { type = lib.types.port; default = 1054; };
      unbound = lib.mkOption { type = lib.types.port; default = 1055; };
      socketGuestDns = lib.mkOption { type = lib.types.port; default = 1056; };
      coreDnsTransport = lib.mkOption { type = lib.types.port; default = 1057; };
      coreDnsBootstrapTransport = lib.mkOption { type = lib.types.port; default = 1058; };
      coreRealDns = lib.mkOption { type = lib.types.port; default = 1059; };
      sourceRecoveryDns = lib.mkOption { type = lib.types.port; default = 1060; };
      unboundInfrastructure = lib.mkOption { type = lib.types.port; default = 1061; };
      coreInfrastructureDns = lib.mkOption { type = lib.types.port; default = 1062; };
      privateSplitDns = lib.mkOption { type = lib.types.port; default = 1063; };
      coreLoopback = lib.mkOption { type = lib.types.port; default = 14661; };
      gostHttp = lib.mkOption { type = lib.types.port; default = 33332; };
      gostRedirect = lib.mkOption { type = lib.types.port; default = 33333; };
      mihomoIdentity = lib.mkOption { type = lib.types.port; default = 7899; };
      identityValidator = lib.mkOption { type = lib.types.port; default = 1064; };
      identityTransport = lib.mkOption { type = lib.types.port; default = 1065; };
      mihomoStrict = lib.mkOption { type = lib.types.port; default = 7898; };
      mihomoMixed = lib.mkOption { type = lib.types.port; default = 7897; };
      mihomoTproxy = lib.mkOption { type = lib.types.port; default = 7896; };
      dot = lib.mkOption { type = lib.types.port; default = 853; };
      ntp = lib.mkOption { type = lib.types.port; default = 123; };
      nts = lib.mkOption { type = lib.types.port; default = 4460; };
    };

    # Ranges the TUN deliberately leaves alone and the kill switch treats as
    # reachable. This uplink is CGNAT, so 100.64/10 is one of them.
    privateV4 = lib.mkOption {
      type = lib.types.listOf lib.types.str;

      # 169.254/16 is link-local: APIPA adapters, mDNS and cloud metadata live
      # there and none of it may be tunnelled or proxied.
      default = [ "10.0.0.0/8" "172.16.0.0/12" "192.168.0.0/16" "100.64.0.0/10" "169.254.0.0/16" ];
    };

    multicastV4 = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "224.0.0.0/4" ];
    };

    # nft takes the bare address, the TUN exclusion list the host form.
    limitedBroadcastV4 = lib.mkOption { type = lib.types.str; default = "255.255.255.255"; };

    # Kept apart because the ruleset lists the link-local block first and the TUN
    # exclusion list the other way round.
    linkLocalV6 = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "fe80::/10" ];
    };

    ulaV6 = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "fc00::/7" ];
    };

    multicastV6 = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "ff00::/8" ];
    };

    hotspot = {
      interface = lib.mkOption { type = lib.types.str; default = "ap0"; };
      subnet = lib.mkOption { type = lib.types.str; default = "10.42.0.0/24"; };
      address = lib.mkOption { type = lib.types.str; default = "10.42.0.1"; };
    };

    vmSubnet = lib.mkOption { type = lib.types.str; default = "192.168.122.0/24"; };
    vmAddress = lib.mkOption { type = lib.types.str; default = "192.168.122.1"; };
    waydroidSubnet = lib.mkOption { type = lib.types.str; default = "192.168.240.0/24"; };
    magicDns = lib.mkOption { type = lib.types.str; default = "100.100.100.100"; };

    # Encrypted fallback resolver (DoT) used while Mihomo is down.
    dotUpstreams = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "101.226.4.6" "218.30.118.6" "123.125.81.6" ];
      description = "Mode-A validating Unbound DoT endpoints; must return complete DNSSEC material.";
    };

    dotAuthName = lib.mkOption { type = lib.types.str; default = "dot.360.cn"; };

    dotEndpoints = lib.mkOption {
      type = lib.types.nonEmptyListOf (lib.types.submodule {
        options = {
          address = lib.mkOption { type = lib.types.strMatching "[0-9a-fA-F:.]+"; };
          authName = lib.mkOption { type = lib.types.strMatching "[a-zA-Z0-9][a-zA-Z0-9.-]*"; };
        };
      });
      default = map (address: { inherit address; authName = config.my.machine.dotAuthName; })
        config.my.machine.dotUpstreams;
      description = "Literal IPv4/IPv6 DoT endpoints with independent certificate names; firewall and health use the same list.";
    };

    mihomoDomesticDnsUpstreams = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "223.5.5.5" "223.6.6.6" ];
      description = "Mihomo's domestic/bootstrap resolvers, independent of Mode-A Unbound.";
    };

    mihomoDomesticValidatingDnsUpstreams = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      default = [ "101.226.4.6" "218.30.118.6" "123.125.81.6" ];
      description = ''
        Mihomo's domestic DoH endpoints for the core validator transport.
        Each must serve DoH on 443 and return complete DNSSEC material.
      '';
    };

    dotTransportFallback = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      default = [ "1.1.1.1" "1.0.0.1" ];
      description = ''
        Plaintext resolvers used only inside Mode A's bounded bootstrap window,
        and only when the link supplies none. They never feed Unbound, and must
        stay a different operator from dotUpstreams so a broken validated path
        is never silently replaced by itself in the clear.
      '';
    };

    ntsUpstreams = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "time.cloudflare.com" "nts.netnod.se" ];
      description = "Authenticated NTS time sources; no unauthenticated pool fallback.";
    };
  };
}

