{
  imports = [
    ./matlab.nix

    # The FPGA runtimes below need GTK 2, marked broken in Nixpkgs 26.11.
    # ./fd.nix
    # ./questa.nix
    # ./td.nix
    # ./xilinx.nix
  ];
}
