{ config, lib, pkgs, ... }:

let
  desktopUser = config.my.machine.desktopUser;
  hermesUser = config.services.hermes-agent.user;
in

{
  # Profiling (with sysprof)
  services.sysprof.enable = true;

  # Fstrim
  services.fstrim = {
    enable = true;
    interval = "weekly";
  };

  # Ananicy
  services.ananicy = {
    enable = true;
    package = pkgs.ananicy-cpp;

    # ananicy-cpp ships no rules; use the CachyOS set.
    rulesProvider = pkgs.ananicy-rules-cachyos;
  };

  # WireShark
  programs.wireshark = {
    enable = true;
    package = pkgs.unstable.wireshark;

    # No standing capture capability: the grant lets any process running as lfour
    # read the uplink and the TUN with no password prompt. Capture stays explicit:
    # `sudo dumpcap -i <iface> ...`.
    dumpcap.enable = false;
    usbmon.enable = false;
  };

  # KMSCon
  services.kmscon = {
    enable = true;
    config = {
      font-name = "Maple Mono NF CN";
      font-engine = "pango";
      font-size = 12;
    };
  };

  services.comfyui = {
    enable = true;
    package = pkgs.comfyui;
    listen = [ "127.0.0.1" "::1" ];
    port = 8188;
    dataDir = "/var/lib/comfyui";
    extraPackages = ps: [ ps.comfyui-manager ];
    extraArgs = [ "--enable-manager" ];
  };

  # Group traverse only; StateDirectoryMode is re-applied on every start.
  users.groups.comfyui.members = [ desktopUser hermesUser ];
  systemd.services.comfyui.serviceConfig = {
    Slice = "untrusted.slice";
    StateDirectoryMode = lib.mkForce "0710";
  };

  # Firmware Updates
  services.fwupd.enable = true;

  # CUPS printing
  services.printing.enable = true;

  environment.systemPackages = with pkgs; [
    mpc
    sysprof
  ];
}
