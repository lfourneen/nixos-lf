{ lib, stdenvNoCC, fetchurl }:

stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "agently-cli";
  version = "1.0.19";

  src = fetchurl {
    url = "https://registry.npmjs.org/@tencent-qqmail/agently-cli-linux-x64/-/agently-cli-linux-x64-${finalAttrs.version}.tgz";
    hash = "sha512-L1vJUJGPtu+/V+EVGa73kJFUt+CTuobGBrGKkoARJTheUwTUmjJcM5dV6jhu+BI5BKQdRvCVvSI5U9uoyNDX1Q==";
  };

  sourceRoot = "package";

  dontBuild = true;
  dontStrip = true;

  installPhase = ''
    runHook preInstall
    install -Dm0755 bin/agently-cli "$out/bin/agently-cli"
    runHook postInstall
  '';

  meta = {
    description = "Agent-first mail CLI for Agently (Tencent QQ Mail)";
    homepage = "https://agent.qq.com";
    license = lib.licenses.asl20;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
    mainProgram = "agently-cli";
    platforms = [ "x86_64-linux" ];
  };
})
