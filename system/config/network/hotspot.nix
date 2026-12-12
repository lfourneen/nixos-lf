{ config, lib, pkgs, utils, ... }:

let
  h = config.my.hardening;
  m = config.my.machine;
  p = config.my.proxy;
  inherit (m.hotspot) interface address subnet;
  guest = h.guestNetworks.${interface};
  radio = m.wireless.name;
  radioDevice = "${utils.escapeSystemdPath "/sys/subsystem/net/devices/${radio}"}.device";
  interfaceUnit = "hotspot-interface";
  gatewayUnit = "hotspot-gateway";
  controlUnit = "hotspot-client-control";
  apPath = "/sys/class/net/${interface}";
  radioPath = "/sys/class/net/${radio}";
  iw = lib.getExe pkgs.iw;
  origin = "origin:system-hotspot";
  suffix = builtins.hashString "sha256" "${m.hostName}/${m.wireless.path}/${interface}";
  mac = lib.concatStringsSep ":" ([ "02" ] ++ lib.genList (i: builtins.substring (i * 2) 2 suffix) 5);
  dnsmasq = lib.getExe config.services.dnsmasq.package;

  hotspotctl = pkgs.writeShellApplication {
    name = "hotspotctl";
    runtimeInputs = [ config.networking.networkmanager.package pkgs.systemd pkgs.iproute2 ];
    text = ''
      exec ${lib.getExe pkgs.python3} ${./hotspotctl.py} "$@"
    '';
  };

  controlCommand = lib.escapeShellArgs [
    (lib.getExe pkgs.python3)
    # Both services must retain the script independently of the flake checkout.
    "${./hotspot-clients.py}"
    "--interface" interface
    "--ifindex-file" "/run/${interfaceUnit}/ifindex"
    "--nft" (lib.getExe' pkgs.nftables "nft")
    "--iw" iw
    "--operator" m.desktopUser
  ];
  controlService = {
    User = controlUnit;
    Group = controlUnit;
    Slice = "untrusted.slice";
    StateDirectory = controlUnit;
    StateDirectoryMode = "0700";
    AmbientCapabilities = [ "CAP_NET_ADMIN" ];
    CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateDevices = true;
    ProtectKernelModules = true;
    ProtectKernelTunables = true;
    ProtectControlGroups = true;
    RestrictNamespaces = true;
    RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" ];
    MemoryMax = "64M";
    TasksMax = 8;
  };

  gatewayConfig = pkgs.runCommand "hotspot-gateway.conf" {
    nativeBuildInputs = [ pkgs.python3 ];
    HOTSPOT = builtins.toJSON { inherit interface address subnet; };
  } ''
    python3 ${./hotspot-dhcp.py} "$HOTSPOT" > "$out"
    cat >> "$out" <<'CONF'
    no-resolv
    no-hosts
    domain-needed
    bind-dynamic
    except-interface=lo
    cache-size=0
    log-facility=-
    dns-forward-max=64
    local=/local/
    server=127.0.0.1#${toString m.ports.dnsmasq}
    ${lib.concatMapStringsSep "\n" (domain: "local=/${domain}/") (lib.attrNames p.privateSplitDns)}
    dhcp-authoritative
    dhcp-ignore-names
    dhcp-lease-max=64
    # A reserved pool uses broadcast replies and no ARP injection or ICMP probes.
    dhcp-broadcast
    no-ping
    CONF
    ${dnsmasq} --test --conf-file="$out"
  '';

in
lib.mkIf h.hotspot.managed {
  assertions = [
    {
      assertion = lib.all (name: builtins.match "[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}" name != null)
        [ interface radio ]
        && !(builtins.elem interface [ "lo" radio m.wired.name m.vmBridge m.waydroidBridge ]);
      message = "The managed hotspot requires a Wi-Fi AP interface distinct from host uplinks and guest bridges.";
    }
    {
      assertion = config.networking.networkmanager.enable && config.networking.nftables.enable
        && config.services.dnsmasq.enable
        && builtins.elem interface p.guestInterfaces
        && guest.trust == "restricted"
        && guest.sourceCidrs == [ subnet ] && guest.gateways == [ address ]
        && guest.hostTcpPorts == [ ] && guest.hostUdpPorts == [ ]
        && !lib.any (entry: entry.interface == interface) h.guestPrivateExceptions;
      message = "The managed hotspot requires NetworkManager, the system DNS and firewall, and a restricted guest role without host-port or private-route grants.";
    }
  ];

  my.hardening.hotspot.enable = true;
  my.hardening.guestNetworks.${interface}.trust = lib.mkDefault "restricted";
  my.proxy.transparentGuestInterfaces = lib.mkIf p.tunMode [ interface ];

  environment.systemPackages = [ hotspotctl ];
  environment.etc."hotspot/network.json".text = builtins.toJSON {
    inherit interface address subnet radio iw;
    enabled = true;
    uplink = m.wired.name;
  };

  networking.dhcpcd.denyInterfaces = [ interface ];
  networking.networkmanager.settings = {
    device-hotspot = {
      match-device = "interface-name:${interface}";
      allowed-connections = origin;
      check-connectivity = false;
      keep-configuration = false;
      "wifi.scan-rand-mac-address" = false;
    };
    device-hotspot-uplinks = {
      match-device = "type:wifi,except:interface-name:${interface}";
      allowed-connections = "except:${origin}";
    };
  };

  # A sysfs rename can escape the path watcher. Trigger provisioning when udev
  # sees the final radio name, including after an interface rename.
  services.udev.extraRules = ''
    SUBSYSTEM=="net", ACTION=="add|move", KERNEL=="${radio}", ENV{DEVTYPE}=="wlan", TAG+="systemd", ENV{SYSTEMD_WANTS}+="${interfaceUnit}.service"
  '';

  systemd.paths.${interfaceUnit} = {
    description = "Watch for the hotspot radio";
    wantedBy = [ "multi-user.target" ];
    pathConfig.PathExists = "${radioPath}/phy80211";
  };

  systemd.services.${interfaceUnit} = {
    description = "Provision the dedicated Wi-Fi guest interface";
    bindsTo = [ radioDevice ];
    requires = [ "nftables.service" ];
    after = [ radioDevice "nftables.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      RuntimeDirectory = interfaceUnit;
      RuntimeDirectoryMode = "0755";
      UMask = "0022";
      ExecStart = pkgs.writeShellScript "create-hotspot-interface" ''
        set -eu
        if [ -e ${lib.escapeShellArg apPath} ]; then
          echo "The guest interface name is already in use" >&2
          exit 1
        fi
        ${iw} dev ${lib.escapeShellArg radio} interface add ${lib.escapeShellArg interface} type __ap addr ${mac}
        read -r ifindex < ${lib.escapeShellArg "${apPath}/ifindex"}
        # The unprivileged client-control service reads this file, but a
        # previous generation may have left the directory at 0700 before the
        # unit was reloaded. Normalize it so a restart is not required.
        chmod 0755 "$RUNTIME_DIRECTORY"
        printf '%s\n' "$ifindex" > "$RUNTIME_DIRECTORY/ifindex"
        chmod 0644 "$RUNTIME_DIRECTORY/ifindex"
      '';
      ExecStop = pkgs.writeShellScript "remove-hotspot-interface" ''
        set -eu
        [ -r ${lib.escapeShellArg "${apPath}/ifindex"} ] || exit 0
        read -r ifindex < ${lib.escapeShellArg "${apPath}/ifindex"}
        read -r owned < "$RUNTIME_DIRECTORY/ifindex"
        if [ "$ifindex" = "$owned" ]; then
          ${iw} dev ${lib.escapeShellArg interface} del
        fi
      '';
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];

      # glibc resolves interface names for iw through a local socket
      # (if_nametoindex), so AF_NETLINK alone makes it fail with ENOENT.
      RestrictAddressFamilies = [ "AF_NETLINK" "AF_UNIX" ];

      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateDevices = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
    };
  };

  users.groups.${controlUnit} = { };
  users.users.${controlUnit} = {
    isSystemUser = true;
    group = controlUnit;
  };

  systemd.sockets.${controlUnit} = {
    description = "Local control socket for the managed hotspot clients";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = "/run/hotspot-client-control.sock";
      SocketMode = "0600";
      SocketUser = m.desktopUser;
      RemoveOnStop = true;
      Backlog = 8;
    };
  };

  systemd.services.${controlUnit} = {
    description = "Apply a local hotspot client control request";
    serviceConfig = controlService // {
      Type = "exec";
      ExecStart = controlCommand;
      RuntimeMaxSec = "12s";
    };
  };

  systemd.services.hotspot-client-policy = {
    description = "Restore access restrictions on the dedicated hotspot";
    wantedBy = [ "${interfaceUnit}.service" ];
    bindsTo = [ "${interfaceUnit}.service" ];
    after = [ "${interfaceUnit}.service" ];
    serviceConfig = controlService // {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${controlCommand} --restore";
    };
  };

  systemd.services.${gatewayUnit} = {
    description = "IPv4 DHCP and DNS for the Wi-Fi guest interface";
    wantedBy = [ "${interfaceUnit}.service" ];
    bindsTo = [ "${interfaceUnit}.service" ];
    requires = [ "nftables.service" ];
    after = [ "${interfaceUnit}.service" "nftables.service" "dnsmasq.service" ];
    serviceConfig = {
      Type = "exec";
      ExecStart = "${dnsmasq} --keep-in-foreground --pid-file= --conf-file=${gatewayConfig}";
      Restart = "on-failure";
      RestartSec = "2s";
      DynamicUser = true;
      StateDirectory = gatewayUnit;
      StateDirectoryMode = "0700";
      Slice = "untrusted.slice";
      AmbientCapabilities = [ "CAP_NET_BIND_SERVICE" ];
      CapabilityBoundingSet = [ "CAP_NET_BIND_SERVICE" ];
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      ProtectControlGroups = true;
      RestrictNamespaces = true;
      RestrictNetworkInterfaces = [ "lo" interface ];
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_NETLINK" ];
      MemoryMax = "64M";
      TasksMax = 32;
    };
  };
}
