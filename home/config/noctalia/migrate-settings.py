"""Migrate saved overrides when the declarative Noctalia defaults change."""

import os
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

import tomlkit


def migrate(previous, settings):
    old_theme = previous.get("theme", {})
    if old_theme.get("mode") == "light":
        theme = settings.get("theme", {})
        for key in ("mode", "shell_mode"):
            if theme.get(key) == "light":
                del theme[key]

    if "niri" not in old_theme.get("templates", {}).get("builtin_ids", []):
        return

    bridge = settings.get("plugin_settings", {}).get("lfourneen/waywallen-bridge", {})
    if bridge.get("yield_wallpaper") is False:
        del bridge["yield_wallpaper"]

    templates = settings.get("theme", {}).get("templates", {}).get("builtin_ids", [])
    if "niri" in templates:
        templates.remove("niri")
        for name in ("luciole", "umbriel"):
            if name not in templates:
                templates.append(name)

    shell = settings.get("shell", {})
    if "niri_overview_type_to_launch_enabled" in shell:
        previous_choice = shell.pop("niri_overview_type_to_launch_enabled")
        shell.setdefault("umbriel_overview_type_to_launch_enabled", previous_choice)


def main():
    previous_path, settings_path = map(Path, sys.argv[1:])
    settings_path = settings_path.resolve()
    if not previous_path.is_file() or not settings_path.is_file():
        return
    try:
        previous = tomllib.loads(previous_path.read_text())
    except tomllib.TOMLDecodeError:
        return
    old_theme = previous.get("theme", {})
    if old_theme.get("mode") != "light" and "niri" not in old_theme.get("templates", {}).get("builtin_ids", []):
        return
    for _ in range(3):
        original = settings_path.read_bytes()
        try:
            settings = tomlkit.parse(original.decode())
        except tomlkit.exceptions.ParseError:
            print("Noctalia settings contain invalid TOML, skipping migration.", file=sys.stderr)
            return
        migrate(previous, settings)
        updated = tomlkit.dumps(settings).encode()
        if original == updated:
            return
        with TemporaryDirectory(dir=settings_path.parent) as workdir:
            replacement = Path(workdir) / settings_path.name
            replacement.write_bytes(updated)
            replacement.chmod(settings_path.stat().st_mode & 0o777)
            if settings_path.read_bytes() == original:
                os.replace(replacement, settings_path)
                return
    sys.exit("Noctalia settings changed during migration. Retry activation.")


if __name__ == "__main__":
    main()
