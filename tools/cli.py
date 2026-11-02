#!/usr/bin/env python3
"""Terminal client for Kaal Assist, usable from any IDE's integrated terminal."""
import argparse
import difflib
import getpass
import json
import os
from pathlib import Path
import signal
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from bridge import run, stop_process
from providers import discover_models, get_key
from workspace import Workspace, sha256


class Terminal:
    def __init__(self, root):
        self.workspace = Workspace(root)
        self.final = ""

    def emit(self, event, **fields):
        if event == "assistant":
            print("\n" + fields["text"])
        elif event == "tool":
            print("[" + fields["name"] + "] " + json.dumps(fields.get("arguments", {})))
        elif event in ("notice", "error"):
            print("[" + event + "] " + fields["text"])
        elif event == "done":
            self.final = fields["text"]
            print("\n" + str(fields["requests"]) + " request(s), " + str(fields["input_tokens"]) +
                  " input + " + str(fields["output_tokens"]) + " output tokens")

    def permission(self, call, action, **fields):
        if action == "command":
            print("\nCommand in " + str(self.workspace.root) + ": " + json.dumps(fields["argv"]))
            return input("Run this command? [y/N] ").strip().lower() == "y"
        change = fields["change"]
        print("\n" + "".join(difflib.unified_diff(change["before"].splitlines(True), change["content"].splitlines(True),
                                                 fromfile=change["path"], tofile=change["path"] + " (proposed)")))
        if input("Apply this change? [y/N] ").strip().lower() != "y":
            return False
        path = self.workspace.path(change["path"])
        old = path.read_bytes() if path.exists() else None
        if (old is not None) != change["existed"] or (old is not None and sha256(old) != change["before_sha256"]):
            raise ValueError("The file changed during review; no changes applied.")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".kaal-assist-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(change["content"].encode("utf-8"))
            if path.exists():
                os.chmod(temporary, path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="*", help="optional single coding task; omit for a chat session")
    parser.add_argument("--provider", choices=("gemini", "anthropic", "openai", "ollama"), default="gemini")
    parser.add_argument("--model", help="provider model ID; omit to select from the account's model list")
    parser.add_argument("--workspace", default=os.getcwd(), help="project directory (default: current directory)")
    parser.add_argument("--ollama-url", help="optional loopback Ollama endpoint")
    parser.add_argument("--agent", action="store_true", help="enable file edits, each reviewed before applying")
    parser.add_argument("--allow-commands", action="store_true", help="expose commands, each requiring approval")
    parser.add_argument("--no-tools", action="store_true", help="plain chat for models without tool calling")
    parser.add_argument("--list-models", action="store_true", help="list models and exit")
    parser.add_argument("--max-steps", type=int, default=8)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, stop_process)
    signal.signal(signal.SIGINT, stop_process)
    key = ""
    try:
        try:
            key = get_key(args.provider)
        except ValueError:
            key = getpass.getpass("Provider API key (hidden; not saved): ").strip()
        model = args.model
        base = args.ollama_url
        if not model or args.list_models:
            result = discover_models(args.provider, key, base)
            base = result.get("base_url", base)
            for number, item in enumerate(result["models"], 1):
                print(str(number) + ". " + item["id"])
            if args.list_models:
                return 0
            if not result["models"]:
                raise ValueError("No suitable text models were returned by this account.")
            choice = input("Model number or model ID: ").strip()
            model = result["models"][int(choice) - 1]["id"] if choice.isdigit() else choice
        history = []
        terminal = Terminal(args.workspace)
        single = " ".join(args.prompt).strip()
        while True:
            prompt = single or input("\nYou (/quit to exit): ").strip()
            if prompt in ("/quit", "/exit"):
                return 0
            if not prompt:
                continue
            terminal.final = ""
            run({"op": "chat", "provider": args.provider, "model": model, "api_key": key,
                 "workspace": str(terminal.workspace.root), "prompt": prompt, "history": history[-16:],
                 "mode": "agent" if args.agent else "ask", "allow_commands": args.allow_commands,
                 "use_tools": not args.no_tools, "base_url": base, "max_steps": args.max_steps}, terminal)
            history += [{"role": "user", "content": prompt}, {"role": "assistant", "content": terminal.final}]
            if single:
                return 0
    except (EOFError, KeyboardInterrupt):
        return 0
    except (OSError, ValueError, IndexError) as exc:
        print("Error:", str(exc).replace(key, "[redacted]") if key else str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
