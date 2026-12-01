{ pkgs, ... }:

let
  pname = "dsh-desktop";
  version = "2.0.24";

  # Upstream publishes a type-2 AppImage for Linux. The AppDir keeps the
  # Electron tree at its root (AppRun + dsh-desktop-next + resources) and adds
  # a hicolor icon set under usr/share. Since 2.0.18 the JavaScript payload is
  # packed into resources/app.asar, with native addons (and anything the Host
  # child process must read) beside it in resources/app.asar.unpacked.
  src = pkgs.fetchurl {
    url = "https://github.com/anywhere-labs/dsh-desktop/releases/download/v${version}-next/DSH-NEXT-${version}-next-x86_64.AppImage";
    hash = "sha256-sd7ZyxtGobJ0G6dCOv6ZZWAI10bmBmjLFpgPdrPk+8I=";
  };

  # Single unpack, reused as the runtime tree plus the desktop entry and icons.
  # postExtract patches vendor bugs (see inline notes); `--replace-fail` is
  # deliberate so a future release bump fails loudly.
  appDir = pkgs.appimageTools.extract {
    inherit pname version src;

    postExtract = ''
      appRoot=$out/resources
      app=$appRoot/app

      # asar extract also folds app.asar.unpacked back into the tree, which is
      # what the patches below need; the repack at the end recreates the split.
      # It copies file bytes only, so the executable bits upstream ships
      # (landlock-run, pnpm's node-gyp shims, ripgrep, ...) are lost; record
      # them from the original mirror and re-apply below before repacking.
      find "$appRoot/app.asar.unpacked" -type f -perm -u+x -printf '%P\0' > "$TMPDIR/exec-files"
      ${pkgs.asar}/bin/asar extract "$appRoot/app.asar" "$app"
      while IFS= read -r -d "" execFile; do
        chmod +x "$app/$execFile"
      done < "$TMPDIR/exec-files"

      # The Linux/macOS build installs a native application menu (the
      # "DSH NEXT / Edit / View / Window" bar) that eats a strip of the window.
      # It is set twice: once at boot and again from NativeDesktop.refresh(),
      # which the tray calls on every state change and would immediately put it
      # back. Neutralise both. To keep it reachable via Alt instead, drop this
      # patch and add `autoHideMenuBar: true` to the primary BrowserWindow.
      substituteInPlace "$app/lib/main.js" \
        --replace-fail \
        'Menu.setApplicationMenu(process.platform === "win32" ? null : Menu.buildFromTemplate(roleApplicationMenuTemplate(native.items(), windowsLanguage)));' \
        'Menu.setApplicationMenu(null);'
      substituteInPlace "$app/lib/main.js" \
        --replace-fail \
        'if (process.platform !== "win32") Menu.setApplicationMenu(Menu.buildFromTemplate(roleApplicationMenuTemplate(this.items(), this.options.language())));' \
        ""

      # Attachment uploads are fixed upstream since 2.0.18: web-document.js
      # injects __DSH_FILE_UPLOAD__ into APP_BOOT_SCRIPT itself, so the page
      # carrier no longer has to be added here.

      # The dshmarket git-source allowBuilds workarounds that used to live here
      # are gone: dshmarket >= 1.66 (bundled) derives both the stable
      # `name@git+https://…` and the commit-pinned codeload key itself
      # (dsh-market#267/#285/#637) and reads the exact key pnpm prints in its
      # refuse-to-prepare error (#698). Re-applying the old patches would only
      # corrupt parsePrepareNotAllowed()/routes.js.

      # The inner `pnpm install` pnpm runs for a git dependency falls back to
      # npm and auto-installs host-provided peers (404). Force pnpm and disable
      # autoInstallPeers, which the profile's own setting does not reach there.
      # pnpm 11.28.5 (bundled since 2.0.20) still has both shapes, but its
      # prepare-package block is indented with two spaces now.
      substituteInPlace "$app/node_modules/pnpm/dist/pnpm.mjs" \
        --replace-fail \
        '  const pm2 = (await preferredPM(gitRootDir))?.name ?? "npm";' \
        '  const pm2 = (await preferredPM(gitRootDir))?.name ?? "pnpm";'

      substituteInPlace "$app/node_modules/pnpm/dist/pnpm.mjs" \
        --replace-fail \
        '  manifest.scripts[installScriptName] = `''${pm2} install`;' \
        '  manifest.scripts[installScriptName] = `''${pm2} install''${pm2 === "pnpm" ? " --config.auto-install-peers=false" : ""}`;'

      # Since 2.0.20 Linux runs sharp on the WebAssembly build
      # (@img/sharp-wasm32) instead of native libvips, which is what removed the
      # Electron GLib symbol clash that used to need a post-link rename here.
      # Fail loudly if upstream ever flips back to the native package, so the
      # workaround cannot go missing silently.
      if [ ! -d "$app/node_modules/@img/sharp-wasm32" ]; then
        echo "dsh-desktop: sharp is no longer the WebAssembly build; revisit the removed glib rename workaround" >&2
        exit 1
      fi

      # Repack. node_modules/assets/build/scripts stay unpacked: the Host runs
      # in a child process that cannot read app.asar, and nativeImage needs real
      # files. asar accepts one --unpack-dir expression, hence the brace list.
      rm -rf "$appRoot/app.asar" "$appRoot/app.asar.unpacked"
      ${pkgs.asar}/bin/asar pack "$app" "$appRoot/app.asar" \
        --unpack-dir "{node_modules,assets,build,scripts}"
      rm -rf "$app"

      # 2.0.20's local sandbox spawns landlock-run as a real executable. If the
      # repack leaves it inside app.asar the spawn fails and every sandbox probe
      # reports the launcher unusable, so keep an explicit check on the mirror.
      landlockRun="$appRoot/app.asar.unpacked/node_modules/@deepseek-ai/node-addon-system-linux-x64/bin/landlock-run"
      if [ ! -x "$landlockRun" ]; then
        echo "dsh-desktop: landlock-run missing or not executable after repack: $landlockRun" >&2
        exit 1
      fi

      # Decode a real image through the unpacked WebAssembly sharp, so a repack
      # that hides the .wasm payload fails here instead of at runtime.
      ${pkgs.nodejs}/bin/node -e '
        const sharp = require(process.argv[1]);
        sharp({ create: { width: 8, height: 8, channels: 3, background: { r: 255, g: 0, b: 0 } } })
          .resize(4, 4).raw().toBuffer().then((buffer) => {
            if (buffer.length !== 48) throw new Error("unexpected byte length " + buffer.length);
          }).catch((error) => { console.error(error); process.exit(1); });
      ' "$appRoot/app.asar.unpacked/node_modules/sharp"

      # Since 2.0.22 the AppImage ships a complete 8-bit sRGBA hicolor set
      # (16-512) instead of the single 16-bit 1024 icon older releases had, so
      # no resampling is needed: mirror each size under the desktop entry's
      # icon name. If upstream changes the layout again the glob stays literal,
      # which the -e test turns into a build failure instead of an iconless
      # desktop entry.
      for icon in "$out/usr/share/icons/hicolor"/*/apps/dsh-desktop-next.png; do
        if [ ! -e "$icon" ]; then
          echo "dsh-desktop: no hicolor icons found under $out/usr/share/icons" >&2
          exit 1
        fi
        install -Dm644 "$icon" "''${icon%/*}/${pname}.png"
      done
    '';
  };

  desktopItem = pkgs.makeDesktopItem {
    name = pname;
    desktopName = "DSH Desktop";
    comment = "DSH Desktop: an Electron shell composed as a DeepSeek Harness Cordis plugin";
    exec = "${pname} %U";
    icon = pname;
    startupWMClass = pname;
    categories = [ "Development" ];
    terminal = false;
  };

  desktopItemStrict = pkgs.makeDesktopItem {
    name = "${pname}-strict";
    desktopName = "DSH Desktop (strict sandbox)";
    comment = "DSH Desktop with a synthetic home, a workspace-only write set and an environment allowlist";
    exec = "${pname}-strict %U";
    icon = pname;
    startupWMClass = "${pname}-strict";
    categories = [ "Development" ];
    terminal = false;
  };

  # Compat exposes host files and environment. Strict uses a private home and
  # a workspace allowlist, and requires Chromium namespaces plus Landlock.
  # Both profiles retain IP networking; strict omits the session bus.
  launcherText = ''
    set -u

    pname=${pname}
    appBin=${appDir}/dsh-desktop-next
    landrun=${pkgs.landrun}/bin/landrun
    unshare=${pkgs.util-linux}/bin/unshare
    coreutils=${pkgs.coreutils}

    profile=compat
    printCommand=0
    forwardArgs=()

    while [ "$#" -gt 0 ]; do
      case "$1" in
        --profile)
          if [ "$#" -lt 2 ]; then
            echo "dsh-desktop: --profile needs a value" >&2
            exit 2
          fi
          profile=$2
          shift 2
          ;;
        --profile=*)
          profile=''${1#*=}
          shift
          ;;
        --print-command)
          printCommand=1
          shift
          ;;
        --)
          shift
          forwardArgs+=("$@")
          break
          ;;
        *)
          forwardArgs+=("$1")
          shift
          ;;
      esac
    done

    if [ "''${DSH_DRY_RUN:-0}" = 1 ]; then
      printCommand=1
    fi

    case "$profile" in
      compat|strict) ;;
      *)
        echo "dsh-desktop: unknown profile: $profile" >&2
        exit 2
        ;;
    esac

    finish() {
      if [ "$printCommand" = 1 ]; then
        printf '%q ' "$@"
        printf '\n'
        exit 0
      fi
      exec "$@"
    }

    compat() {
      sandboxArgs=()
      if ! "$unshare" -Ur true 2>/dev/null; then
        sandboxArgs=(--no-sandbox)
      fi

      appArgs=(
        "''${sandboxArgs[@]}"
        --class=$pname
        --ozone-platform-hint=auto
        --enable-wayland-ime=true
        "''${forwardArgs[@]}"
      )

      if [ "''${DSH_NO_LANDLOCK:-0}" = 1 ]; then
        echo "dsh-desktop: DSH_NO_LANDLOCK=1, running without the Landlock boundary" >&2
        finish "$appBin" "''${appArgs[@]}"
      fi

      # Electron needs its profile dirs, the Wayland/PipeWire/dbus endpoints in
      # the runtime dir, the device nodes under /dev, and /dev/shm. The agent
      # needs a workspace and a place to land downloads.
      runtimeDir="/run/user/$("$coreutils/bin/id" -u)"
      writePaths=(
        /tmp
        /dev
        "$runtimeDir"
        "$HOME/.cache"
        "$HOME/.config"
        "$HOME/.local"
        "$HOME/.dsh"
        "$HOME/Projects"
        "$HOME/Downloads"
      )

      toolchainPaths=(
        "$HOME/.npm"
        "$HOME/.bun"
        "$HOME/.yarn"
        "$HOME/go"
        "$HOME/.cargo"
        "$HOME/.rustup"
        "$HOME/.gradle"
        "$HOME/.m2"
        "$HOME/.nuget"
        "$HOME/.dotnet"
        "$HOME/.cabal"
        "$HOME/.stack"
        "$HOME/.ghcup"
        "$HOME/.opam"
        "$HOME/.mix"
        "$HOME/.hex"
        "$HOME/.gem"
        "$HOME/.bundle"
        "$HOME/.composer"
        "$HOME/.conda"
        "$HOME/.kube"
        "$HOME/.docker"
        "$HOME/.terraform.d"
        "$HOME/Android"
        "$HOME/.android"
      )

      if [ "$printCommand" = 0 ]; then
        for path in "''${toolchainPaths[@]}"; do
          [ -d "$path" ] || "$coreutils/bin/mkdir" -p "$path"
        done
      fi

      rwArgs=()
      for path in "''${writePaths[@]}" "''${toolchainPaths[@]}"; do
        if [ -e "$path" ] || [ "$printCommand" = 1 ]; then
          rwArgs+=(--rw "$path")
        fi
      done

      if [ -n "''${DSH_EXTRA_RW:-}" ]; then
        IFS=':' read -r -a extraWritePaths <<< "''${DSH_EXTRA_RW}"
        for path in "''${extraWritePaths[@]}"; do
          [ -e "$path" ] && rwArgs+=(--rw "$path")
        done
      fi

      # landrun drops the environment unless each variable is passed explicitly.
      envArgs=()
      while IFS='=' read -r -d "" name _; do
        [ -n "$name" ] && envArgs+=(--env "$name")
      done < <("$coreutils/bin/env" -0)

      # Landlock ABI v9 also gates connect(2) on Unix sockets. The filesystem
      # rules alone are not enough for D-Bus, Wayland or PipeWire.
      unixArgs=()
      for path in \
        "$runtimeDir/bus" \
        "$runtimeDir/pipewire-0" \
        "$runtimeDir/pulse/native" \
        /run/dbus/system_bus_socket; do
        [ -S "$path" ] && unixArgs+=(--unix "$path")
      done
      if [ -n "''${WAYLAND_DISPLAY:-}" ]; then
        case "$WAYLAND_DISPLAY" in
          /*) waylandPath=$WAYLAND_DISPLAY ;;
          *) waylandPath=$runtimeDir/$WAYLAND_DISPLAY ;;
        esac
        [ -S "$waylandPath" ] && unixArgs+=(--unix "$waylandPath")
      fi
      for path in "$runtimeDir"/wayland-* "$runtimeDir"/niri.wayland-*.sock; do
        [ -S "$path" ] && unixArgs+=(--unix "$path")
      done
      if [ -n "''${NIRI_SOCKET:-}" ] && [ -S "$NIRI_SOCKET" ]; then
        unixArgs+=(--unix "$NIRI_SOCKET")
      fi
      if [ -n "''${SSH_AUTH_SOCK:-}" ] && [ -S "$SSH_AUTH_SOCK" ]; then
        unixArgs+=(--unix "$SSH_AUTH_SOCK")
      fi

      finish "$landrun" \
        --rox / \
        --rw /proc \
        "''${rwArgs[@]}" \
        "''${envArgs[@]}" \
        "''${unixArgs[@]}" \
        --unrestricted-network \
        -- "$appBin" "''${appArgs[@]}"
    }

    failStrict() {
      echo "dsh-desktop strict: $*" >&2
      exit 1
    }

    strict() {
      if [ "''${DSH_NO_LANDLOCK:-0}" = 1 ]; then
        failStrict "DSH_NO_LANDLOCK is not available in the strict profile"
      fi
      if [ -n "''${DSH_EXTRA_RW:-}" ]; then
        failStrict "DSH_EXTRA_RW is not available in the strict profile"
      fi
      for arg in "''${forwardArgs[@]}"; do
        case "$arg" in
          --no-sandbox|--no-sandbox=*)
            failStrict "--no-sandbox is not available in the strict profile"
            ;;
        esac
      done

      realHome=''${HOME:?HOME is unset}
      stateBase=''${XDG_STATE_HOME:-$realHome/.local/state}
      stateDir=''${DSH_STRICT_STATE_DIR:-$stateBase/dsh-desktop/strict}
      case "$stateDir" in
        /) failStrict "the state directory cannot be the filesystem root" ;;
        /*) ;;
        *) failStrict "the state directory must be an absolute path" ;;
      esac

      synthHome=$stateDir/home
      runtimeDir=$stateDir/run
      privateTmp=$stateDir/tmp

      workspace=$(pwd -P)
      if [ "$workspace" = / ] || [ "$workspace" = "$realHome" ] || [[ "$realHome" == "$workspace"/* ]]; then
        failStrict "refusing to run from $workspace; start in a project directory"
      fi
      stateResolved=$("$coreutils/bin/realpath" -m -- "$stateDir")
      if [ "$stateResolved" = / ] || [ "$stateResolved" = "$realHome" ] || [[ "$realHome" == "$stateResolved"/* ]]; then
        failStrict "the state directory would expose the host home"
      fi

      if [ "$printCommand" = 0 ]; then
        "$unshare" -Ur true 2>/dev/null \
          || failStrict "user namespaces are unavailable; refusing to drop the Chromium sandbox"
        "$landrun" --rox /nix/store --rox /run/current-system -- "$coreutils/bin/true" >/dev/null 2>&1 \
          || failStrict "Landlock is unavailable; refusing to start without the filesystem ruleset"
        "$coreutils/bin/mkdir" -p \
          "$synthHome/.config" \
          "$synthHome/.cache" \
          "$synthHome/.local/bin" \
          "$synthHome/.local/share" \
          "$synthHome/.local/state" \
          "$runtimeDir" \
          "$privateTmp"
        "$coreutils/bin/chmod" 700 "$stateDir" "$runtimeDir" "$privateTmp"
      fi

      hostRuntime=''${XDG_RUNTIME_DIR:-}
      waylandDisplay=''${WAYLAND_DISPLAY:-}
      if [ -n "$waylandDisplay" ] && [ -n "$hostRuntime" ]; then
        case "$waylandDisplay" in
          /*) ;;
          *) waylandDisplay=$hostRuntime/$waylandDisplay ;;
        esac
      fi

      envArgs=(
        --env "HOME=$synthHome"
        --env "XDG_CONFIG_HOME=$synthHome/.config"
        --env "XDG_CACHE_HOME=$synthHome/.cache"
        --env "XDG_DATA_HOME=$synthHome/.local/share"
        --env "XDG_STATE_HOME=$synthHome/.local/state"
        --env "XDG_RUNTIME_DIR=$runtimeDir"
        --env "TMPDIR=$privateTmp"
        --env "PATH=$synthHome/.local/bin:/run/current-system/sw/bin"
      )
      if [ -n "$hostRuntime" ]; then
        envArgs+=(--env "PIPEWIRE_REMOTE=$hostRuntime/pipewire-0"
                  --env "PULSE_SERVER=unix:$hostRuntime/pulse/native")
      fi

      shellPath=''${SHELL:-/bin/bash}
      case "$shellPath" in
        "$realHome"/*) shellPath=/bin/bash ;;
      esac
      envArgs+=(--env "SHELL=$shellPath")

      # The host session bus could launch processes outside this ruleset.
      envNames=(
        USER LOGNAME TERM TZ LANG
        DISPLAY WAYLAND_DISPLAY XDG_SESSION_TYPE XDG_CURRENT_DESKTOP
        http_proxy https_proxy ftp_proxy all_proxy no_proxy
        HTTP_PROXY HTTPS_PROXY FTP_PROXY ALL_PROXY NO_PROXY
        GTK_IM_MODULE QT_IM_MODULE XMODIFIERS SDL_IM_MODULE GLFW_IM_MODULE
        INPUT_METHOD IBUS_ADDRESS
      )
      for name in "''${envNames[@]}"; do
        if [ "$name" = WAYLAND_DISPLAY ]; then
          [ -n "$waylandDisplay" ] && envArgs+=(--env "WAYLAND_DISPLAY=$waylandDisplay")
          continue
        fi
        if declare -p "$name" >/dev/null 2>&1; then
          envArgs+=(--env "$name=''${!name}")
        fi
      done

      while IFS='=' read -r name value; do
        case "$name" in
          LC_*) envArgs+=(--env "$name=$value") ;;
        esac
      done < <("$coreutils/bin/env")

      # /.host-etc is the FHS wrapper's read-only copy of the host /etc; its
      # /etc entries are symlinks into it, so both paths need read access.
      roArgs=(--ro /etc --ro /sys --ro /dev)
      for path in /.host-etc /run/opengl-driver /usr/share; do
        [ -e "$path" ] && roArgs+=(--ro "$path")
      done

      rwArgs=(--rw "$workspace" --rw "$stateDir" --rw /proc)
      for path in \
        /dev/null /dev/zero /dev/full /dev/random /dev/urandom /dev/tty \
        /dev/ptmx /dev/pts /dev/shm /dev/dri /dev/snd; do
        [ -e "$path" ] && rwArgs+=(--rw "$path")
      done
      unixArgs=()
      if [ -n "$waylandDisplay" ] && [ -S "$waylandDisplay" ]; then
        unixArgs+=(--unix "$waylandDisplay")
      fi
      if [ -n "$hostRuntime" ]; then
        for path in "$hostRuntime"/wayland-* "$hostRuntime/pipewire-0" "$hostRuntime/pulse/native"; do
          [ -e "$path" ] && rwArgs+=(--rw "$path")
          [ -S "$path" ] && unixArgs+=(--unix "$path")
        done
      fi

      finish "$landrun" \
        "''${roArgs[@]}" \
        --rox /nix/store \
        --rox /run/current-system \
        "''${rwArgs[@]}" \
        "''${envArgs[@]}" \
        "''${unixArgs[@]}" \
        --unrestricted-network \
        -- "$appBin" \
          --class=$pname-strict \
          --ozone-platform-hint=auto \
          --enable-wayland-ime=true \
          "''${forwardArgs[@]}"
    }

    case "$profile" in
      compat) compat ;;
      strict) strict ;;
    esac
  '';

  launcher = pkgs.writeShellScript "dsh-desktop-launch" launcherText;

in
# Prebuilt Electron trees are hostile to autoPatchelf: the runtime ships its own
# libffmpeg/libvulkan and dozens of native .node addons that resolve siblings
# through $ORIGIN RPATHs. An FHS supplies the standard library search paths
# instead, matching what appimageTools used for this package previously.
pkgs.buildFHSEnv {
  inherit pname version;

  targetPkgs = pkgs: with pkgs; [
    # Electron's own NEEDED set (mirrors nixpkgs' electron) plus the X11/GTK
    # stack the renderer dlopens.
    alsa-lib
    at-spi2-atk
    cairo
    cups
    dbus
    expat
    gdk-pixbuf
    glib
    gtk3
    nss
    nspr
    libdrm
    libgbm
    libxkbcommon
    libxshmfence
    libGL
    vulkan-loader
    libnotify
    pipewire
    libsecret
    libpulseaudio
    libx11
    libxcb
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxrandr
    libxinerama
    libxcursor
    libxrender
    libxi
    libxtst
    libxkbfile
    pango
    pciutils
    udev
    wayland
    fontconfig
    freetype
    harfbuzz
    zlib

    # Tray support: Electron dlopens libappindicator3, which NEEDs
    # libdbusmenu-gtk3.
    libappindicator
    libdbusmenu-gtk3

    # Runtime helpers: `git` for git+https plugin installs, `nodejs` so the
    # market's one-click setup can still find npm/corepack (it otherwise only
    # sees the bundled Electron-as-node shim), and the usual desktop utilities.
    git
    nodejs
    util-linux
    xdg-utils
    xdg-user-dirs
    gsettings-desktop-schemas
    hicolor-icon-theme
    iana-etc
    krb5
    zenity
    which
    bashInteractive
  ];

  runScript = "${launcher}";

  passthru = {
    inherit launcher launcherText;
  };

  extraInstallCommands = ''
    install -d $out/share/icons
    cp -r ${appDir}/usr/share/icons/. $out/share/icons/

    install -m 444 -D ${desktopItem}/share/applications/${pname}.desktop \
      $out/share/applications/${pname}.desktop

    install -m 444 -D ${desktopItemStrict}/share/applications/${pname}-strict.desktop \
      $out/share/applications/${pname}-strict.desktop

    cat > $out/bin/${pname}-strict <<EOF
    #!${pkgs.runtimeShell}
    exec "$out/bin/${pname}" --profile strict "\$@"
    EOF
    chmod 755 $out/bin/${pname}-strict
  '';

  meta = {
    mainProgram = pname;
    description = "DSH Desktop: an Electron shell composed as a DeepSeek Harness Cordis plugin";
    homepage = "https://github.com/anywhere-labs/dsh-desktop";
    license = pkgs.lib.licenses.mit;
    platforms = pkgs.lib.platforms.linux;
    sourceProvenance = with pkgs.lib.sourceTypes; [ binaryNativeCode ];
  };
}

