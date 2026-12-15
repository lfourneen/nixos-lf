{ pkgs, home-manager }:

let
  legacy = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ {
      home = { username = "alice"; homeDirectory = "/home/alice"; stateVersion = "26.11"; };
      systemd.user.services.waywallen = {
        Unit.PartOf = [ "graphical-session.target" ];
        Unit.After = [ "graphical-session.target" ];
        Service.ExecStart = "${pkgs.coreutils}/bin/sleep infinity";
        Install.WantedBy = [ "graphical-session.target" ];
      };
    } ];
  };

in
pkgs.testers.runNixOSTest {
  name = "waywallen-switch";
  # Exercise the real Home Manager units without needing a Wayland display.
  node.pkgs = pkgs.lib.mkForce (pkgs.extend (_: prev: {
    waywallen = prev.writeShellScriptBin "waywallen" ''
      exec ${prev.coreutils}/bin/sleep infinity
    '';
  }));

  nodes.machine = {
    imports = [ home-manager.nixosModules.home-manager ];
    virtualisation.additionalPaths = [ legacy.activationPackage ];
    users.users.alice = { isNormalUser = true; uid = 1000; linger = true; };
    home-manager.useGlobalPkgs = true;
    home-manager.useUserPackages = true;
    home-manager.users.alice = {
      imports = [ ../../home/programs/waywallen.nix ];
      home.stateVersion = "26.11";
    };
    systemd.user.targets.test-session.bindsTo = [ "graphical-session.target" ];
  };

  testScript = ''
    machine.start(allow_reboot=True)
    alice = "runuser -u alice -- env XDG_RUNTIME_DIR=/run/user/1000 "
    ctl = alice + "systemctl --user "

    def login():
        machine.wait_for_unit("home-manager-alice.service")
        machine.wait_for_unit("user@1000.service")
        machine.succeed(ctl + "start test-session.target")
        machine.wait_for_unit("graphical-session.target", "alice")

    def inactive(unit):
        machine.wait_until_succeeds(ctl + f"show -p ActiveState --value {unit} | grep -x inactive", timeout=15)

    login()
    inactive("waywallen.service")
    inactive("waywallen-daemon.service")

    with subtest("The legacy autostart does not count as a manual start"):
        machine.succeed(alice + "${legacy.activationPackage}/activate --driver-version 1 2>&1")
        machine.wait_for_unit("waywallen.service", "alice")
        machine.succeed("systemctl restart home-manager-alice.service")
        inactive("waywallen.service")
        inactive("waywallen-daemon.service")

    machine.succeed(ctl + "start waywallen")
    machine.wait_for_unit("waywallen-daemon.service", "alice")

    with subtest("Logout stops only the renderer"):
        machine.succeed(ctl + "stop test-session.target")
        inactive("graphical-session.target")
        inactive("waywallen-daemon.service")
        machine.succeed(ctl + "is-active waywallen")
        login()
        machine.wait_for_unit("waywallen-daemon.service", "alice")

    with subtest("The on setting survives shutdown of the user manager"):
        machine.reboot()
        machine.wait_for_unit("user@1000.service")
        machine.wait_for_unit("waywallen.service", "alice")
        inactive("waywallen-daemon.service")
        login()
        machine.wait_for_unit("waywallen-daemon.service", "alice")

    with subtest("An explicit stop persists across reboot"):
        machine.succeed(ctl + "stop waywallen")
        inactive("waywallen-daemon.service")
        machine.reboot()
        login()
        inactive("waywallen.service")
        inactive("waywallen-daemon.service")
  '';
}
