{ pkgs, lib, ... }:

let
  gioUriCopy = pkgs.writeTextFile {
    name = "gio-uri-copy.js";
    text = builtins.readFile ./gio-uri-copy.js;
  };

  gioView = pkgs.writeShellScriptBin "gio-view" ''
    export PATH="${
      lib.makeBinPath [
        pkgs.coreutils
        pkgs.findutils
        pkgs.gjs
        pkgs.imv
        pkgs.mpv
      ]
    }:$PATH"
    ${
      lib.replaceStrings
        [ "@HELPER@" ]
        [ "${gioUriCopy}" ]
        (builtins.readFile ./gio-view.sh)
    }
  '';

  # Luciole opens admin:/// locations with the URI itself; imv and mpv need a
  # local path, so point their desktop entries at gio-view.
  overrideDesktop = package: name: exec:
    pkgs.runCommand "${name}-gio-view-desktop" {
      nativeBuildInputs = [ pkgs.gnused ];
    } ''
      mkdir -p "$out/share/applications"
      sed "s|^Exec=.*$|Exec=${exec}|" "${package}/share/applications/${name}.desktop" \
        > "$out/share/applications/${name}.desktop"
    '';

  imvDesktop = overrideDesktop pkgs.imv "imv" "${gioView}/bin/gio-view imv %U";
  mpvDesktop = overrideDesktop pkgs.mpv "mpv" "${gioView}/bin/gio-view mpv %U";

in
{
  home.file = {
    ".local/bin/gio-view" = {
      source = "${gioView}/bin/gio-view";
      force = true;
    };
    ".local/bin/gio-uri-copy.js" = {
      source = "${gioUriCopy}";
      force = true;
    };
    ".local/share/applications/imv.desktop" = {
      source = "${imvDesktop}/share/applications/imv.desktop";
      force = true;
    };
    ".local/share/applications/mpv.desktop" = {
      source = "${mpvDesktop}/share/applications/mpv.desktop";
      force = true;
    };
  };

  home.activation.updateDesktopDatabase = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${pkgs.desktop-file-utils}/bin/update-desktop-database "$HOME/.local/share/applications" || true
  '';
}
