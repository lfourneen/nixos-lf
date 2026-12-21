{ pkgs, config, lib, ... }:

let
  desktopUser = config.my.machine.desktopUser;
  desktopUid = config.users.users.${desktopUser}.uid;
  guiData = config.my.proxy.legacyProfileDirectory;

  stageSettings = pkgs.writeText "mihomo-stage-settings.json" (builtins.toJSON {
    gui_data = guiData;
    source_root = if config.my.proxy.controlledSources then config.my.proxy.sourceRoot else null;
    renderer_settings = if config.my.proxy.controlledSources then config.my.proxy.sourceRendererSettings else null;
    desktop_uid = desktopUid;
    core_uid = config.my.machine.uids.mihomoCore;
    core_unit = config.my.proxy.coreUnit;
    runtime = "/run/mihomo-core";
    state = "/run/proxy-mode";
    refresh_policy = config.my.proxy.profileRefreshPolicy;
    preserve_exits = config.my.proxy.runtimeRouting && config.my.proxy.controlledSources
      && (config.my.proxy.recoverStrictExit || config.my.proxy.recoverApplicationExit);
    refresh_failure_grace_seconds = config.my.proxy.profileRefreshFailureGraceSeconds;
    systemctl = "${pkgs.systemd}/bin/systemctl";
    audit_policy = config.my.proxy.subscriptionAudit;
    audit_auto_approve = config.my.proxy.subscriptionAuditAutoApprove;
    audit_python = "${pkgs.python3.withPackages (p: [ p.pyyaml ])}/bin/python3";
    audit_tool = "${./subscription_audit.py}";
    readiness_tool = "${../../../config/network/proxy/state.py}";
    state_max_age = config.my.proxy.stateMaxAgeSeconds;
    verification_max_age = config.my.proxy.verificationMaxAgeSeconds;
    require_tun = config.my.proxy.tunMode;

    routing_state = if config.my.proxy.runtimeRouting then "/run/proxy-mode/routing.json" else null;
    audit_settings = if config.my.proxy.runtimeRouting then "/run/proxy-mode/routing-active/audit.json" else pkgs.writeText "subscription-audit-settings.json" (builtins.toJSON {
      strict_semantics = config.my.proxy.controlledSources;
      subscription_trust = config.my.proxy.subscriptionTrust;
      sensitive_domains = config.my.proxy.sensitiveDomains;
      allowed_hosts = config.my.proxy.subscriptionAuditAllowedHosts;
      allowed_server_cidrs = config.my.proxy.subscriptionAuditServerCidrs;
      protected_routes = config.my.proxy.subscriptionAuditProtectedRoutes;
    });

    data = "/var/lib/mihomo-core";
    setpriv = "${pkgs.util-linux}/bin/setpriv";
    yq = "${pkgs.yq-go}/bin/yq";
    snapshot_tool = "${./mihomo-stage.py}";
    managed_core = lib.getExe config.my.proxy.managedCore;
    managed_policy = config.my.proxy.activeManagedPolicy;
  });

in
{
  options.my.proxy = {
    stageSettings = lib.mkOption {
      type = lib.types.path;
      internal = true;
    };

    coreLauncher = lib.mkOption {
      type = lib.types.path;
      internal = true;
    };

    coreUnit = lib.mkOption {
      type = lib.types.str;
      default = "mihomo.service";
      readOnly = true;
      internal = true;
    };

    desktopIdentity = lib.mkOption {
      type = lib.types.attrs;
      internal = true;
    };

    legacyProfileDirectory = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      internal = true;
      description = "Explicit user-owned profile directory for legacy integration fixtures.";
    };
  };

  config = {
    assertions = [{
      assertion = config.my.proxy.controlledSources || (guiData != null && lib.hasPrefix "/" guiData);
      message = "Managed Mihomo requires registered sources or an explicit legacy profile directory.";
    }];

    my.proxy = {
      inherit stageSettings;
      coreLauncher = lib.getExe config.my.proxy.managedCore;
      desktopIdentity = {
        name = desktopUser;
        uid = desktopUid;
        home = config.users.users.${desktopUser}.home;
        inherit guiData;
      };
    };
  };
}
