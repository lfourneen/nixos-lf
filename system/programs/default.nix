{
  imports = [
    # Folders
    ./mihomo
    # The FPGA tools' FHS environments require GTK 2, marked broken in Nixpkgs 26.11.
    #./fhs
    ./flatpak
    ./gost
    ./hermes
    ./systemd
    ./virtualisation

    # Files
    ./git.nix
    ./misc.nix
    ./mpd.nix
    ./nix-ld.nix
    ./prgs.nix
    #./rustdesk.nix
    ./sops.nix
    # The desktop SSH policy is declared in system/config/network/host.nix.
    #./ssh.nix
    ./steam.nix
    ./sunshine.nix
    ./udev.nix
  ];
}
