# Exercise the generated units and private network without a tailnet or real credentials.
{ self }:

let
  pkgs = self.nixosConfigurations.lfour.pkgs;

  cfg = self.nixosConfigurations.lfour.config.services.hermes-agent;
  common = import "${self.inputs.hermes-agent.outPath}/nix/moduleCommon.nix" { inherit (pkgs) lib; };
  python = "${(common.effectivePackage cfg).hermesVenv}/bin/python3";

  checkHome = pkgs.writeText "matrix-check-home.py" ''
    import json, os, pwd, yaml
    from pathlib import Path
    from agent.prompt_builder import load_soul_md
    from gateway.platforms.base import resolve_proxy_url
    from tools.toolsets import _get_platform_tools
    from tools.terminal_tool import terminal_tool
    home = Path(os.environ["HERMES_HOME"])
    assert home == Path("/var/lib/hermes/.hermes")
    assert Path.cwd() == home.parent / "workspace"
    assert os.geteuid() == pwd.getpwnam("hermes").pw_uid != 0
    assert "persona-fixture" in load_soul_md()
    assert not resolve_proxy_url(platform_env_var="MATRIX_PROXY")
    assert (home/"memories/USER.md").read_text() == "existing profile"
    assert (home/"memories/MEMORY.md").read_text() == "existing memory"
    assert (home/".env").is_symlink()
    assert (home/".env").read_text().strip() == "DEEPSEEK_API_KEY=offline"
    assert os.environ["DEEPSEEK_API_KEY"] == "offline"
    config = yaml.safe_load((home/"config.yaml").read_text())
    assert config["memory"]["memory_enabled"] and config["memory"]["user_profile_enabled"]
    tools = _get_platform_tools(config, "matrix")
    servers = {"fetch", "nixos", "context7", "open-websearch", "playwright"}
    assert set(config["mcp_servers"]) == servers
    assert {"memory", "file", "terminal"} | servers <= tools, tools
    assert "browser" not in tools
    assert all((home/"logs"/log).is_char_device() for log in ("agent.log", "errors.log", "gateway.log"))
    assert config["terminal"]["backend"] == "local"
    result = json.loads(terminal_tool("nix-shell -p bc --run 'echo 6*7 | bc'", timeout=60))
    assert result.get("exit_code") == 0 and "42" in result["output"].splitlines(), result
    doc = json.loads(terminal_tool("echo fixture | pandoc -f markdown -o sample.docx && pandoc sample.docx -t plain"))
    assert doc.get("exit_code") == 0 and "fixture" in doc["output"], doc
  '';

  prepare = pkgs.writeText "matrix-test-state.py" ''
    import json, logging, os, pathlib, sys, time
    p = pathlib.Path("/run/proxy-mode")
    p.mkdir(exist_ok=True)
    mode = sys.argv[1]
    if mode == "setup":
        sys.path.insert(0, "${../../system/programs/hermes/matrix}")
        import bootstrap
        logging.disable(logging.CRITICAL)
        os.umask(0o077)
        os.environ.update(HOME="/dev/shm", HERMES_HOME="/dev/shm/.hermes", TMPDIR="/dev/shm")
        (bootstrap.ROOT / "db").mkdir()
        data = bootstrap.provision("${pkgs.matrix-conduit}/bin/conduit", "owner", {
            "addresses": ["100.64.1.2", "fd7a::2"], "login": "owner@example.test"})
        for key in ("domain", "policy", "conduit_seed", "crypto_seed", "owner_password"):
            (p / key).write_text(data["matrix_" + key])
        for key in ("matrix_user_id", "matrix_access_token"):
            pathlib.Path("/run/secrets", key).write_text(data[key])
        (p/"env").write_text("CONDUIT_SERVER_NAME=matrix.test\n")
        (p/"bot").write_text("\n".join([
            "MATRIX_HOMESERVER=http://127.0.0.1:6167",
            "MATRIX_E2EE_MODE=required",
            "MATRIX_DEVICE_ID=" + bootstrap.DEVICE,
            "MATRIX_USER_ID=" + data["matrix_user_id"],
            "MATRIX_ACCESS_TOKEN=" + data["matrix_access_token"],
            "MATRIX_RECOVERY_KEY=" + data["matrix_recovery_key"],
            "MATRIX_ALLOWED_USERS=" + data["matrix_owner"],
            "MATRIX_ALLOWED_ROOMS=" + data["matrix_room"],
            "MATRIX_HOME_ROOM=" + data["matrix_room"],
            "MATRIX_REQUIRE_MENTION=false",
            "MATRIX_REACTIONS=false",
            "MATRIX_AUTO_THREAD=false",
        ]) + "\n")
    elif mode == "profile":
        import asyncio
        from aiohttp import ClientSession, UnixConnector

        async def check_profile():
            policy = json.loads((p/"policy").read_text())
            headers = {"X-Forwarded-Host": "matrix.test", "X-Forwarded-Proto": "https",
                       "Tailscale-User-Login": "owner@example.test", "X-Forwarded-For": "100.64.1.2"}
            base = "http://localhost/_matrix/client/"
            socket = UnixConnector(path="/run/matrix-ingress/tail.sock")
            async with ClientSession(connector=socket, headers=headers) as phone:
                async with phone.post(base + "v3/login", json={
                        "type": "m.login.password", "identifier": {"type": "m.id.user", "user": policy["owner"]},
                        "password": (p/"owner_password").read_text()}) as r:
                    assert r.status == 200
                    phone.headers["Authorization"] = "Bearer " + (await r.json())["access_token"]
                async with phone.get(base + "v3/profile/" + policy["bot"]) as r:
                    data = await r.json()
                    assert data["displayname"] == "\u5c0f\u8d6b\u30fb\u304b\u306a\u30fb\ud55c\uae00"
                    assert data["avatar_url"].startswith("mxc://matrix.test/")
                async with phone.get(base + "v1/media/download/" + data["avatar_url"][6:]) as r:
                    assert r.status == 200 and (await r.read()).startswith(b"\x89PNG")

        asyncio.run(check_profile())
    elif mode == "replace-phone":
        policy = json.loads((p/"policy").read_text())
        policy["addresses"] = ["100.64.1.3", "fd7a::3"]
        (p/"policy").write_text(json.dumps(policy))
    elif mode == "two-phones":
        policy = json.loads((p/"policy").read_text())
        login = policy.pop("login")
        policy["devices"] = [
            {"login": login, "addresses": policy.pop("addresses")},
            {"login": login, "addresses": ["100.64.1.4", "fd7a::4"]},
        ]
        (p/"policy").write_text(json.dumps(policy))
        (p/"dual").touch()
    elif mode == "missing":
        (p/"state.json").unlink(missing_ok=True)
    else:
        identity = dict(routing_epoch=6, policy_version=17)
        boot = pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        expiry = time.clock_gettime(time.CLOCK_BOOTTIME) + (240 if mode != "expired" else -1)
        (p/"authorization.json").write_text(json.dumps(dict(boot_id=boot, until=expiry, **identity)))
        content = json.dumps(dict(mode="proxy" if mode == "expired" else mode, **identity))
        (p/"next").write_text("{" if mode == "invalid" else content)
        (p/"next").replace(p/"state.json")
  '';

  tail = pkgs.writeShellScriptBin "tailscale" ''
    case "$*" in
      "status --json")
        online=true
        phone=2
        if [ -e /run/proxy-mode/offline ]; then online=false; fi
        if [ -e /run/proxy-mode/revoked ]; then phone=3; fi
        peers='{"key":{"UserID":1,"Online":true,"Active":true,"TailscaleIPs":["100.64.1.'"$phone"'","fd7a::'"$phone"'"]}}'
        if [ -e /run/proxy-mode/dual ]; then
          peers='{"app":{"UserID":1,"Online":false,"Active":false,"TailscaleIPs":["100.64.1.3","fd7a::3"]},"vpn":{"UserID":1,"Online":true,"Active":true,"TailscaleIPs":["100.64.1.4","fd7a::4"]}}'
        fi
        echo '{"BackendState":"Running","Self":{"DNSName":"matrix.test.","Online":'"$online"'},"CurrentTailnet":{"MagicDNSEnabled":true},"CertDomains":["matrix.test"],"User":{"1":{"LoginName":"owner@example.test"}},"Peer":'"$peers"'}'
        ;;
      "serve status --json"|"funnel status --json")
        if [ -e /run/matrix-serve/serving ]; then
          echo '{"Foreground":{"session":{"TCP":{"443":{"HTTPS":true}},"Web":{"matrix.test:443":{"Handlers":{"/":{"Proxy":"unix:/run/matrix-ingress/tail.sock"}}}}}}}'
        else
          echo '{}'
        fi
        ;;
      "serve --https=443 unix:/run/matrix-ingress/tail.sock")
        : > /run/matrix-serve/serving
        exec ${pkgs.coreutils}/bin/sleep infinity ;;
      *) exit 1 ;;
    esac
  '';

in
pkgs.testers.runNixOSTest {
  name = "hermes-matrix-gate";
  node.specialArgs.inputs = self.inputs;

  nodes.machine = { lib, ... }: {
    imports = [
      ../../system/config/machine.nix
      self.inputs.hermes-agent.nixosModules.default
      ../../system/programs/hermes/hermes.nix
      ../../system/programs/hermes/playwright.nix
      ../../system/programs/hermes/matrix
    ];
    options.sops = lib.mkOption { type = lib.types.attrs; };
    options.my.proxy.transparentApplications = lib.mkEnableOption "transparent routing";
    options.my.proxy.fakeIpNet = lib.mkOption { type = lib.types.str; default = "198.18.0.0/16"; };
    config = {
      system.stateVersion = "26.11";
      virtualisation.memorySize = 3072;
      virtualisation.additionalPaths = [ pkgs.bc pkgs.stdenv pkgs.bashInteractive ];
      nix.enable = true;
      nix.settings.substituters = lib.mkForce [ ];
      environment.systemPackages = [ pkgs.curl pkgs.iproute2 ];
      services.hermes-agent = {
        extraPackages = lib.mkForce [ pkgs.pandoc ];
      };
      services.tailscale.package = tail;

      sops = {
        templates."hermes.env".path = "/run/secrets/rendered/hermes.env";
        templates."hermes-matrix.env".path = "/run/proxy-mode/bot";
        templates."matrix-conduit.env".path = "/run/proxy-mode/env";
        secrets = {
          matrix_policy.path = "/run/proxy-mode/policy";
          matrix_domain.path = "/run/proxy-mode/domain";
          matrix_conduit_seed.path = "/run/proxy-mode/conduit_seed";
          matrix_crypto_seed.path = "/run/proxy-mode/crypto_seed";
        };
      };
      systemd.tmpfiles.rules = [
        "d /run/secrets/rendered 0755 root root -"
        "f /run/secrets/rendered/hermes.env 0400 hermes hermes - DEEPSEEK_API_KEY=offline"
        "f /run/secrets/rendered/SOUL.md 0400 hermes hermes - persona-fixture"
      ];
      systemd.services = lib.genAttrs [ "tailscaled" "sops-install-secrets" ] (_: {
        wantedBy = [ "multi-user.target" ];
        serviceConfig.ExecStart = "${pkgs.coreutils}/bin/sleep infinity";
      }) // {
        matrix-serve.serviceConfig.RuntimeDirectory = "matrix-serve";
        hermes-agent.serviceConfig.StandardError = lib.mkForce "journal";
        hermes-agent.preStart = lib.mkAfter ''
          if [ ! -e "$HERMES_HOME/tested" ]; then
            ${python} -B ${checkHome}
            touch "$HERMES_HOME/tested"
          fi
        '';
      };
    };
  };

  testScript = ''
    import time
    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.wait_for_unit("matrix-mode-gate.path")
    machine.wait_for_unit("hermes-backend")
    dashboard = machine.succeed("systemctl show -p MainPID --value hermes-backend")
    def mode(value):
        machine.succeed("${pkgs.python3}/bin/python3 ${prepare} " + value)

    def closed():
        machine.wait_until_succeeds("! systemctl is-active --quiet conduit.service matrix-ingress.socket matrix-ingress.service matrix-serve.service hermes-agent.service", timeout=35)
        machine.wait_until_succeeds("systemctl show hermes-agent -p ActiveState --value | grep -x inactive", timeout=25)
        machine.fail("curl -fsS --max-time 2 http://127.0.0.1:6167/_matrix/client/versions")
        assert machine.succeed("systemctl show -p MainPID --value hermes-backend") == dashboard

    def opened():
        machine.succeed("systemctl is-active --quiet matrix-mode-gate.path")
        for unit in ("conduit", "matrix-ingress", "hermes-agent", "matrix-serve"):
            machine.wait_until_succeeds("systemctl is-active --quiet " + unit + ".service", timeout=40)
        machine.wait_until_succeeds("curl -fsS --max-time 3 http://127.0.0.1:6167/_matrix/client/versions | grep simplified_msc3575")
        machine.fail("curl -fsS --max-time 2 http://127.0.0.1:6167/_matrix/client/v3/account/whoami")

    machine.succeed("unshare -n sh -c 'ip link set lo up && ${python} -B ${prepare} setup'")
    closed()
    mode("proxy")
    home = "/var/lib/hermes/.hermes"
    machine.succeed(f"printf 'existing profile' > {home}/memories/USER.md; "
                    f"printf 'existing memory' > {home}/memories/MEMORY.md; "
                    f"chown hermes:hermes {home}/memories/*.md")
    machine.succeed("systemctl start matrix-seed-hermes")
    closed()
    machine.fail("systemctl start matrix-seed-hermes")
    machine.succeed("systemctl reset-failed matrix-seed-hermes; systemctl start matrix-seed-conduit; systemctl start matrix-mode-gate")
    opened()
    # Active alone also passes when the launcher dies during home initialization.
    # A retained state file must belong to the currently running process.
    def connected():
        machine.wait_until_succeeds(
            "systemctl is-active --quiet hermes-agent && "
            "${pkgs.jq}/bin/jq -e --arg pid $(systemctl show hermes-agent -p MainPID --value) "
            "'(.pid | tostring) == $pid and .platforms.matrix.state == \"connected\"' /var/lib/hermes/.hermes/gateway_state.json", timeout=85)

    connected()
    # No real sudo, user profiles or credentials. Check the installed
    # operator command, including its unprivileged image decoder.
    command = "SUDO_UID=$(id -u nobody) hermes-matrix-profile"
    machine.succeed("echo iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII= | base64 --decode > /tmp/avatar.png; chmod 0644 /tmp/avatar.png")
    machine.fail("su -s /bin/sh hermes -c 'hermes-matrix-profile --name denied'")
    machine.fail(command + " --picture /run/proxy-mode/crypto_seed </dev/null")
    machine.succeed("truncate -s 20971521 /tmp/oversize.png; chmod 0644 /tmp/oversize.png")
    # Exercise the actual TTY prompts. No partial update or upload until
    # both replacements pass validation.
    reply = machine.succeed(
        "printf '\u5c0f\u8d6b\u30fb\u304b\u306a\u30fb\ud55c\uae00\\n/tmp/avatar.png\\n' | ${pkgs.util-linux}/bin/script -qec \"" +
        command + " --name " + "\u6f22" * 33 + " --picture /tmp/oversize.png\" /dev/null", timeout=30)
    assert "32" in reply and "20 MiB" in reply
    assert reply.count("Enter a new") == 2
    machine.succeed("mv /tmp/avatar.png /tmp/original-moved.png")
    machine.fail(command + " --name denied --picture /tmp/oversize.png </dev/null")
    machine.succeed("${python} -B ${prepare} profile")
    tail = ("curl -fsS --max-time 3 --unix-socket /run/matrix-ingress/tail.sock "
            "-H 'X-Forwarded-Host: matrix.test' -H 'X-Forwarded-Proto: https' "
            "-H 'Tailscale-User-Login: owner@example.test' http://localhost/_matrix/client/versions ")
    machine.succeed(tail + "-H 'X-Forwarded-For: 100.64.1.2'")
    machine.fail(tail + "-H 'X-Forwarded-For: 100.64.1.3'")
    for state in ("direct", "blocked", "invalid", "unknown", "missing", "expired"):
        mode(state)
        closed()
        mode("proxy")
        opened()
    connected()
    machine.succeed("${python} -B ${prepare} profile")
    with subtest("local close during a coordination outage and a phone replacement"):
        gateway = machine.succeed("systemctl show -p MainPID --value hermes-agent")
        machine.fail("su -s /bin/sh hermes -c 'hermes-matrix off'")
        machine.fail("su -s /bin/sh hermes -c 'echo 0 > /var/lib/matrix-gate/phone.json'")
        assert "Phone access enabled" in machine.succeed("su -s /bin/sh hermes -c 'hermes-matrix status'")
        # Leave an authenticated-source upload unfinished on a live connection.
        machine.succeed("${pkgs.python3}/bin/python3 ${./matrix-phone-connection.py} >/tmp/result 2>&1 &")
        machine.wait_until_succeeds("test -e /tmp/connected")
        start = time.monotonic()
        def event(label):
            print(f"Matrix +{time.monotonic() - start:.3f}s {label}")
        machine.succeed("touch /run/proxy-mode/offline")
        event("coordination lost")
        info = machine.succeed("hermes-matrix doctor")
        assert "Coordination unconfirmed" in info and "Matched phone online active" in info, info
        assert "Matrix HTTPS configured" in info and "Funnel off" in info, info
        assert "matrix.test" not in info and "100.64" not in info and "owner@" not in info
        event("warning with active phone")
        machine.succeed("hermes-matrix off")
        machine.wait_until_succeeds("test -e /tmp/disconnected", timeout=4)
        machine.fail(tail + "-H 'X-Forwarded-For: 100.64.1.2'")
        event("closed for existing and new requests")
        machine.fail("hermes-matrix on")
        machine.succeed("systemd-tmpfiles --create --prefix=/var/lib/matrix-gate")
        machine.succeed("systemctl start matrix-mode-gate")
        machine.fail("systemctl is-active --quiet matrix-serve")
        machine.succeed("systemctl start matrix-serve")
        machine.fail("systemctl is-active --quiet matrix-serve")
        machine.succeed("curl -fsS http://127.0.0.1:6167/_matrix/client/versions")
        assert machine.succeed("systemctl show -p MainPID --value hermes-agent") == gateway
        mode("direct")
        closed()
        machine.succeed("touch /run/proxy-mode/revoked; rm /run/proxy-mode/offline")
        assert "Coordination online" in machine.succeed("hermes-matrix doctor")
        event("new network map without old phone")
        machine.fail("hermes-matrix on")
        mode("proxy")
        machine.wait_until_succeeds("systemctl is-active --quiet hermes-agent", timeout=40)
        machine.fail("hermes-matrix on")
        machine.fail("systemctl is-active --quiet matrix-serve")
        event("old policy cannot reopen access")
        mode("direct")
        closed()
        mode("replace-phone")
        machine.fail("hermes-matrix on")
        mode("proxy")
        machine.wait_until_succeeds("systemctl is-active --quiet matrix-ingress", timeout=40)
        machine.fail("systemctl is-active --quiet matrix-serve")
        machine.succeed("hermes-matrix on")
        opened()
        for addr in ("100.64.1.2", "fd7a::2"):
            machine.fail(tail + f"-H 'X-Forwarded-For: {addr}'")
        for addr in ("100.64.1.3", "fd7a::3"):
            machine.wait_until_succeeds(tail + f"-H 'X-Forwarded-For: {addr}'")
        event("new phone accepted over IPv4 and IPv6, old phone denied")
    with subtest("Two authorized phone clients share one local access switch"):
        mode("blocked")
        closed()
        mode("two-phones")
        mode("proxy")
        opened()
        info = machine.succeed("hermes-matrix doctor")
        assert "Matched phone offline idle (1/2)" in info and "Matched phone online active (2/2)" in info, info
        assert "owner@" not in info and "100.64" not in info and "fd7a" not in info
        sources = ("100.64.1.3", "fd7a::3", "100.64.1.4", "fd7a::4")
        for addr in sources:
            machine.succeed(tail + f"-H 'X-Forwarded-For: {addr}'")
        machine.fail(tail + "-H 'X-Forwarded-For: 100.64.1.2'")
        for n in (3, 4):
            machine.succeed(f"${pkgs.python3}/bin/python3 ${./matrix-phone-connection.py} {n} >/tmp/result{n} 2>&1 &")
            machine.wait_until_succeeds(f"test -e /tmp/connected{n}")
        machine.succeed("hermes-matrix off")
        for n in (3, 4):
            machine.wait_until_succeeds(f"test -e /tmp/disconnected{n}", timeout=4)
        for addr in sources:
            machine.fail(tail + f"-H 'X-Forwarded-For: {addr}'")
        machine.succeed("hermes-matrix on")
        opened()
        for addr in sources:
            machine.wait_until_succeeds(tail + f"-H 'X-Forwarded-For: {addr}'")
        machine.fail(tail + "-H 'X-Forwarded-For: 100.64.1.2'")
    assert machine.succeed("systemctl show -p MainPID --value hermes-backend") == dashboard
  '';
}
