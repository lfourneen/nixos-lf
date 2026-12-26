{ pkgs, ... }:

{
  environment.systemPackages = with pkgs; [
    # Base libs
    openssl

    # Base cli
    age
    bat
    dig
    duf
    fd
    file
    jq
    iotop
    lsd
    lshw
    lsof
    pciutils
    procps
    psutils
    sops
    tree
    usbutils

    # Media
    imv
    mpv

    # Sandbox
    bubblewrap
    e2fsprogs
    landrun
    trash-cli

    # Search & files
    gnome-text-editor
    ripgrep-all
    yazi

    # Git & GitHub
    gh

    # Archives
    p7zip
    unrar
    unzip
    zip

    # Download
    aria2
    wget

    # Network
    dhcpcd
    networkmanagerapplet

    # Monitoring
    btop
    fastfetch
    lm_sensors

    # Hardware
    vdpauinfo

    # Editors
    neovim
    winc

    # MCP
    context7-mcp
    mcp-nixos
    mcp-server-fetch
    pkgs.unstable.open-websearch
    pybibget
    python3Packages.arxiv2bib
    
    # LSP
    basedpyright
    gopls
    typescript-language-server

    # Document
    poppler-utils
    pandoc
    tesseract
    qpdf
    mupdf

    # Media
    ffmpeg-full
  ];
}
