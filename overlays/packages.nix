final: _prev:
{
  # bilibili-appimage.nix pins the upstream AppImage version and fetches it
  # from the GitHub release, so pure flake builds work without a local file.
  bilibili = final.callPackage ./bilibili-appimage.nix { };

  waywallen = final.callPackage ./waywallen-appimage.nix { };

  wemeet-cursor-hook = final.callPackage ./wemeet-cursor-hook.nix { };

  winc = final.callPackage ./winc-appimage.nix { };
}
