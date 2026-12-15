{ config, lib, pkgs, ... }:

let
  cfg = config.services.hermes-agent;
  socket = "/run/hermes-playwright/mcp.sock";
  proxy = import ../../config/network/proxy/env.nix { inherit lib; };
  gostHttp = proxy.gostHttp config.my.machine.ports.gostHttp;
  explicitProxy = !config.my.proxy.transparentApplications;

  # Keep the host network and proxy policy. Only the workspace survives a
  # browser session. The service cannot replace its root-owned mount point.
  playwright = pkgs.writeShellScript "hermes-playwright" ''
    exec ${lib.getExe pkgs.bubblewrap} \
      --unshare-user --unshare-pid --unshare-uts --unshare-ipc \
      --new-session --die-with-parent --cap-drop ALL --clearenv \
      --ro-bind /nix/store /nix/store --proc /proc --dev /dev \
      --tmpfs /tmp --dir /tmp/home --dir /tmp/runtime \
      --ro-bind /etc/resolv.conf /etc/resolv.conf \
      --ro-bind /etc/hosts /etc/hosts --ro-bind /etc/fonts /etc/fonts \
      --ro-bind ${config.security.pki.caBundle} /etc/ssl/certs/ca-certificates.crt \
      --symlink ${pkgs.bash}/bin/bash /bin/sh \
      --symlink ${pkgs.coreutils}/bin/env /usr/bin/env \
      --setenv PATH ${lib.makeBinPath [ pkgs.bash pkgs.coreutils pkgs.gnugrep pkgs.gnused ]} \
      --setenv HOME /tmp/home --setenv XDG_RUNTIME_DIR /tmp/runtime \
      --setenv SSL_CERT_FILE /etc/ssl/certs/ca-certificates.crt --setenv LANG C.UTF-8 \
      --bind ${cfg.workingDirectory} ${cfg.workingDirectory} --chdir ${cfg.workingDirectory} \
      -- ${pkgs.playwright-mcp}/bin/playwright-mcp --headless --isolated --sandbox \
      --executable-path ${pkgs.playwright-driver.browsers}/chromium-${pkgs.playwright-driver.passthru.browsersJSON.chromium.revision}/chrome-linux64/chrome \
      --output-dir ${cfg.workingDirectory}/.playwright-mcp \
      ${lib.optionalString explicitProxy "--proxy-server ${gostHttp}"}
  '';

in
lib.mkIf cfg.enable {
  # Keep the browser out of the gateway's mount namespace. Its protected
  # /proc prevents an unprivileged child from mounting a private procfs.
  services.hermes-agent.settings = {
    agent.disabled_toolsets = [ "browser" ];
    mcp_servers.playwright = {
      command = lib.getExe' pkgs.coreutils "env";
      args = [ "-i" (lib.getExe pkgs.socat) "STDIO" "UNIX-CONNECT:${socket}" ];
    };
  };

  systemd.sockets.hermes-playwright = {
    description = "Hermes Playwright MCP socket";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = socket;
      Accept = true;
      SocketUser = cfg.user;
      SocketMode = "0600";
      RemoveOnStop = true;
    };
  };

  systemd.services."hermes-playwright@" = {
    description = "Isolated Hermes Playwright session";
    serviceConfig = {
      User = cfg.user;
      Group = cfg.group;
      Slice = "hermes.slice";
      ExecStart = playwright;
      StandardInput = "socket";
      StandardOutput = "inherit";
      StandardError = "journal";
      UMask = "0077";
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      ReadWritePaths = [ cfg.workingDirectory ];
      InaccessiblePaths = [ "${cfg.stateDir}/.hermes" ];
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ];
      UnsetEnvironment = proxy.trustOverrideNames;
    };
  };
}
