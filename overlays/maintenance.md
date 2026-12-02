# Overlay and desktop package maintenance

English | [简体中文](maintenance_CN.md)

Local overlay definitions are registered in [packages.nix](packages.nix). AppImage and portable
packages pin upstream release assets and hashes in their package expressions; other packages
follow their supplying input in [flake.lock](../flake.lock).

| Entry | Customization / maintenance |
| --- | --- |
| [packages.nix](packages.nix) | The locked Niri 26.04 uses a fixed-hash SHM screencast backport with package checks disabled. Retire the override once the selected source includes the SHM merge and screencasting has been verified. [Niri #1791](https://github.com/niri-wm/niri/pull/1791) |
| [dsh-desktop-appimage.nix](dsh-desktop-appimage.nix) | ASAR menu changes, bundled pnpm git-install behavior, unpack/executable preservation and Landlock launcher. Review exact JS anchors, bundled pnpm, sharp WASM and executable assets on each AppImage bump |
| [bilibili-appimage.nix](bilibili-appimage.nix) | Desktop command replacement and Wayland launcher; verify changed desktop layout and sandbox flags |
| [opencode-rune-appimage.nix](opencode-rune-appimage.nix) | Pins the x86_64 development AppImage and installs its desktop entry and hicolor icons. Verify the launcher and URL handler after release updates |
| [waywallen-appimage.nix](waywallen-appimage.nix) | The AppImage includes the plugin browser helper. The wrapper supplies WebKitGTK 4.1 and GIO TLS. Check the helper's availability and display recall with a missing saved wallpaper before retiring the startup fallback |
| [wemeet-cursor-hook.nix](wemeet-cursor-hook.nix) | Pinned external cursor-hook library, built from source; verify preload/cursor behavior with compositor updates |

The related Rime package override lives in [layout.nix](../system/config/layout.nix): it installs
the Rime Ice suggestion YAML as the default. Check upstream data filenames on upgrades.

When updating a release, review its asset layout and local patches as well as its version and
hash. Keep exact-match failures so changed upstream code requires review. Build the affected
package before activation and exercise the behavior it customizes: desktop launch, screencasting,
input, or plugin installation and persistence. For packages with native addons, include their
runtime loading paths in the check.

## Updating AppImage hashes

1. Set `url` to the new release's direct AppImage download URL for the
   architecture packaged by the overlay. Prefetch the file to get its SHA-256
   in SRI format.

   ```bash
   url='https://example.org/releases/app-linux-x86_64.AppImage'
   nix store prefetch-file --json --hash-type sha256 "$url" | jq -er .hash
   ```

   If you already downloaded the same asset, compute its hash locally.

   ```bash
   nix hash file --sri ./app-linux-x86_64.AppImage
   ```

   If upstream publishes a hexadecimal SHA-256 for that exact asset, you can
   convert it to SRI. Use the 64 hexadecimal digits after any `sha256:` prefix.

   ```bash
   nix hash convert --hash-algo sha256 --from base16 --to sri '<hex-digest>'
   ```

2. Update `version` and `hash` in the package expression. Copy the full
   `sha256-…` value, including any trailing `=`. Check that the resulting
   `url` points to the same asset used for the hash, then build the package.
