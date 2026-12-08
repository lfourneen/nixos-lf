{
  description = "NixOS Configuration";

  inputs = {
    nixpkgs = {
      type = "github";
      owner = "NixOS";
      repo = "nixpkgs";
      ref = "nixos-26.11";
    };

    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixos-unstable";

    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    impermanence = {
      url = "github:nix-community/impermanence";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    home-manager = {
      type = "github";
      owner = "nix-community";
      repo = "home-manager";
      ref = "release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    mcp-nixos = {
      url = "github:utensils/mcp-nixos";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # These refs advance after upstream CI publishes the binaries to Cachix.
    noctalia.url = "git+https://github.com/noctalia-dev/noctalia?ref=cachix&shallow=1";
    umbriel.url = "git+https://github.com/noctalia-dev/umbriel?ref=cachix&shallow=1";
    xdg-desktop-portal-umbriel.url = "git+https://github.com/noctalia-dev/xdg-desktop-portal-umbriel?ref=cachix&shallow=1";
    noctalia-greeter.url = "git+https://github.com/noctalia-dev/noctalia-greeter?ref=cachix&shallow=1";
    luciole.url = "git+https://github.com/noctalia-dev/luciole?ref=cachix&shallow=1";

    nix-flatpak.url = "github:gmodena/nix-flatpak";

    hermes-agent = {
      type = "github";
      owner = "NousResearch";
      repo = "hermes-agent";
      ref = "v0.23.6";
    };

    llm-agents.url = "github:numtide/llm-agents.nix";
  };

  outputs = { self, nixpkgs, home-manager, ... }@inputs:

  let
    system = "x86_64-linux";

    # Data compatibility baseline. Bump with the release branches after
    # reviewing breaking changes and migrating application data.
    stateVersion = "26.11";

  in
  {
    checks.${system} = import ./tests/checks.nix { inherit self nixpkgs system; };

    nixosConfigurations.lfour = nixpkgs.lib.nixosSystem {
      inherit system;

      specialArgs = { inherit inputs; };

      modules = [
        # System config
        ./system

        # Proper nixpkgs configuration module
        {
          system.stateVersion = stateVersion;

          nixpkgs = {
            overlays = [
              # Custom overlays
              (import ./overlays)

              # MCP NixOS overlay
              (final: prev: {
                mcp-nixos = inputs.mcp-nixos.packages.${prev.stdenv.hostPlatform.system}.default;
              })

              # LLM agents overlay
              (final: prev: {
                dsh = inputs.llm-agents.packages.${prev.stdenv.hostPlatform.system}.dsh;
                #oh-my-opencode = inputs.llm-agents.packages.${prev.stdenv.hostPlatform.system}.oh-my-opencode;
              })

              # Shared nixpkgs-unstable as pkgs.unstable.*
              (final: prev: {
                unstable = import inputs.nixpkgs-unstable {
                  system = prev.stdenv.hostPlatform.system;
                  config = prev.config // {
                    allowUnfree = true;
                  };
                };
              })
            ];
            config.allowUnfree = true;
          };
        }

        # Home Manager Integration
        home-manager.nixosModules.home-manager
        {
          home-manager = {
            useGlobalPkgs = true;
            useUserPackages = true;
            backupFileExtension = "backup";

            extraSpecialArgs = {
              inherit inputs;

            };
            users.lfour = {
              imports = [ ./home ];
              home.stateVersion = stateVersion;
            };
          };
        }

        # File System
        inputs.disko.nixosModules.default
        inputs.impermanence.nixosModules.impermanence

        # Sops(secrets managemnet)
        inputs.sops-nix.nixosModules.sops

        # Flatpak
        inputs.nix-flatpak.nixosModules.nix-flatpak

        # Hermes Agent
        inputs.hermes-agent.nixosModules.default
      ];
    };
  };
}
