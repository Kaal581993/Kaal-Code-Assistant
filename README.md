# Kaal Assist

See [validation and known limits](VALIDATION.md) for what has been tested in this first local release.

A lightweight consumer coding assistant for **your Gemini API credits**, Claude,
OpenAI/Codex API models, and locally installed Ollama models. No Windsurf credits,
Antigravity installation, gateway account, or plugin subscription is required.
Cloud providers bill your own API account; local inference uses your computer.

Native clients share one small Python backend. The VS Code client uses a minimal
sidebar; JetBrains uses native Swing controls and the IDE diff viewer, without
JCEF or a separate browser application. No background model or indexing service
is started by the plugin.

## Install

The source repository is `~/kaal-code-assistant`.

Linux and macOS:

```sh
cd ~/kaal-code-assistant
chmod +x install.sh
./install.sh --list
./install.sh --dry-run
./install.sh --all
```

The installer detects supported IDEs and installs the local packages. Restart
JetBrains IDEs and reload VS Code windows afterward.

Windows PowerShell:

```powershell
cd "$HOME\kaal-code-assistant"
.\install.ps1 --list
.\install.ps1 --all
```

You can also invoke the installer directly on any platform:

```sh
python3 tools/install.py --all
```

See [INSTALL.md](INSTALL.md) for supported IDE families, targeted installs,
building packages and uninstalling.

## Start coding

**VS Code family:** open the **Kaal Assist** activity-bar icon or run
`Kaal Assist: Open Assistant` from the command palette.

**JetBrains:** open **View → Tool Windows → Kaal Assist**.

1. Choose **Google Gemini**.
2. Click **Add API key** / **API key** and enter your Google AI Studio API key.
   Keys are saved in VS Code SecretStorage or JetBrains PasswordSafe, never
   source files or command-line arguments. Do not paste your key into chat.
3. Click **Refresh models** to list models available to your key. You can also
   enter a model ID manually.
4. Use **Ask** to explain and search your project, or **Agent** to propose changes.
5. Review each diff and choose **Apply** or **Reject**. Terminal tools are off
   by default; enabling them still requires approval for each command.

For local inference, choose **Ollama** and refresh models. The backend checks
`OLLAMA_HOST`, the K.A.A.L router on port 11436, and standard Ollama on port 11434.
An explicit local endpoint can be set in the plugin's settings. The model server
must already be running; the plugin does not download weights or load a model
until you send a prompt.

## Provider access

| Provider | Credential | Transport |
| --- | --- | --- |
| Google Gemini | Google AI Studio Gemini API key | Direct Gemini API |
| Claude | Anthropic API key | Direct Messages API |
| OpenAI / Codex API models | OpenAI API key with access to the selected model | Direct Responses API |
| Ollama | No key for a local server | Local Ollama chat API |

A consumer chat subscription and an API balance are different products. A
Gemini/Google AI Pro subscription alone does not establish Gemini API credits.
Check the project and billing account associated with your key in AI Studio.
This plugin uses API credentials, not consumer Google/Claude/ChatGPT login tokens.
Account access, quotas and model availability remain controlled by each provider.

Google's consumer Code Assist deprecation does not prevent using the Gemini API
in a separate coding assistant. Official sources:
[Google's deprecation notice](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals),
[Gemini API billing](https://ai.google.dev/gemini-api/docs/billing),
[Gemini function calling](https://ai.google.dev/gemini-api/docs/function-calling),
[OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling),
[Claude Messages](https://platform.claude.com/docs/en/api/messages),
[Ollama chat](https://docs.ollama.com/api/chat).

## Scope of version 0.1

- Project file listing, literal search and paginated reads.
- Active-file / selected-code context, explicitly controlled in the UI.
- Multi-step coding tasks with a configurable request limit (default: 8).
- Exact replacements, new files and full-file changes reviewed in IDE diffs.
- Dirty-file and concurrent-change checks before applying edits.
- Optional commands with individual approval, timeout and bounded displayed output.
- Actual token counts reported by the selected provider.
- Stop controls; no automatic fallback to a paid provider.

This is a local first release. Responses arrive per model step rather than token
by token. Conversations live in the tool-window session, are not written to disk,
and reset when switching providers or starting a new chat. Tools skip dependency,
generated and credential files; reads are bounded and stay within the selected
workspace. It is a permission-based coding tool, not an operating-system sandbox.

Local models that do not support tool calling work in Ask mode with editor
context, but cannot perform agentic file operations. Model quality and memory
requirements depend on the chosen model. Native clients cover VS Code-based and
JetBrains IDEs, not every editor's plugin API; a terminal client is also included.

## Development

Requires Python 3.9+. Building JetBrains support also requires an installed IDE
as the SDK and its bundled compiler (or a matching JDK 21+). No Python or Node
packages are needed.

```sh
python3 -m unittest discover -s tests -v
node vscode/test/paths.test.js
python3 tools/build.py --target all
```

Artifacts are written to `dist/`. The repository is local Git; no remote
repository or marketplace publication is created by installation.

Terminal use from any editor:

```sh
python3 ~/kaal-code-assistant/tools/cli.py --provider gemini --workspace /path/to/project --agent
python3 ~/kaal-code-assistant/tools/cli.py --provider ollama --list-models
```
