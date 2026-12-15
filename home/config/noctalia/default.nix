{ inputs, ... }:

{
  imports = [
    inputs.noctalia.homeModules.default
    ./noctalia.nix
    ./umbriel.nix
  ];
}
