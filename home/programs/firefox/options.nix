{ config, lib, osConfig ? { }, ... }:

{
  imports = [ (lib.mkRenamedOptionModule [ "my" "firefox" "requireProxy" ] [ "my" "firefox" "dailyRequireProxy" ]) ];

  options.my.firefox.dailyRequireProxy = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Run Firefox without host IP networking, using only the B-only remote proxy Unix relay. Refuses A/C and DIRECT selections.";
  };

  options.my.firefox.isolateMachineId = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Use separate machine IDs for the identity and temporary portal browsers.";
  };

  options.my.firefox.nvidiaAcceleration = lib.mkOption {
    type = lib.types.bool;
    default = osConfig.hardware.nvidia.enabled or false;
    description = ''
      Expose the NVIDIA graphics device nodes and the matching DRM primary
      nodes inside the outer sandbox. Defaults to the NixOS NVIDIA driver
      selection. Disabling this keeps render-node-only device access, which
      can require software rendering on NVIDIA. Gecko sandboxes stay enabled.
    '';
  };

  options.my.firefox.networkPath = lib.mkOption {
    type = lib.types.enum [ "http-proxy" "transparent" ];
    default = if (osConfig.my.proxy.transparentApplications or false) && !config.my.firefox.dailyRequireProxy
      then "transparent" else "http-proxy";
    description = ''
      HTTP proxy preserves the Gost inlet and delegates target resolution.
      Transparent uses system DNS and the host's managed TUN/firewall path,
      enabling native HTTPS-RR/ECH discovery in Firefox. Requires TUN mode;
      it is an explicit generation-wide choice, never a proxy-error fallback.
    '';
  };

  options.my.firefox.videoSiteCompat = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = ''
      Allow daily Firefox to send an origin-only Referer on cross-origin
      requests when permitted by the page's referrer policy. This applies
      to all sites in daily Firefox. Some media CDNs require this header.
    '';
  };

  options.my.firefox.windowsUserAgentDomains = lib.mkOption {
    type = lib.types.listOf (lib.types.strMatching
      "([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?");
    default = [ ];
    description = ''
      Exact hostnames where daily Firefox presents a Windows Firefox user
      agent and navigator platform. Configuring any hostname enables Resist
      Fingerprinting for daily Firefox so these overrides stay scoped to the
      listed hosts.
    '';
  };
}
