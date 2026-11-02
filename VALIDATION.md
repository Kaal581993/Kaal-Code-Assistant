# Validation of the first local release

Validated on Linux on 2026-11-02.

- 26 Python tests pass: provider request/response handling, Gemini thought
  signatures, OpenAI stateless tool continuation, Claude and Ollama tool results,
  model discovery, review acceptance/rejection, read-only mode, path/symlink and
  credential-file boundaries, concurrent edits, command timeout, request limits,
  truncated output, installer dry run and archive traversal checks.
- 2 Node tests pass for VS Code file-review path and concurrent-change checks.
- Python source parses using the Python 3.9 grammar; JavaScript and shell syntax
  checks pass.
- JetBrains code compiles against both the installed 2025.3 SDK (Java 21) and
  2026.2 SDK (its bundled Java 25 compiler), targeting Java 21 bytecode.
- VS Code accepts and installs the generated VSIX as
  `kaal.kaal-code-assistant@0.1.0`.
- JetBrains packages are installed and their identity/resources verified in
  CLion2026.2, IdeaIC2026.1, IdeaIC2026.2 and IntelliJIdea2025.3 plugin profiles.
- A live local Ollama request through the existing K.A.A.L router returned the
  exact requested response `KAAL_LOCAL_OK` using `kaal-qwen2.5-coder:1.5b`.

Cloud adapters are tested with recorded-shape mock responses, not live account
generation: no Gemini, Anthropic or OpenAI API key was copied into the new plugin
and no paid cloud inference was run. Enter your key through the IDE's API-key
dialog, refresh models, then send a small task to verify your account access.

Local agent quality needs validation per model. The 1.5B model answered a plain
chat request but returned a JSON example instead of native tool calls in the tool
test. A 4B model's cold tool request exceeded the 60-second external test timeout.
The bridge does not execute tool examples parsed from prose; it displays a notice
instead. Use Gemini for agent tasks until a local model's native tool calling is
confirmed. The packages do not claim to make every local model a reliable agent.

Interactive IDE dialogs have not been exercised through a full GUI automation
suite. macOS, Windows and VS Code forks have portable source/adapters but have
not been tested natively in this session. This is a first local version, not a
marketplace-certified release.
