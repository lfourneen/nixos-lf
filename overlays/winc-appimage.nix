{ pkgs, ... }:

let
  pname = "winc";
  version = "0.4.0";
  src = pkgs.fetchurl {
    url = "https://github.com/DEEIX-AI/Winc/releases/download/v${version}/Winc-${version}-linux-x64.AppImage";
    hash = "sha256-12wHO65jUA0CWRkJkirTF68ZK5zTic9gFH6bNIcFq3s=";
  };
  appDir = pkgs.appimageTools.extract { inherit pname version src; };

in
pkgs.appimageTools.wrapAppImage {
  inherit pname version;
  src = appDir;

  # AppRun keeps the editor and its terminal helper together in usr/bin.
  extraInstallCommands = ''
    test -x ${appDir}/usr/bin/winc-pty
    install -Dm444 ${appDir}/usr/share/applications/winc.desktop \
      $out/share/applications/winc.desktop
    install -Dm444 ${appDir}/usr/share/icons/hicolor/256x256/apps/winc.png \
      $out/share/icons/hicolor/256x256/apps/winc.png
  '';

  meta = {
    mainProgram = pname;
    description = "Code editor with Git diffs, a terminal and Markdown preview";
    homepage = "https://github.com/DEEIX-AI/Winc";
    license = pkgs.lib.licenses.gpl3Plus;
    platforms = [ "x86_64-linux" ];
  };
}
