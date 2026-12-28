# A shared immutable userspace and a small boot ramdisk. The second virtio
# block device is a fresh, sealed in-memory projection made at service start.
{ pkgs, core, unbound, recoverExits ? false }:

let
  kernel = pkgs.linux;

  modules = [
    "tcp_diag" "udp_diag" "virtio_mmio" "virtio_net" "virtio_blk" "virtio_rng" "ext4" "squashfs" "tun"
    "nf_tables" "nft_chain_nat" "nft_ct" "nft_nat" "nft_redir" "nft_masq"
    "nft_tproxy" "nft_fib_inet" "nft_reject_inet" "nft_socket" "nf_conntrack_netlink"
  ];

  drivers = pkgs.makeModulesClosure {
    kernel = kernel.modules;
    rootModules = modules;
    firmware = pkgs.runCommand "no-firmware" { } "mkdir $out";
  };

  init = pkgs.writeShellScript "init" ''
    set -eu
    export PATH=/bin
    umask 022
    mkdir -p /dev /proc /sys /run /tmp /etc /usr /var/lib /sysroot
    mount -t devtmpfs devtmpfs /dev
    mount -t proc proc /proc
    mount -t sysfs sysfs /sys
    mkdir -p /sys/fs/cgroup
    mount -t cgroup2 none /sys/fs/cgroup
    ${pkgs.kmod}/bin/modprobe -a ${builtins.concatStringsSep " " modules}
    echo 1 > /proc/sys/kernel/modules_disabled
    until [ -b /dev/vdb ]; do sleep 0.02; done
    mount -t squashfs -o ro,nodev /dev/vda /usr
    mount -o bind /usr/store /nix/store
    mkdir -p /etc/ssl/certs /run/boot
    exec /usr/start
  '';

  initrd = pkgs.makeInitrdNG {
    name = "mihomo-microvm-boot";
    compressor = "zstd";
    compressorArgs = [ "-3" "-T1" ];
    contents = [
      { source = pkgs.runtimeShell; target = "/bin/sh"; }
      { source = "${pkgs.coreutils}/bin/mkdir"; target = "/bin/mkdir"; }
      { source = "${pkgs.coreutils}/bin/sleep"; target = "/bin/sleep"; }
      { source = "${pkgs.util-linux}/bin/mount"; target = "/bin/mount"; }
      { source = "${pkgs.kmod}/bin/modprobe"; target = "/bin/modprobe"; }
      { source = init; target = "/init"; }
      { source = "${drivers}/lib/modules"; target = "/lib/modules"; }
    ];
  };

  start = pkgs.writeShellScript "start" ''
    export PATH=${pkgs.lib.makeBinPath [ pkgs.coreutils pkgs.iproute2 pkgs.nftables pkgs.util-linux pkgs.procps ]}
    export SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt
    ${pkgs.lib.optionalString recoverExits "export LF_RULES_CITY_DB=${pkgs.dbip-city-lite.mmdb}"}
    exec ${pkgs.python3}/bin/python3 -I /usr/guest.py ${pkgs.lib.getExe core} ${unbound}/bin/unbound ${pkgs.dns-root-data}/root.key
  '';

  closure = pkgs.closureInfo { rootPaths = [ start pkgs.kmod ]; };
  image = pkgs.runCommand "mihomo-microvm-userspace" {
    nativeBuildInputs = [ pkgs.squashfsTools ];
  } ''
    mkdir -p root/store
    while read -r path; do cp -a "$path" root/store/; done < ${closure}/store-paths
    ln -s ${start} root/start
    cp ${./guest.py} root/guest.py
    cp ${../core_network.py} root/core_network.py
    cp ${./transport.py} root/transport.py
    cp ${./network.py} root/network.py
    cp ${../core_loopback.py} root/loopback.py
    cp ${../listeners.py} root/listeners.py
    cp ${../tun.py} root/tun.py
    mksquashfs root "$out" -comp zstd -Xcompression-level 3 -all-root -noappend -no-progress -processors 2
  '';

in
{
  kernel = "${kernel}/bzImage";
  initrd = "${initrd}/initrd";
  inherit image;
  mkfs = "${pkgs.e2fsprogs}/bin/mkfs.ext4";
  qemu = "${pkgs.qemu_kvm}/bin/qemu-system-x86_64";
}
