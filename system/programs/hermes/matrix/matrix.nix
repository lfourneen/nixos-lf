{ config, lib, pkgs, ... }:

let
  cfg = config.services.hermes-agent;
  py = "${pkgs.python3}/bin/python3 -IB";
  webPython = pkgs.python3.withPackages (ps: [ ps.aiohttp ]);
  profilePython = pkgs.python3.withPackages (ps: [ ps.aiohttp ps.pillow ]);
  gate = "${py} ${./gate.py}";
  check = "${gate} check";
  secrets = config.sops.secrets;
  rendered = config.sops.templates;
  sops = "sops-install-secrets.service";
  home = "${cfg.stateDir}/.hermes";
  matrix = "${home}/platforms/matrix";
  legacy = "/persist/var/lib/hermes-matrix";
  bin = pkgs.runCommand "matrix-entrypoints" { } ''
    mkdir "$out"
    cp ${./ingress.py} "$out/ingress.py"
    cp ${./gate.py} "$out/gate.py"
    cp ${./serve.py} "$out/serve.py"
    cp ${./control.py} "$out/control.py"
    cp ${./bot_profile.py} "$out/bot_profile.py"
  '';

  confined = {
    Slice = "untrusted.slice";
    UMask = "0077";
    NoNewPrivileges = true;
    PrivateTmp = true;
    PrivateDevices = true;
    ProtectHome = true;
    ProtectSystem = "strict";
    ProtectKernelModules = true;
    ProtectKernelLogs = true;
    ProtectKernelTunables = true;
    ProtectControlGroups = true;
    RestrictNamespaces = true;
    RestrictSUIDSGID = true;
    CapabilityBoundingSet = "";
    LimitCORE = 0;
    LockPersonality = true;
  };

  gated = {
    ExecCondition = check;
    Restart = "no"; # only the gate retries
    TimeoutStopSec = 5;
    StandardOutput = "null";
    StandardError = "null";
  };

in
{
  environment.systemPackages = [
    (pkgs.writeShellScriptBin "hermes-matrix" ''
      exec ${py} ${bin}/control.py ${config.systemd.package}/bin/systemctl \
        ${config.services.tailscale.package}/bin/tailscale ${secrets.matrix_policy.path} "$@"
    '')
    (pkgs.writeShellScriptBin "hermes-matrix-profile" ''
      export LC_ALL=C.UTF-8 LANGUAGE=C
      exec ${profilePython}/bin/python3 -IB ${bin}/bot_profile.py "$@"
    '')
  ];

  # Initialize once. Reboots and subsequent activations preserve a local close.
  systemd.tmpfiles.rules = [
    "d /var/lib/matrix-gate 0755 root root -"
    "f /var/lib/matrix-gate/phone.json 0644 root root - 1"
  ];

  # Reserve the original UID for the offline archive. No service runs
  # under it and it receives no access to the main Hermes profile.
  users.groups = { conduit = { }; hermes-matrix = { }; matrix-ingress = { }; };
  users.users = lib.genAttrs [ "conduit" "hermes-matrix" "matrix-ingress" ] (name: {
    isSystemUser = true;
    group = name;
  });

  # Reserve the host listener while it is stopped during a transition.
  systemd.slices.user.sliceConfig.SocketBindDeny = [ "tcp:6167" ];
  systemd.slices.hermes.sliceConfig.SocketBindDeny = [ "tcp:6167" ];

  # Manual, one-shot provisioning only. An upgrade must use the live
  # device state. The sealed seed predates all conversations.
  systemd.services.matrix-seed-conduit = {
    description = "Install the initial Conduit database once";
    requires = [ sops ];
    after = [ sops ];
    serviceConfig = confined // {
      Type = "oneshot";
      User = "conduit";
      Group = "conduit";
      PrivateNetwork = true;
      ExecCondition = check;
      LoadCredential = "seed:${secrets.matrix_conduit_seed.path}";
      StateDirectory = "matrix-conduit";
      StateDirectoryMode = "0700";
      ExecStart = "${py} ${./seed.py} conduit.db";
    };
  };

  systemd.services.matrix-seed-hermes = {
    description = "Install a new Matrix device in an unused Hermes profile";
    requires = [ sops ];
    after = [ sops ];
    unitConfig.ConditionPathExists = "!${legacy}";
    serviceConfig = confined // {
      Type = "oneshot";
      User = cfg.user;
      Group = cfg.group;
      PrivateNetwork = true;
      ExecCondition = check;
      LoadCredential = "seed:${secrets.matrix_crypto_seed.path}";
      ReadWritePaths = [ home ];
      ExecStart = "${py} ${./seed.py} new ${matrix}";
    };
  };

  systemd.services.matrix-import-store = {
    description = "Import the existing Matrix device into the main Hermes profile once";
    conflicts = [ "hermes-matrix.service" ];
    after = [ "hermes-matrix.service" ];
    onSuccess = [ "matrix-mode-gate.service" ];
    unitConfig.ConditionPathExists = "!${matrix}";
    serviceConfig = confined // {
      Type = "oneshot";
      PrivateNetwork = true;
      ExecCondition = check;
      CapabilityBoundingSet = "CAP_DAC_READ_SEARCH CAP_SETUID CAP_SETGID";
      ReadWritePaths = [ home ];
      ExecStart = "${py} ${./seed.py} import ${legacy} ${matrix} ${cfg.user}";
    };
  };

  services.matrix-conduit = {
    enable = true;
    secretFile = rendered."matrix-conduit.env".path;
    settings.global = {
      # The real identity is injected from SOPS via CONDUIT_SERVER_NAME.
      server_name = "unconfigured.invalid";
      address = "127.0.0.1";
      port = 6167;
      allow_registration = false;
      allow_federation = false;
      allow_check_for_updates = false;
      allow_encryption = true;
      max_request_size = 20971520;
      allow_room_creation = false;
      trusted_servers = [ ];
      log = "off";
    };
  };

  systemd.services.conduit = {
    aliases = [ "matrix-conduit.service" ];
    wantedBy = lib.mkForce [ ];
    requires = [ sops ];
    after = [ sops "proxy-mode.service" ];
    unitConfig.ConditionFileNotEmpty = "/var/lib/matrix-conduit/conduit.db";
    serviceConfig = confined // gated // {
      Restart = lib.mkForce "no";
      UMask = lib.mkForce "0077";
      DynamicUser = lib.mkForce false;
      PrivateUsers = lib.mkForce false;
      PrivateNetwork = true;
      Group = "conduit";
      ProtectSystem = "strict";
    };
  };

  # The local listener is created in the host namespace. Its only consumer
  # shares Conduit's private network. No other process can reach raw Conduit.
  systemd.sockets.matrix-ingress = {
    wantedBy = lib.mkForce [ ];
    bindsTo = [ "conduit.service" ];
    after = [ "conduit.service" ];
    socketConfig = {
      ListenStream = "127.0.0.1:6167";
      ExecStartPre = check;
    };
  };

  systemd.services.matrix-ingress = {
    description = "Filter Matrix requests from Hermes and Tailscale Serve";
    bindsTo = [ "conduit.service" "matrix-ingress.socket" ];
    after = [ "conduit.service" "matrix-ingress.socket" ];
    unitConfig.JoinsNamespaceOf = "conduit.service";
    serviceConfig = confined // gated // {
      Type = "notify";
      User = "matrix-ingress";
      Group = "matrix-ingress";
      RuntimeDirectory = "matrix-ingress";
      RuntimeDirectoryMode = "0710";
      PrivateNetwork = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" ];
      LoadCredential = "policy:${secrets.matrix_policy.path}";
      ExecStart = "${webPython}/bin/python3 -IB ${bin}/ingress.py";
    };
  };

  systemd.services.matrix-serve = {
    description = "Tailnet HTTPS for the private Matrix room";
    bindsTo = [ "matrix-ingress.service" "tailscaled.service" ];
    after = [ "matrix-ingress.service" "tailscaled.service" ];
    serviceConfig = confined // gated // {
      ExecCondition = "${gate} check-phone";
      SupplementaryGroups = [ "matrix-ingress" ];
      RestrictAddressFamilies = [ "AF_UNIX" ];
      LoadCredential = "domain:${secrets.matrix_domain.path}";
      ExecStart = "${py} ${bin}/serve.py ${config.services.tailscale.package}/bin/tailscale";
    };
  };

  # One gateway, one HOME and one device. Leave the local dashboard up
  # when the proxy lease expires. Only the gate retries a failed gateway.
  systemd.services.hermes-agent = {
    wantedBy = lib.mkForce [ ];
    bindsTo = [ "matrix-ingress.service" ];
    after = [ "matrix-ingress.service" ];
    unitConfig = {
      ConditionFileNotEmpty = "${matrix}/store/crypto.db";
      ConditionPathExists = "${matrix}/.initialized";
    };
    serviceConfig = gated // {
      Restart = lib.mkForce "no";
      UMask = lib.mkForce "0077";
      LimitCORE = 0;
      UnsetEnvironment = [ "MATRIX_PROXY" "MATRIX_ALLOW_ALL_USERS" ];
      EnvironmentFile = [ rendered."hermes-matrix.env".path ];
      ExecStartPre = lib.mkAfter [ "${pkgs.coreutils}/bin/test -s ${home}/SOUL.md" ];

      # The existing profile owns logs/ and can create logs/curator.
      BindPaths = map (name: "/dev/null:${home}/logs/${name}.log") [ "agent" "errors" "gateway" ];

      # Hermes treats SIGINT as an intentional stop and records a clean
      # shutdown. SIGTERM without its CLI marker reports a gateway crash.
      KillSignal = "SIGINT";
      TimeoutStopSec = 20;
    };
  };

  systemd.services.matrix-mode-gate = {
    description = "Reconcile Matrix with the authorized proxy mode";

    # A burst of atomic state replacements must not permanently disarm the
    # path unit. The services being reconciled retain their own start limits.
    startLimitIntervalSec = 0;
    after = [ "proxy-mode.service" sops ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = confined // {
      Type = "oneshot";
      CapabilityBoundingSet = "CAP_DAC_READ_SEARCH";
      ExecStart = "${gate} apply ${config.systemd.package}/bin/systemctl";
      RestrictAddressFamilies = [ "AF_UNIX" ];
    };
  };

  systemd.paths.matrix-mode-gate = {
    wantedBy = [ "multi-user.target" ];
    pathConfig.PathChanged = "/run/proxy-mode/state.json";
  };

  systemd.timers.matrix-mode-gate = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "30s";
      OnUnitActiveSec = "30s";
      AccuracySec = "1s";
    };
  };
}
