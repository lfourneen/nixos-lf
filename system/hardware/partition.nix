{pkgs, lib, config, ...}:

{
  # File system
  fileSystems."/persist".neededForBoot = true;

  # Impermanence
  environment.persistence."/persist" = {
    hideMounts = true;

    directories = [
      # Suggested subdirectory breakdown
      "/etc/NetworkManager/system-connections"
      "/etc/nixos"
      "/etc/waydroid-extra"

      # If use SSH: ONLY if host keys are persisted instead of sops-managed
      # (default with ssh.nix = sops host key, so nothing here is needed;
      #  "/etc/ssh" recursively persists all host keys — no extra file entries)
      #"/etc/ssh"

      "/var/lib/AccountsService"
      "/var/lib/bluetooth"
      "/var/lib/chrony"
      "/var/lib/comfyui"
      "/var/lib/cups"
      "/var/lib/dns-upstream"
      "/var/lib/hermes"
      { directory = "/var/lib/hermes-containers"; user = "hermes-containers"; group = "hermes-containers"; mode = "0700"; }
      "/var/lib/lastlog"
      { directory = "/var/lib/matrix-conduit"; user = "conduit"; group = "conduit"; mode = "0700"; }
      "/var/lib/matrix-gate"
      "/var/lib/NetworkManager"
      { directory = "/var/lib/netsec-dns-profiles"; mode = "0700"; }
      { directory = "/var/lib/network-identity"; mode = "0700"; }
      "/var/lib/nixos"
      "/var/lib/power-profiles-daemon"
      "/var/lib/systemd/backlight"
      "/var/lib/systemd/coredump"
      "/var/lib/systemd/linger"
      "/var/lib/tailscale"
      "/var/lib/unbound"
      "/var/lib/upower"
      "/var/log"
    ] ++ lib.optionals config.my.proxy.controlledSources [
      { directory = config.my.proxy.sourceRoot; mode = "0700"; }
    ]
      ++ lib.optional (config.systemd.services.unbound-infrastructure.enable or false) {
        directory = "/var/lib/unbound-infrastructure";
        user = "unbound-infrastructure";
        group = "unbound-infrastructure";
        mode = "0700";
      }
      ++ lib.optional config.my.hardening.hotspot.managed {
        directory = "/var/lib/hotspot-client-control";
        user = "hotspot-client-control";
        group = "hotspot-client-control";
        mode = "0700";
      }
      ++ lib.optional config.my.hardening.wired.persistDhcpIdentity "/var/lib/dhcpcd";

    files = [
      "/etc/machine-id"
      "/var/lib/systemd/random-seed"
    ];
  };

  boot.kernelParams = [
    "dm_mod.dm_mq_queue_depth=2048"
  ];

  boot.initrd.availableKernelModules = [ "tpm" "tpm_tis" "tpm_crb" ];

  boot.initrd.systemd.extraBin = {
    cryptsetup = "${pkgs.cryptsetup}/bin/cryptsetup";
    tpm2_pcrread = "${pkgs.tpm2-tools}/bin/tpm2_pcrread";
  };

  # ---------------------------------------------------------------------------
  # Hibernation (suspend-to-disk) is currently DISABLED. To enable it later:
  #   1) uncomment boot.resumeDevice below (LUKS swap mapper from disko.nix)
  #   2) security.nix: security.protectKernelImage = false;  # it adds "nohibernate"
  #   3) misc.nix: zramSwap.enable = false; boot.zswap.enable = true;
  #      (zram lives in RAM and cannot hold a hibernation image; zswap can)
  # Suspending to RAM (s2idle/S3) is already enabled and NOT affected by this.
  # ---------------------------------------------------------------------------
  # boot.resumeDevice = "/dev/mapper/enc-swap";

  environment.systemPackages = with pkgs; [
    btrfs-progs
    disko
    tpm2-tools
  ];
}

