{ pkgs, ... }:

let
  pname = "opencode-rune";
  version = "0.0.0-dev-554";
  src = pkgs.fetchurl {
    url = "https://github.com/anomalyco/opencode-rune/releases/download/v${version}/OpenCode-Rune-${version}-linux-x64.AppImage";
    hash = "sha256-Dx+M5i6hdAM0m9wBnKIGPWuarRqa4FaIBs1cSHmr+ac=";
  };
  appDir = pkgs.appimageTools.extract { inherit pname version src; };

in
pkgs.appimageTools.wrapAppImage {
  inherit pname version;
  src = appDir;

  extraInstallCommands = ''
    install -Dm644 ${appDir}/usr/share/applications/${pname}.desktop \
      "$out/share/applications/${pname}.desktop"
    mkdir -p "$out/share/icons"
    cp -r ${appDir}/usr/share/icons/hicolor "$out/share/icons/"
  '';

  meta = {
    description = "Native OpenCode desktop client built with Rune";
    homepage = "https://github.com/anomalyco/opencode-rune";
    license = pkgs.lib.licenses.mit;
    mainProgram = pname;
    platforms = [ "x86_64-linux" ];
  };
}
