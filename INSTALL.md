# Installing Kaal Assist

## Quick start on this computer

Run these commands in a terminal:

```sh
cd /home/kaal/kaal-code-assistant
chmod +x install.sh
./install.sh --list
./install.sh --dry-run
./install.sh --all
```

Then reload VS Code windows and restart JetBrains IDEs. Open **Kaal Assist**,
choose **Google Gemini**, click **API key**, enter your Gemini API key, and
click **Refresh models**. Select a model and send a task. Do not put API keys
in the installer, repository, or chat messages.

Use **Ask** to explain or search code. Use **Agent** to propose edits. Each edit
opens a diff and requires **Apply**; rejected edits are not written. Commands
are disabled until you enable **Allow commands**, and every command asks first.

For local use, choose **Ollama** and refresh. Keep your Ollama or K.A.A.L server
running. No cloud key or Windsurf credits are needed for local inference.

## Supported native IDEs

| Family | Installer support |
| --- | --- |
| VS Code, VS Code Insiders | Detects `code` / `code-insiders` on PATH |
| VSCodium | Detects `codium` / `codium-insiders` |
| Cursor | Detects `cursor` |
| Windsurf editor | Detects `windsurf` / `windsurf-next`; installs a separate assistant panel |
| IntelliJ IDEA, CLion, PyCharm, WebStorm, GoLand, Rider, RustRover, PhpStorm, RubyMine, DataGrip, DataSpell, Aqua | Detects standard JetBrains plugin directories for IDE versions 2025.3–2026.2 |
| Android Studio | Detects corresponding standard Google plugin directories in the supported version range; custom directories can be supplied |
| Other editors | Run `python3 tools/cli.py` in their integrated terminal |

The two native packages use different IDE APIs. “Universal” here means a shared
backend plus adapters for these families; it does not mean the same binary can
load into Eclipse, Vim or every other editor. CLI availability depends on the
editor distribution, and compatibility with VS Code forks is not independently
certified by their vendors. Remote SSH, WSL and container extension hosts need
Python and the model endpoint accessible from that host.

## Target one IDE or family

```sh
./install.sh --ide code
./install.sh --ide jetbrains
./install.sh --ide jetbrains:IdeaIC2026.2
```

Use IDs printed by `--list`. Explicit nonstandard paths:

```sh
./install.sh --vscode-cli /path/to/editor-cli --ide vscode
./install.sh --jetbrains-dir /path/to/IDE/plugins --ide jetbrains
```

An explicit `--jetbrains-dir` must be the directory containing individual plugin
folders, not the IDE installation root.

## Windows

Install Python 3.9+ with the Python launcher, then open PowerShell:

```powershell
cd "$HOME\kaal-code-assistant"
.\install.ps1 --list
.\install.ps1 --dry-run
.\install.ps1 --all
```

If PowerShell's script policy blocks the launcher, invoke Python directly:

```powershell
py -3 tools/install.py --all
```

There is no need to change machine-wide execution policy. Git Bash can also run
`sh install.sh --all` when Python is on PATH.

## Build from source

Python 3.9+ is required at runtime. VS Code packages need no Node/npm build step.
To build the JetBrains package, use an installed JetBrains IDE as the SDK. The
build prefers that IDE's bundled compiler, matching the SDK's Java version. If
it has no compiler, use a matching JDK on PATH (JDK 21 for the 2025.3 SDK; newer
SDKs can require a newer JDK). Output targets Java 21. Existing compatible
packages in `dist/` can be installed without rebuilding:

```sh
./install.sh --all --skip-build
```

Build commands:

```sh
python3 tools/build.py --target vscode
python3 tools/build.py --target jetbrains --ide-home /path/to/jetbrains-ide
python3 tools/build.py --target all
```

You can alternatively set `KAAL_IDE_HOME` to the installed IDE directory, which
must contain `product-info.json` and `lib/`. No IDE SDK or dependency is downloaded.
Packages are:

- `dist/kaal-code-assistant-0.1.0.vsix`
- `dist/kaal-assist-jetbrains-0.1.0.zip`

Manual install is also supported: **Extensions → Install from VSIX** in VS Code,
or **Settings → Plugins → gear → Install Plugin from Disk** in JetBrains.

## Recovery and removal

The installer updates only Kaal Assist. Replaced JetBrains plugin directories
are backed up under `.install-backups/`; `.install-state.json` records the last
installation results. Existing provider keys remain in the IDE credential store.

To uninstall from all detected IDEs:

```sh
./install.sh --all --uninstall
```

To remove it from one IDE, combine `--uninstall` with `--ide`. The installer checks
the JetBrains plugin identity before deleting its folder. Reload/restart afterward.
To remove a saved provider key, use **Kaal Assist: Remove Provider API Key** in
VS Code or **Remove key** in the JetBrains panel before uninstalling.

## Troubleshooting

- **No IDE detected:** put its launcher on PATH or pass an explicit path option.
- **Python failed to start:** set **Kaal Assist → Python Path** in VS Code, or
  **Settings** in the JetBrains panel, to your Python 3.9+ executable.
- **No Gemini models:** check that the key is an active Gemini API key associated
  with the intended AI Studio billing project, then refresh. API credits and
  consumer chat subscriptions are separate.
- **Ollama unavailable:** start the server or enter its loopback URL in settings.
- **Existing file has unsaved changes:** save/discard your edits, then let the
  assistant read the file again before approving its change.
- **Local model cannot use tools:** choose Ask mode with active-editor context,
  or select a model that advertises tool calling.

The installer neither installs model runtimes nor downloads model weights, and
it never needs your provider API keys.
