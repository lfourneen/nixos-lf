final: _prev:
{
  # bilibili-appimage.nix pins the upstream AppImage version and fetches it
  # from the GitHub release, so pure flake builds work without a local file.
  bilibili = final.callPackage ./bilibili-appimage.nix { };

  dsh-desktop = final.callPackage ./dsh-desktop-appimage.nix { };

  opencode-rune = final.callPackage ./opencode-rune-appimage.nix { };

  waywallen = final.callPackage ./waywallen-appimage.nix { };

  wemeet-cursor-hook = final.callPackage ./wemeet-cursor-hook.nix { };
}
