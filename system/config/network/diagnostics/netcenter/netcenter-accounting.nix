{ config, lib, pkgs, ... }:

let
  machine = config.my.machine;
  hotspot = machine.hotspot;
  group = "netcenter-observers";
  account = pkgs.runCommandCC "netcenter-accounting" {
    buildInputs = [ pkgs.libbpf ];
    nativeBuildInputs = [ pkgs.llvmPackages.clang-unwrapped ];
  } ''
    mkdir -p "$out/bin" "$out/lib"
    clang -target bpf -O2 -g -Wall -Wextra -Werror \
      -I${pkgs.linuxHeaders}/include -I${lib.getDev pkgs.libbpf}/include \
      -c ${./account.bpf.c} -I${./.} -o "$out/lib/account.bpf.o"
    $CC -O2 -Wall -Wextra -Werror ${./account.c} -I${./.} -lbpf -o "$out/bin/netcenter-account"
  '';

in
{
  environment.etc."netcenter/network.json".text = builtins.toJSON {
    uplinks = [ machine.wired.name machine.wireless.name ];
    hotspot = {
      inherit (hotspot) interface subnet address;
      uplink = machine.wired.name;
      enabled = config.my.hardening.hotspot.enable;
      transparent = builtins.elem hotspot.interface config.my.proxy.transparentGuestInterfaces;
    };
  };

  users.groups.${group} = { };
  users.users.${config.my.machine.desktopUser}.extraGroups = [ group ];

  systemd.services.netcenter-accounting = {
    description = "Read-only socket cgroup accounting for Noctalia Network Center";
    wantedBy = [ "multi-user.target" ];
    unitConfig.ConditionPathExists = "/sys/fs/cgroup/cgroup.controllers";
    serviceConfig = {
      ExecStart = "${account}/bin/netcenter-account ${account}/lib/account.bpf.o";
      Group = group;
      RuntimeDirectory = "netcenter-accounting";
      RuntimeDirectoryMode = "0750";
      UMask = "0027";
      Restart = "on-failure";
      RestartSec = 5;
      CapabilityBoundingSet = [ "CAP_BPF" "CAP_NET_ADMIN" ];
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectControlGroups = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      ProtectKernelLogs = true;
      PrivateDevices = true;
      RestrictAddressFamilies = [ "AF_UNIX" ];
      RestrictNamespaces = true;
    };
  };
}
