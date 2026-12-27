final: _prev:

let
  # Keep the existing Go toolchain independently of the Nixpkgs Mihomo recipe.
  inherit (final.unstable) buildGoModule fetchFromGitHub lib;

in
{
  mihomo = buildGoModule (finalAttrs: {
    pname = "mihomo";
    version = "1.19.36";

    src = fetchFromGitHub {
      owner = "MetaCubeX";
      repo = "mihomo";
      tag = "v${finalAttrs.version}";
      hash = "sha256-5AxPq3unmIZ5GbUqlDq7nIoyRk+rGk/6fs6gRT/DG8I=";
    };
    vendorHash = "sha256-uTtvsG24Rn91I1g8pABR33B/1ViXnDUhrUjTqXWVg7A=";

    __structuredAttrs = true;
    subPackages = [ "." ];
    tags = [ "with_gvisor" ];
    ldflags = [
      "-s" "-w"
      "-X github.com/metacubex/mihomo/constant.Version=${finalAttrs.version}"
    ];

    # Upstream's full suite uses the network. The managed build selects offline tests.
    doCheck = false;

    meta = {
      description = "Rule-based tunnel in Go";
      homepage = "https://github.com/MetaCubeX/mihomo";
      changelog = "https://github.com/MetaCubeX/mihomo/releases/tag/v${finalAttrs.version}";
      license = lib.licenses.gpl3Only;
      mainProgram = "mihomo";
    };
  });
}
