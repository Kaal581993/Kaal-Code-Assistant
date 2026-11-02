#!/usr/bin/env python3
"""Install Kaal Assist into detected VS Code-family and JetBrains IDEs."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

from build import ROOT, VERSION, build

EXTENSION_ID = "kaal.kaal-code-assistant"
PRODUCT = re.compile(r"^(?:IntelliJIdea|IdeaIC|PyCharmCE|PyCharm|WebStorm|CLion|GoLand|Rider|RustRover|DataGrip|RubyMine|PhpStorm|DataSpell|AndroidStudio|Aqua)(20\d\d)\.(\d)")


def detect_ides():
    result, seen = [], set()
    commands = ("code", "code-insiders", "codium", "codium-insiders", "cursor", "windsurf", "windsurf-next")
    for command in commands:
        executable = shutil.which(command)
        if executable:
            identity = str(Path(executable).resolve())
            if identity not in seen:
                result.append({"id": command, "family": "vscode", "name": command, "path": executable})
                seen.add(identity)
    home = Path.home()
    if sys.platform == "darwin":
        parents = [home / "Library/Application Support/JetBrains", home / "Library/Application Support/Google"]
    elif os.name == "nt":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData/Roaming")))
        parents = [appdata / "JetBrains", appdata / "Google"]
    else:
        data = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local/share")))
        parents = [data / "JetBrains", data / "Google"]
    for parent in parents:
        if not parent.is_dir():
            continue
        for folder in sorted(parent.iterdir()):
            match = PRODUCT.match(folder.name)
            if not match or not folder.is_dir():
                continue
            version = (int(match.group(1)), int(match.group(2)))
            if version < (2025, 3) or version > (2026, 2):
                continue
            plugin_dir = folder / "plugins" if sys.platform == "darwin" or os.name == "nt" else folder
            if parent.name == "Google" and sys.platform not in ("darwin",) and os.name != "nt":
                plugin_dir = folder  # Android Studio uses the Linux XDG plugin directory.
            result.append({"id": "jetbrains:" + folder.name, "family": "jetbrains", "name": folder.name,
                           "path": str(plugin_dir)})
    return result


def safe_extract(archive, destination):
    destination = Path(destination).resolve()
    for item in archive.infolist():
        target = (destination / item.filename).resolve()
        if not target.is_relative_to(destination):
            raise ValueError("Unsafe path in plugin archive.")
        if (item.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("Symlinks are not permitted in a plugin archive.")
    archive.extractall(destination)


def owns_jetbrains(path):
    jar = path / "lib/kaal-assist.jar"
    if not jar.is_file():
        return False
    try:
        with zipfile.ZipFile(jar) as archive:
            return "<id>com.kaal.assist</id>" in archive.read("META-INF/plugin.xml").decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def install_jetbrains(ide, artifact, backup_root):
    destination = Path(ide["path"]) / "kaal-assist"
    backup = None
    if destination.exists():
        if not owns_jetbrains(destination):
            raise ValueError("Refusing to replace an unrelated folder: " + str(destination))
        backup = backup_root / ide["name"] / "kaal-assist"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(destination), str(backup))
    try:
        with zipfile.ZipFile(artifact) as archive:
            safe_extract(archive, Path(ide["path"]))
        if not owns_jetbrains(destination):
            raise ValueError("The extracted plugin failed its identity check.")
    except Exception:
        if destination.exists():
            shutil.rmtree(destination)
        if backup:
            shutil.move(str(backup), str(destination))
        raise
    return {"ide": ide["id"], "path": str(destination), "backup": str(backup) if backup else None}


def selected_ides(args):
    detected = detect_ides()
    for folder in args.jetbrains_dir:
        path = Path(folder).expanduser().resolve()
        detected.append({"id": "jetbrains:custom-" + path.parent.name, "family": "jetbrains", "name": path.parent.name,
                         "path": str(path)})
    for executable in args.vscode_cli:
        path = shutil.which(executable) or str(Path(executable).expanduser().resolve())
        detected.append({"id": "vscode:custom-" + Path(path).stem, "family": "vscode", "name": Path(path).stem, "path": path})
    if args.ide:
        selected = [ide for ide in detected if ide["id"] in args.ide or ide["family"] in args.ide]
        missing = [value for value in args.ide if not any(value in (i["id"], i["family"]) for i in detected)]
        if missing:
            raise ValueError("IDE not detected: " + ", ".join(missing) + ". Use --list or an explicit path option.")
    else:
        selected = detected
    # Avoid installing twice when explicit and automatic detection refer to the same directory.
    return list({(i["family"], str(Path(i["path"]).resolve())): i for i in selected}.values())


def artifacts_for(ides, skip_build, ide_home):
    families = {ide["family"] for ide in ides}
    result = {"vscode": ROOT / "dist" / f"kaal-code-assistant-{VERSION}.vsix",
              "jetbrains": ROOT / "dist" / f"kaal-assist-jetbrains-{VERSION}.zip"}
    for family in sorted(families):
        artifact = result[family]
        sources = list((ROOT / "backend").glob("*.py")) + [ROOT / name for name in
                   ("README.md", "INSTALL.md", "VALIDATION.md", "LICENSE", "tools/build.py")]
        sources += [p for p in (ROOT / ("vscode" if family == "vscode" else "jetbrains")).rglob("*") if p.is_file()]
        outdated = not artifact.exists() or max(p.stat().st_mtime for p in sources) > artifact.stat().st_mtime
        if outdated and not skip_build:
            build(family, ide_home)
        if not artifact.is_file():
            raise ValueError("Missing package: " + str(artifact) + ". Run the build first.")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="install in every detected supported IDE (default)")
    parser.add_argument("--list", action="store_true", help="list supported installed IDEs and exit")
    parser.add_argument("--dry-run", action="store_true", help="show the plan without building or writing anything")
    parser.add_argument("--ide", action="append", help="IDE ID from --list, or family vscode/jetbrains; repeatable")
    parser.add_argument("--jetbrains-dir", action="append", default=[], help="explicit JetBrains plugins directory")
    parser.add_argument("--vscode-cli", action="append", default=[], help="explicit VS Code-compatible executable")
    parser.add_argument("--ide-home", help="installed JetBrains IDE used as a build SDK")
    parser.add_argument("--skip-build", action="store_true", help="install existing packages without rebuilding")
    parser.add_argument("--uninstall", action="store_true", help="remove only Kaal Assist from the selected IDEs")
    args = parser.parse_args(argv)
    try:
        if sys.version_info < (3, 9):
            raise ValueError("Python 3.9 or newer is required.")
        ides = selected_ides(args)
        if not ides:
            print("No supported IDEs detected. See INSTALL.md for explicit path options and terminal use.")
            return 0 if args.list or args.dry_run else 1
        for ide in ides:
            print(ide["id"] + " -> " + ide["path"])
        if args.list:
            return 0
        if args.dry_run:
            print("Would", "uninstall" if args.uninstall else "install", "Kaal Assist in", len(ides), "IDE(s). No files changed.")
            return 0
        artifacts = {} if args.uninstall else artifacts_for(ides, args.skip_build, args.ide_home)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backups = ROOT / ".install-backups" / stamp
        records, errors = [], []
        for ide in ides:
            try:
                if ide["family"] == "vscode":
                    command = [ide["path"], "--uninstall-extension", EXTENSION_ID] if args.uninstall else [
                        ide["path"], "--install-extension", str(artifacts["vscode"]), "--force"]
                    subprocess.run(command, check=True, timeout=120)
                    records.append({"ide": ide["id"], "extension": EXTENSION_ID})
                elif args.uninstall:
                    path = Path(ide["path"]) / "kaal-assist"
                    if path.exists():
                        if not owns_jetbrains(path):
                            raise ValueError("Refusing to remove an unrelated folder: " + str(path))
                        shutil.rmtree(path)
                    records.append({"ide": ide["id"], "removed": str(path)})
                else:
                    records.append(install_jetbrains(ide, artifacts["jetbrains"], backups))
                print("Removed:" if args.uninstall else "Installed:", ide["id"])
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(ide["id"] + ": " + str(exc))
        state = {"version": VERSION, "operation": "uninstall" if args.uninstall else "install",
                 "created": stamp, "ides": records, "errors": errors}
        (ROOT / ".install-state.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        for error in errors:
            print("Failed:", error, file=sys.stderr)
        print("Reload VS Code windows and restart JetBrains IDEs to load the change.")
        print("Setup: open Kaal Assist, choose Gemini, add your API key, then Refresh models.")
        return 1 if errors else 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Installer error:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
