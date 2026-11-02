#!/usr/bin/env python3
"""Build dependency-free IDE packages using Python and an installed JetBrains SDK."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0"


def ide_homes():
    explicit = os.environ.get("KAAL_IDE_HOME")
    candidates = [Path(explicit)] if explicit else []
    candidates += list((Path.home() / ".local/share/JetBrains").glob("idea-IU-*"))
    candidates += [Path("/usr/share/idea"), Path("/opt/clion")]
    candidates += list(Path("/Applications").glob("*.app/Contents")) if Path("/Applications").exists() else []
    return [p for p in candidates if (p / "lib").is_dir() and (p / "product-info.json").exists()]


def build_vscode(output):
    source = ROOT / "vscode"
    package = json.loads((source / "package.json").read_text())
    engines = escape(package["engines"]["vscode"], {'"': '&quot;'})
    manifest = f'''<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
<Metadata><Identity Language="en-US" Id="kaal-code-assistant" Version="{VERSION}" Publisher="kaal"/>
<DisplayName>Kaal Assist</DisplayName><Description xml:space="preserve">Your keys and local models: a lightweight coding assistant.</Description>
<Tags>AI,Gemini,Ollama,BYOK</Tags><Categories>AI,Other</Categories><GalleryFlags>Public</GalleryFlags>
<Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="{engines}"/>
<Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace"/>
<Property Id="Microsoft.VisualStudio.Code.ExecutesCode" Value="true"/></Properties>
<License>extension/LICENSE</License></Metadata>
<Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
<Dependencies/><Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
<Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>
<Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENSE" Addressable="true"/></Assets></PackageManifest>'''
    content_types = '''<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="py" ContentType="text/plain"/><Default Extension="md" ContentType="text/markdown"/><Default Extension="svg" ContentType="image/svg+xml"/><Default Extension="css" ContentType="text/css"/><Default Extension="html" ContentType="text/html"/><Default Extension="vsixmanifest" ContentType="text/xml"/><Default Extension="xml" ContentType="text/xml"/><Default Extension="" ContentType="text/plain"/></Types>'''
    destination = output / f"kaal-code-assistant-{VERSION}.vsix"
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("extension.vsixmanifest", manifest)
        archive.writestr("[Content_Types].xml", content_types)
        for path in source.rglob("*"):
            if path.is_file() and "test" not in path.relative_to(source).parts:
                archive.write(path, "extension/" + path.relative_to(source).as_posix())
        for path in (ROOT / "backend").glob("*.py"):
            archive.write(path, "extension/backend/" + path.name)
        for name in ("README.md", "INSTALL.md", "VALIDATION.md", "LICENSE"):
            archive.write(ROOT / name, "extension/" + name)
    return destination


def build_jetbrains(output, ide_home=None):
    homes = [Path(ide_home).expanduser()] if ide_home else ide_homes()
    if not homes:
        raise ValueError("To compile JetBrains support, set KAAL_IDE_HOME to an installed IDE, or pass --ide-home. See README.")
    sdk = homes[0]
    bundled = sdk / "jbr/bin" / ("javac.exe" if os.name == "nt" else "javac")
    compiler = str(bundled) if bundled.exists() else shutil.which("javac")
    if not compiler:
        raise ValueError("Building JetBrains support needs JDK 21 (javac). VS Code builds do not require Java.")
    classes = ROOT / "build/jetbrains/classes"
    if classes.exists():
        shutil.rmtree(classes)
    classes.mkdir(parents=True)
    sources = sorted((ROOT / "jetbrains/src").rglob("*.java"))
    classpath = os.pathsep.join(str(p) for p in sorted((sdk / "lib").glob("*.jar")))
    command = [compiler, "--release", "21", "-encoding", "UTF-8", "-proc:none", "-classpath", classpath,
               "-d", str(classes)] + [str(p) for p in sources]
    response = ROOT / "build/jetbrains/javac.args"
    # javac response-file quoting is independent of the shell and handles spaces.
    response.write_text("\n".join('"' + a.replace("\\", "\\\\").replace('"', '\\"') + '"' for a in command[1:]), encoding="utf-8")
    subprocess.run([compiler, "@" + str(response)], check=True)
    jar = ROOT / "build/jetbrains/kaal-assist.jar"
    with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n\n")
        for folder in (classes, ROOT / "jetbrains/resources"):
            for path in folder.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(folder).as_posix())
        for path in (ROOT / "backend").glob("*.py"):
            archive.write(path, "backend/" + path.name)
    destination = output / f"kaal-assist-jetbrains-{VERSION}.zip"
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(jar, "kaal-assist/lib/kaal-assist.jar")
    return destination


def build(target="all", ide_home=None):
    output = ROOT / "dist"; output.mkdir(exist_ok=True)
    artifacts = []
    if target in ("all", "vscode"):
        artifacts.append(build_vscode(output))
    if target in ("all", "jetbrains"):
        artifacts.append(build_jetbrains(output, ide_home))
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("all", "vscode", "jetbrains"), default="all")
    parser.add_argument("--ide-home", help="Installed JetBrains IDE used as the compilation SDK")
    args = parser.parse_args()
    try:
        for artifact in build(args.target, args.ide_home):
            print("Built:", artifact, "(" + str(artifact.stat().st_size) + " bytes)")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("Build failed:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
