{ config, lib, pkgs, ... }:

let
  matlabRelease = "R2024a";
  fhsRoot = "${config.users.users.lfour.home}/FHS";
  matlabRoot = "${fhsRoot}/MATLAB";
  matlabIso = "${fhsRoot}/${matlabRelease}_Linux.iso";

  matlabFhs = pkgs.buildFHSEnvBubblewrap {
    name = "matlab-fhs";
    targetPkgs = pkgs: with pkgs; [
      # Shell, utilities and compilers used by the installer and MATLAB.
      bash coreutils findutils gawk gnugrep gnused
      glibcLocales ncurses procps unzip which xdg-utils zlib
      gcc gfortran jre python313

      # Desktop and browser runtime libraries.
      alsa-lib at-spi2-atk atk cairo cups dbus fontconfig freetype
      gdk-pixbuf glib gtk3 libdrm libgbm libGL libuuid libxcrypt-legacy
      libxkbcommon mesa nspr nss pango pam udev xkeyboard_config

      # X11 and xcb.
      libICE libSM libX11 libxcb libXcomposite libXcursor libXdamage
      libXext libXfixes libXft libXi libXinerama libXrandr libXrender
      libXt libXtst libXxf86vm libxau libxdmcp libxshmfence
    ];
    runScript = "bash";
    profile = ''
      export FHS=1
      export LANG=en_US.UTF-8
      export LC_ALL=en_US.UTF-8
      export QT_QPA_PLATFORM=xcb
      export QT_XKB_CONFIG_ROOT=${pkgs.xkeyboard_config}/share/X11/xkb
      export GDK_BACKEND=x11
      export LD_LIBRARY_PATH="/run/opengl-driver/lib''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    '';
  };

  matlab = pkgs.writeShellApplication {
    name = "matlab";
    runtimeInputs = [ matlabFhs pkgs.libnotify pkgs.udisks2 pkgs.util-linux ];
    text = ''
      matlab_bin=${lib.escapeShellArg "${matlabRoot}/bin/matlab"}
      iso=${lib.escapeShellArg matlabIso}

      fail() {
        printf '%s\n' "$1" >&2
        notify-send --urgency=critical -- 'MATLAB ${matlabRelease}' "$1" || true
        exit 1
      }

      if [[ ''${1:-} != --install ]]; then
        if [[ -x "$matlab_bin" ]]; then
          if (( $# == 0 )); then set -- -desktop; fi
          exec matlab-fhs -c 'exec "$@"' matlab "$matlab_bin" "$@"
        fi
        if (( $# > 0 )); then
          fail "MATLAB is missing at $matlab_bin. Run matlab --install first."
        fi
      fi

      [[ -r "$iso" ]] || fail "Cannot read the MATLAB installation image at $iso."
      exec 9>"''${XDG_RUNTIME_DIR:-${fhsRoot}}/matlab-installer.lock"
      flock -n 9 || fail 'The MATLAB installer is already open.'

      if ! mapping=$(LC_ALL=C udisksctl loop-setup --read-only --file "$iso" 2>&1); then
        fail "$mapping"
      fi
      [[ "$mapping" =~ (/dev/loop[0-9]+)\.$ ]] || fail "$mapping"
      loop=''${BASH_REMATCH[1]}
      cleanup() {
        udisksctl unmount --block-device "$loop" >/dev/null 2>&1 || true
        udisksctl loop-delete --block-device "$loop" >/dev/null 2>&1 || true
      }
      trap cleanup EXIT
      trap 'exit 130' INT
      trap 'exit 143' TERM

      if ! mounted=$(LC_ALL=C udisksctl mount --block-device "$loop" 2>&1); then
        fail "$mounted"
      fi
      media=''${mounted#"Mounted $loop at "}
      [[ -x "$media/install" ]] || fail "The MATLAB installer was not found on $media."

      # Choose ${matlabRoot} when the installer prompts for the destination.
      (
        cd "$media" && matlab-fhs -c 'exec ./install'
      ) || fail 'The MathWorks installer exited with an error.'
    '';
  };

  matlabDesktop = pkgs.makeDesktopItem {
    name = "matlab";
    desktopName = "MATLAB ${matlabRelease}";
    genericName = "Numerical Computing Environment";
    comment = "Open MATLAB or install it to ${matlabRoot}";
    exec = "${matlab}/bin/matlab";
    icon = "${matlabRoot}/bin/glnxa64/cef_resources/matlab_icon.png";
    startupWMClass = "MATLAB ${matlabRelease}";
    terminal = false;
    categories = [ "Science" "Math" ];
  };
in
{
  environment.systemPackages = [ matlabFhs matlab matlabDesktop ];
}
