"""Bounded workspace access and preparation of changes for IDE review."""
import fnmatch
import hashlib
import os
from pathlib import Path
import subprocess


SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
             ".gradle", ".idea", ".vscode", ".next", "build", "target", "dist", ".cache",
             ".ssh", ".aws", ".gnupg", ".kube", ".codex", ".gemini", ".codeium", ".docker",
             ".config", ".local", ".ollama"}
MAX_FILE = 1024 * 1024


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Workspace:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError("Open a project folder before starting the assistant.")
        self.read_hashes = {}

    def path(self, value):
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("A relative workspace file path is required.")
        relative = Path(value)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Paths must be relative and stay inside the workspace.")
        if any(p.lower() in SKIP_DIRS for p in relative.parts):
            raise ValueError("Generated, dependency and IDE-internal directories are excluded.")
        if any(p == ".env" or p.startswith(".env.") or p.endswith((".key", ".pem", ".p12"))
               or p in ("credentials.json", "secrets.json", ".git-credentials", ".netrc", ".npmrc", ".pypirc")
               for p in (part.lower() for part in relative.parts)):
            raise ValueError("Credential files are excluded from automatic workspace tools.")
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("The path resolves outside the workspace.")
        return path

    def files(self, pattern="*", limit=150):
        limit = max(1, min(int(limit), 500))
        names = None
        try:
            result = subprocess.run(["git", "-C", str(self.root), "ls-files", "-z", "--cached",
                                     "--others", "--exclude-standard"], capture_output=True, timeout=5)
            if result.returncode == 0 and len(result.stdout) <= 4 * 1024 * 1024:
                names = result.stdout.decode("utf-8", errors="replace").split("\x00")
        except (OSError, subprocess.TimeoutExpired):
            pass
        if names is None:
            names = []
            for directory, folders, files in os.walk(self.root, followlinks=False):
                folders[:] = sorted(p for p in folders if p not in SKIP_DIRS and
                                    not (Path(directory) / p).is_symlink())
                for name in sorted(files):
                    names.append((Path(directory) / name).relative_to(self.root).as_posix())
                    if len(names) >= 10000:
                        break
                if len(names) >= 10000:
                    break
        selected = []
        for name in sorted(set(names)):
            if not name or not (fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(Path(name).name, pattern)):
                continue
            try:
                path = self.path(name)
                if path.is_file():
                    selected.append(name)
            except (OSError, ValueError):
                continue
            if len(selected) >= limit:
                break
        return {"files": selected, "limit": limit, "possibly_more": len(selected) == limit}

    def read(self, name, start_line=1, line_count=100):
        path = self.path(name)
        raw = path.read_bytes()
        if len(raw) > MAX_FILE or b"\x00" in raw:
            raise ValueError("This file is binary or larger than 1 MiB.")
        text = raw.decode("utf-8-sig")
        self.read_hashes[str(path)] = sha256(raw)
        lines = text.splitlines(keepends=True)
        start = max(1, int(start_line))
        count = max(1, min(200, int(line_count)))
        content = "".join(lines[start - 1:start - 1 + count])
        return {"path": name, "start_line": start, "total_lines": len(lines),
                "content": content[:10000], "truncated": len(content) > 10000 or start - 1 + count < len(lines)}

    def search(self, query, pattern="*", limit=40):
        if not isinstance(query, str) or not query or len(query) > 500:
            raise ValueError("Use a nonempty literal search query of at most 500 characters.")
        matches = []
        limit = max(1, min(int(limit), 100))
        for name in self.files(pattern, 500)["files"]:
            try:
                path = self.path(name)
                if path.stat().st_size > MAX_FILE:
                    continue
                raw = path.read_bytes()
                if b"\x00" in raw:
                    continue
                for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
                    if query.lower() in line.lower():
                        matches.append({"path": name, "line": number, "text": line[:300]})
                        if len(matches) >= limit:
                            return {"matches": matches, "truncated": True}
            except (OSError, ValueError, UnicodeError):
                continue
        return {"matches": matches, "truncated": False}

    def prepare_change(self, name, content=None, old_text=None, new_text=None):
        path = self.path(name)
        exists = path.exists()
        raw = path.read_bytes() if exists else b""
        if len(raw) > MAX_FILE or b"\x00" in raw:
            raise ValueError("This file is binary or larger than 1 MiB.")
        before = raw.decode("utf-8-sig")
        if exists and self.read_hashes.get(str(path)) != sha256(raw):
            raise ValueError("Read the current file with read_file before proposing a change; it may have changed.")
        if old_text is not None:
            if not isinstance(old_text, str) or not old_text or before.count(old_text) != 1:
                raise ValueError("old_text must occur exactly once. Read the file and include more context.")
            if not isinstance(new_text, str):
                raise ValueError("new_text must be text.")
            content = before.replace(old_text, new_text, 1)
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE:
            raise ValueError("The replacement must be UTF-8 text smaller than 1 MiB.")
        return {"path": path.relative_to(self.root).as_posix(), "before": before, "content": content,
                "before_sha256": sha256(raw) if exists else None, "existed": exists}

    def confirm_change(self, change):
        path = self.path(change["path"])
        if not path.exists() or path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n") != change["content"].replace("\r\n", "\n"):
            raise ValueError("The IDE did not apply the proposed file contents.")
        self.read_hashes[str(path)] = sha256(path.read_bytes())
        return {"applied": True, "path": change["path"]}


def tool(name, description, properties, required):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False}}


TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
READ_TOOLS = [
    tool("list_files", "List project files; skips ignored files, dependencies and credential files.",
         {"pattern": TEXT, "limit": NUMBER}, []),
    tool("read_file", "Read a UTF-8 project file with pagination. Read before editing existing files.",
         {"path": TEXT, "start_line": NUMBER, "line_count": NUMBER}, ["path"]),
    tool("search_files", "Search for literal text in project files.",
         {"query": TEXT, "pattern": TEXT, "limit": NUMBER}, ["query"]),
]
EDIT_TOOLS = [
    tool("replace_text", "Propose one exact replacement in a previously read file. The user reviews a diff.",
         {"path": TEXT, "old_text": TEXT, "new_text": TEXT}, ["path", "old_text", "new_text"]),
    tool("write_file", "Propose a new file or a full replacement. Read existing files first. Requires user review.",
         {"path": TEXT, "content": TEXT}, ["path", "content"]),
]
COMMAND_TOOL = tool("run_command", "Run a command in the project after explicit user approval; no shell syntax.",
                    {"argv": {"type": "array", "items": TEXT}, "timeout_seconds": NUMBER}, ["argv"])
