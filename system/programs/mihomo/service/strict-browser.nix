{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  settings = identity: pkgs.writeText "strict-browser-relay.json" (builtins.toJSON {
    identityPort = if identity then config.my.machine.ports.mihomoIdentity else null;
    stateModule = ../../../config/network/proxy/state.py;
    port = config.my.machine.ports.mihomoStrict;
    coreUid = config.my.machine.uids.mihomoCore;
    maxAge = p.stateMaxAgeSeconds;
    verificationMaxAge = p.verificationMaxAgeSeconds;
    sourceAddress = if p.coreNetns then p.coreTopology.host4 else "127.0.0.1";
    observer = if p.coreNetns then p.coreTopology.strictObserver else null;
    observerModule = ../../../config/network/proxy/core_network.py;
  });

  inlets = [ "mihomo-strict" ] ++ lib.optional p.runtimeRouting "mihomo-identity";
in
{
  config = lib.mkIf p.strictBrowser {
    assertions = [{ assertion = p.controlledSources; message = "Strict browser inlet requires deterministic controlled-source routing."; }];
    systemd.sockets = lib.genAttrs inlets (name: {
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/${name}/proxy.sock";
        SocketMode = "0600";
        SocketUser = config.my.machine.desktopUser;
        DirectoryMode = "0755";
        RemoveOnStop = true;
      };
    });

    systemd.services = lib.genAttrs inlets (name: {
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 -I ${../../../../home/programs/firefox/network.py} host ${settings (name == "mihomo-identity")}";
        Slice = lib.mkIf (name == "mihomo-identity") "untrusted.slice";
        User = "gost";
        Group = "gost";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        RestrictAddressFamilies = [ "AF_INET" "AF_UNIX" ];
        IPAddressDeny = "any";
        IPAddressAllow = [ "localhost" ] ++ lib.optionals p.coreNetns
          (let t = p.coreTopology; in [ t.host4 t.core4 ]);
        MemoryMax = "128M";
        TasksMax = 64;
        Restart = "on-failure";
      };
    }) // lib.optionalAttrs p.runtimeRouting {
      mihomo = {
        wants = [ "mihomo-identity-health.service" ];
      };
      mihomo-identity-health = {
        unitConfig.ConditionPathExists = "/run/mihomo-core/chain/mihomo.yaml";
        bindsTo = [ "mihomo-core-network.service" ];
        after = [ "mihomo-core-network.service" ];
        serviceConfig = {
          ExecStart = "${pkgs.python3}/bin/python3 -I ${./identity_probe.py} ${pkgs.curl}/bin/curl ${toString config.my.machine.ports.mihomoIdentity} ${lib.escapeShellArg p.delayTestUrl}";
          NetworkNamespacePath = p.coreTopology.namespacePath;
          DynamicUser = true;
          Slice = "untrusted.slice";
          RuntimeDirectory = "mihomo-identity-health";
          RuntimeDirectoryMode = "0755";
          UMask = "0022";
          NoNewPrivileges = true;
          CapabilityBoundingSet = "";
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateDevices = true;
          PrivateTmp = true;
          RestrictAddressFamilies = [ "AF_INET" "AF_UNIX" ];
          IPAddressDeny = "any";
          IPAddressAllow = [ "localhost" ];
          Restart = "on-failure";
          RestartSec = 3;
        };
      };
    };
  };
}
