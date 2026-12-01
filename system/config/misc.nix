{ pkgs, config, ... }:

{
  # Nix settings 
  nix.settings = {
    # Deduplicate store links as paths are added.
    auto-optimise-store = true;

    # Four jobs with four cores
    max-jobs = 4;
    cores = 4;

    experimental-features = [ 
      "nix-command" 
      "flakes" 
    ];

    system-features = [ 
      "gccarch-znver4"
      "gccarch-znver3" 
      "gccarch-x86-64-v4" 
      "gccarch-x86-64-v3" 
      "gccarch-x86-64-v2" 
      "gccarch-x86-64" 
    ];

    # Daemon trust grants root-equivalent rights. Ordinary users retain normal
    # builds and access to the caches/public keys declared in network.nix.
    trusted-users = [ "root" ];
  };

  # GitHub token from sops (rendered by sops-install-secrets, never inlined).
  # `!include` tolerates a missing file before the first render.
  nix.extraOptions = ''
    !include /run/secrets/rendered/nix-tokens.conf
  '';

  sops = {
    secrets.github_token = {
      owner = "root";
      group = "root";
      mode = "0600";
    };

    templates."nix-tokens.conf" = {
      content = ''
        access-tokens = github.com=${config.sops.placeholder."github_token"}
      '';
      owner = "root";
      group = "root";
      mode = "0600";
    };
  };

  # Render the token file before nix-daemon loads nix.conf on boot.
  systemd.services.nix-daemon.after = [ "sops-install-secrets.service" ];

  # Linux kernel
  boot.kernelPackages = pkgs.linuxPackages_xanmod_latest;

  # Zram (but no hibernate)
  zramSwap.enable = true;

  # To enable hibernation, switch zram -> zswap (see partition.nix):
  # boot.zswap.enable = true;

  # GC
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 7d";
  };

  time = {
    timeZone = "Asia/Taipei";

    # Share a local-time hardware clock with the Windows installation.
    hardwareClockInLocalTime = true;
  };

  # Stop stuck user services 10s after SIGTERM instead of the 90s default
  # (was the "Stopping User Manager" hang).
  systemd.user.settings.Manager.DefaultTimeoutStopSec = "10s";

  # Valid font config
  fonts = {
    fontDir.enable = true;

    packages = with pkgs; [
      font-awesome
      maple-mono.NF-CN
      noto-fonts
      noto-fonts-cjk-sans
      noto-fonts-cjk-serif
      noto-fonts-color-emoji
      twitter-color-emoji
      times-newer-roman
    ];
  };

  # Required fallback to avoid GNOME/KDE fcitx5 segmentation bugs
  fonts.fontconfig.defaultFonts = {
    sansSerif = [ "Maple Mono NF CN" ];
    serif     = [ "Maple Mono NF CN" ];
    monospace = [ "Maple Mono NF CN" ];
    emoji     = [ "Twitter Color Emoji" ];
  };

  # Match Maple Mono NF CN to its Medium Italic face by default. This also
  # applies when an application only asks for the family or a generic alias.
  fonts.fontconfig.localConf = ''
    <?xml version="1.0"?>
    <!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
    <fontconfig>
      <match target="pattern">
        <test qual="any" name="family"><string>Maple Mono NF CN</string></test>
        <edit name="style" mode="assign"><string>Medium Italic</string></edit>
      </match>
    </fontconfig>
  '';

  # Large repos plus editors/browsers can exhaust inotify watches; raise the
  # per-user budget so recursive watchers do not fail with ENOSPC.
  boot.kernel.sysctl = {
    "fs.inotify.max_user_watches" = 1048576;
    "fs.inotify.max_user_instances" = 1024;
  };
}

