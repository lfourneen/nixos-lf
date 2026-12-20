{ config, lib, ... }:

let
  ingress = config.my.hardening.hostIngress;
  includesSsh = port:
    let
      match = builtins.match "[[:space:]]*([0-9]+)([[:space:]]*-[[:space:]]*([0-9]+))?[[:space:]]*" (toString port);
    in match != null && lib.toIntBase10 (builtins.elemAt match 0) <= 22
      && lib.toIntBase10 (lib.defaultTo (builtins.elemAt match 0) (builtins.elemAt match 2)) >= 22;

in
{
  imports = [ ./diagnostics/netcenter/netcenter-accounting.nix ];

  assertions = [
    {
      assertion = !config.services.openssh.enable;
      message = "The desktop host does not provide OpenSSH.";
    }
    {
      assertion = !lib.any includesSsh (ingress.tailnet.tcp ++ ingress.lan.tcp)
        && !lib.any (guest: lib.any includesSsh guest.hostTcpPorts) ingress.guests;
      message = "The desktop host does not declare TCP/22 ingress.";
    }
  ];

  # This host trusts its configured subscription sources. Reusable modules and
  # VM fixtures retain the strict option default.
  my.proxy.profileRefreshPolicy = "auto";
  my.proxy.controlledSources = true;
  my.proxy.runtimeRouting = true;
  my.proxy.startupRecoveryFetch = true;
  my.proxy.recoverStrictExit = true;
  my.proxy.recoverApplicationExit = true;
  my.proxy.strictBrowser = true;
  my.proxy.transparentApplications = true;
  my.proxy.subscriptionTrust = "fixed";
  my.proxy.dnsEncryption = "strict";

  # The desktop session starts a saved hotspot explicitly through NetworkManager.
  my.hardening.hotspot.managed = lib.mkDefault true;
  my.hardening.hotspot.tailscaleReplies = lib.mkDefault true;

  # B validates DNSSEC through the core validators and keeps a domestic split:
  # `geosite:cn` uses 360 DoH over a direct connection, everything else the
  # remote-proxied Cloudflare/Google DoH. A validates through Unbound and the
  # same 360 endpoints over DoT.
  my.proxy.localDnssec = true;

  my.proxy.blockedDomainExceptions = [
    # Video APIs and CDN hostnames.
    "www.bilibili.com"
    "api.bilibili.com"
    "bilivideo.com"
    "bilivideo.cn"
    "youtubei.youtube.com"
    "googlevideo.com"

    # The snapshot has more specific entries for these CDN hosts.
    "r2.sn-gxuo03g-3c2l.googlevideo.com"
    "r5.sn-q4flrner.googlevideo.com"

    # Short links used by Bilibili, X and YouTube.
    "b23.tv"
    "t.co"
    "youtu.be"
  ];

  my.proxy.authorizationLeaseSeconds = 60;
  my.proxy.residentChecks = true;
  my.proxy.rulesDomesticProbeUrl = "https://www.bilibili.com/";

  # Cold foreign DNSSEC validation can outlive the module's 12 s probe budget;
  # leave room for the 3 s fake-IP lookups plus the HTTP/TUN checks.
  my.proxy.healthBudgetSeconds = 18;
  my.proxy.delayTestUrl = "https://www.gstatic.com/generate_204";
  my.proxy.delayTestFallbackUrl = "https://cp.cloudflare.com/generate_204";
  my.proxy.applicationProbeUrl = lib.mkIf (config.my.proxy.controlledSources
    && config.my.proxy.transparentApplications && config.my.proxy.remoteOnlyCatchAll)
    (lib.mkDefault "https://connectivitycheck.gstatic.com/generate_204");
  my.proxy.probeDomains = lib.mkIf (config.my.proxy.applicationProbeUrl != null)
    (lib.mkDefault ((import ./proxy/probe-domains.nix) ++ [ "connectivitycheck.gstatic.com" ]));

  # Keep the offline content audit in blocking mode for this host. Reusable
  # modules and VM fixtures retain the warn default.
  my.proxy.subscriptionAudit = "enforce";
  my.proxy.subscriptionAuditAutoApprove = [ "node_identity" "node_authentication" "node_transport" ];
  my.proxy.remoteOnlyCatchAll = true;

  # Subscription hosts overrides are limited to these public time services.
  my.proxy.subscriptionAuditAllowedHosts = {
    "time.android.com" = "17.253.84.125";
    "time.facebook.com" = "17.253.84.125";
  };

  my.proxy.tunProbeName = "connectivity-check.ubuntu.com";
  my.proxy.tunProbeNames = [ "cp.cloudflare.com" config.my.proxy.tunProbeName ];
}
