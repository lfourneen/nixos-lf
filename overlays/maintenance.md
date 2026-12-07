# Overlay and desktop package maintenance

English | [简体中文](maintenance_CN.md)

Local overlays are registered in [packages.nix](packages.nix). AppImage and portable packages pin upstream release URLs and hashes right in their expressions, while everything else tracks its input in [flake.lock](../flake.lock).

| Entry | Customization / maintenance |
| --- | --- |
| [packages.nix](packages.nix) | Pinned Niri 26.04 carries a fixed-hash SHM screencast backport with package checks disabled; drop this override once the active source includes the SHM merge and screencasting is verified ([Niri #1791](https://github.com/niri-wm/niri/pull/1791)) |
| [dsh-desktop-appimage.nix](dsh-desktop-appimage.nix) | ASAR menu tweaks, bundled `pnpm` git-install handling, unpack/executable permissions, and Landlock launcher; check exact JS anchors, bundled `pnpm`, sharp WASM, and executable assets on every AppImage bump |
| [bilibili-appimage.nix](bilibili-appimage.nix) | Desktop command replacement and Wayland launcher; verify desktop layout changes and sandbox flags |
| [opencode-rune-appimage.nix](opencode-rune-appimage.nix) | Pins the x86_64 development AppImage and installs its desktop entry and hicolor icons; verify the launcher and URL handler after updates |
| [waywallen-appimage.nix](waywallen-appimage.nix) | Bundles the plugin browser helper, with the wrapper supplying WebKitGTK 4.1 and GIO TLS; verify helper availability and display recall with a missing saved wallpaper before retiring the startup fallback |
| [wemeet-cursor-hook.nix](wemeet-cursor-hook.nix) | Pinned external cursor-hook library built from source; verify preload and cursor behavior after compositor updates |

The related Rime override lives in [layout.nix](../system/config/layout.nix) and sets Rime Ice's suggestion YAML as the default—keep an eye on upstream data filenames when upgrading.

Whenever you bump a release, check the asset layout and local patches rather than just updating `version` and `hash`. Keep exact-match patch failures strict so upstream code changes force a review. Build the updated package before activating it and test whatever it customizes—desktop launch, screencasting, input, or plugin installation and persistence (including runtime load paths for packages with native addons).

## Updating AppImage hashes

1. Point `url` to the new release's direct AppImage download URL for the packaged architecture, then prefetch it to get the SRI SHA-256 hash:

   ```bash
   url='https://example.org/releases/app-linux-x86_64.AppImage'
   nix store prefetch-file --json --hash-type sha256 "$url" | jq -er .hash
   ```

   If you already have the file locally, hash it directly instead:

   ```bash
   nix hash file --sri ./app-linux-x86_64.AppImage
   ```

   If upstream only publishes a hex SHA-256 for that exact asset, convert the 64 hex digits (stripping any `sha256:` prefix) to SRI:

   ```bash
   nix hash convert --hash-algo sha256 --from base16 --to sri '<hex-digest>'
   ```

2. Update `version` and `hash` in the package expression with the full `sha256-…` string (including any trailing `=`), double-check that `url` matches the asset you hashed, and build the package.
