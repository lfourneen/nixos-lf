{ config, lib, ... }:

let
  tailscalePort = config.my.hardening.tailscale.ingressPort;
  ports = (import ../lib/reserved-ports.nix {
    inherit lib;
    inherit (config.my.machine) ports;
    sourceRecovery = config.my.proxy.runtimeRouting;
    privateSplit = config.my.proxy.privateSplitDns != { };
  })
    ++ lib.optional (tailscalePort != null) "udp:${toString tailscalePort}";

  infrastructure = [
    "mihomo-core-localhost" "mihomo-core-loopback" "mihomo-dns-application"
    "mihomo-dns-infrastructure" "mihomo-dns-identity" "mihomo-source-recovery-dns" "mihomo-strict" "dhcpcd" "gost-relay"
    "proxy-real-dns" "mihomo-real-dns"
    "socket-guest-dns" "dns-private-split" "unbound" "unbound-infrastructure" "nscd" "wpa_supplicant" "clamav-freshclam"
  ];

  protected = [
    "mpd" "hermes-user-profile-seed"
    "home-manager-${config.my.machine.desktopUser}"
  ];

  covered = service: let
    slice = service.serviceConfig.Slice or "system.slice";
    deny = service.serviceConfig.SocketBindDeny or [ ];
    inherited = config.systemd.slices.${lib.removeSuffix ".slice" slice}.sliceConfig.SocketBindDeny or [ ];
  in lib.all (p: builtins.elem p (deny ++ inherited)) ports;

  # An empty User= resets to the default account. DynamicUser= can make that
  # account a transient user, which also needs the reserved-port restrictions.
  rootService = service:
    let user = service.serviceConfig.User or "";
    in user == "root" || (user == "" && (service.serviceConfig.DynamicUser or false) == false);

in
{
  systemd.slices.untrusted.sliceConfig.SocketBindDeny = ports;
  systemd.services = lib.genAttrs protected (_: {
    serviceConfig.Slice = "untrusted.slice";
  });

  assertions = lib.mapAttrsToList (name: service: {
    assertion = rootService service
      || builtins.elem name infrastructure || covered service;
    message = "Review network bind policy for system service ${name}: use untrusted.slice or explicitly review its infrastructure listeners.";
  }) config.systemd.services;
}
