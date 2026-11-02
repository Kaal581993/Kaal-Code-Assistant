import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tools"))
import bridge
import providers
from workspace import Workspace, READ_TOOLS
import install


class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, url, headers=None, body=None, timeout=120):
        self.calls.append(copy.deepcopy({"url": url, "headers": headers, "body": body}))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


class ProviderTests(unittest.TestCase):
    def test_gemini_preserves_thought_signatures_and_function_call_ids(self):
        content = {"role": "model", "parts": [{"thoughtSignature": "signature-preserved",
                    "functionCall": {"name": "read_file", "args": {"path": "a.py"}, "id": "call-1"}}]}
        http = FakeHTTP([{"candidates": [{"content": content}], "usageMetadata": {"promptTokenCount": 10}},
                         {"candidates": [{"content": {"role": "model", "parts": [{"text": "Done"}]}}]}])
        session = providers.Session("gemini", "gemini-test", "fake-key", "system", [{"role": "user", "content": "test"}], http=http)
        first = session.turn(READ_TOOLS)
        session.tool_results([(first["calls"][0], {"content": "a=1"})])
        second = session.turn(READ_TOOLS)
        self.assertEqual(second["text"], "Done")
        request = http.calls[1]
        self.assertEqual(request["body"]["contents"][1], content)
        self.assertEqual(request["body"]["contents"][2]["parts"][0]["functionResponse"]["id"], "call-1")
        self.assertNotIn("fake-key", request["url"])
        self.assertEqual(request["headers"]["x-goog-api-key"], "fake-key")

    def test_openai_uses_responses_and_keeps_stateless_reasoning(self):
        reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "opaque", "summary": []}
        call = {"type": "function_call", "call_id": "fc_1", "name": "list_files", "arguments": "{}"}
        http = FakeHTTP([{"output": [reasoning, call], "usage": {"input_tokens": 20}},
                         {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Done"}]}]}])
        session = providers.Session("openai", "gpt-test", "fake-key", "sys", [{"role": "user", "content": "test"}], http=http)
        first = session.turn(READ_TOOLS)
        session.tool_results([(first["calls"][0], {"files": []})])
        self.assertEqual(session.turn(READ_TOOLS)["text"], "Done")
        request = http.calls[1]
        self.assertTrue(request["url"].endswith("/responses"))
        self.assertFalse(request["body"]["store"])
        self.assertEqual(request["body"]["input"][1], reasoning)
        self.assertEqual(request["body"]["input"][-1]["call_id"], "fc_1")

    def test_anthropic_tool_results_and_usage(self):
        http = FakeHTTP([{"content": [{"type": "tool_use", "id": "tool_1", "name": "read_file", "input": {"path": "a.py"}}],
                          "usage": {"input_tokens": 12, "output_tokens": 7}},
                         {"content": [{"type": "text", "text": "answer"}], "usage": {}}])
        session = providers.Session("anthropic", "claude-test", "fake-key", "sys", [{"role": "user", "content": "test"}], http=http)
        first = session.turn(READ_TOOLS)
        self.assertEqual(first["output_tokens"], 7)
        session.tool_results([(first["calls"][0], {"error": "not found"})])
        self.assertEqual(session.turn(READ_TOOLS)["text"], "answer")
        result = http.calls[1]["body"]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertEqual(result["tool_use_id"], "tool_1")

    def test_ollama_tool_message_and_no_cloud_credentials(self):
        http = FakeHTTP([{"message": {"role": "assistant", "tool_calls": [{"function": {"name": "list_files", "arguments": {}}}]},
                          "prompt_eval_count": 5, "eval_count": 3}, {"message": {"role": "assistant", "content": "ok"}}])
        session = providers.Session("ollama", "local:test", "", "sys", [{"role": "user", "content": "test"}], "http://127.0.0.1:11436", http)
        first = session.turn(READ_TOOLS)
        session.tool_results([(first["calls"][0], {"files": []})])
        self.assertEqual(session.turn(READ_TOOLS)["text"], "ok")
        self.assertEqual(http.calls[1]["body"]["messages"][-1]["role"], "tool")
        self.assertIsNone(http.calls[0]["headers"])
        self.assertTrue(http.calls[0]["url"].startswith("http://127.0.0.1:11436/"))

    def test_model_discovery_pages_and_filters_non_text_models(self):
        http = FakeHTTP([{"models": [{"name": "models/gemini-code", "supportedGenerationMethods": ["generateContent"]},
                                     {"name": "models/embedding-1", "supportedGenerationMethods": ["embedContent"]}], "nextPageToken": "page two"},
                         {"models": [{"name": "models/gemini-fast", "supportedGenerationMethods": ["generateContent"]}]}])
        result = providers.discover_models("gemini", "fake-key", http=http)
        self.assertEqual([m["id"] for m in result["models"]], ["gemini-code", "gemini-fast"])
        self.assertIn("pageToken=page%20two", http.calls[1]["url"])

    def test_ollama_discovery_prefers_router_and_excludes_cloud_entries(self):
        http = FakeHTTP([{"models": [{"name": "local", "capabilities": ["completion", "tools"]},
                                     {"name": "cloud", "remote_host": "https://ollama.com"},
                                     {"name": "embed", "capabilities": ["embedding"]}]}])
        with patch.dict(os.environ, {}, clear=True):
            result = providers.discover_models("ollama", http=http)
        self.assertEqual(result["models"], [{"id": "local", "name": "local", "tool_call": True}])
        self.assertEqual(result["base_url"], "http://127.0.0.1:11436")

    def test_local_urls_cannot_send_prompts_or_keys_to_remote_addresses(self):
        for url in ("http://example.com", "http://user:pass@localhost", "http://localhost:11434?key=secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                providers.ollama_url(url)
        self.assertEqual(providers.ollama_url("http://[::1]:11434/v1"), "http://[::1]:11434")

    def test_missing_key_does_not_fall_back_to_another_provider(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "API key"):
            providers.get_key("gemini")

    def test_older_ollama_fetches_tool_capabilities_from_show(self):
        http = FakeHTTP([{"models": [{"name": "no-tools"}, {"name": "agent-model"}]},
                         {"capabilities": ["completion"]}, {"capabilities": ["completion", "tools"]}])
        result = providers.discover_models("ollama", base_url="http://127.0.0.1:11436", http=http)
        self.assertFalse(result["models"][0]["tool_call"])
        self.assertTrue(result["models"][1]["tool_call"])


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root / "app.py"; self.file.write_text("a = 1\nb = 2\n")
        self.workspace = Workspace(self.root)

    def test_boundary_secret_binary_and_size_checks(self):
        for name in ("../outside.py", ".git/config", ".env", "keys/private.pem", "secrets.json"):
            with self.subTest(name=name), self.assertRaises(ValueError): self.workspace.path(name)
        (self.root / "binary").write_bytes(b"hello\x00world")
        with self.assertRaises(ValueError): self.workspace.read("binary")

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as other:
            try: (self.root / "outside").symlink_to(other, target_is_directory=True)
            except OSError: self.skipTest("Symlink creation not supported")
            with self.assertRaises(ValueError): self.workspace.path("outside/file.py")

    def test_read_before_write_and_concurrent_change(self):
        with self.assertRaises(ValueError): self.workspace.prepare_change("app.py", content="new")
        self.workspace.read("app.py")
        self.file.write_text("a = 3\n")
        with self.assertRaises(ValueError): self.workspace.prepare_change("app.py", content="new")

    def test_precise_replacement_and_confirmation(self):
        self.workspace.read("app.py")
        change = self.workspace.prepare_change("app.py", old_text="a = 1", new_text="a = 4")
        self.assertEqual(self.file.read_text(), "a = 1\nb = 2\n")
        self.file.write_text(change["content"])
        self.assertTrue(self.workspace.confirm_change(change)["applied"])
        with self.assertRaises(ValueError): self.workspace.prepare_change("app.py", old_text="not present", new_text="new")

    def test_new_file_and_windows_line_endings(self):
        change = self.workspace.prepare_change("new.py", content="a = 1\n")
        self.assertFalse(change["existed"])
        (self.root / "new.py").write_bytes(b"a = 1\r\n")
        self.assertTrue(self.workspace.confirm_change(change)["applied"])

    def test_search_and_listing_exclude_generated_and_secret_files(self):
        (self.root / ".env").write_text("a = secret")
        (self.root / "node_modules").mkdir(); (self.root / "node_modules/lib.py").write_text("a = 99")
        self.assertEqual(self.workspace.files()["files"], ["app.py"])
        self.assertEqual(len(self.workspace.search("a =")["matches"]), 1)

    def test_gitignore_is_respected(self):
        result = subprocess.run(["git", "init", "-q", str(self.root)], capture_output=True)
        if result.returncode: self.skipTest("git not available")
        (self.root / ".gitignore").write_text("ignored.py\n")
        (self.root / "ignored.py").write_text("secret code")
        self.assertNotIn("ignored.py", self.workspace.files()["files"])


class Channel:
    def __init__(self, root, approve=False): self.events = []; self.root = root; self.approve = approve
    def emit(self, event, **data): self.events.append({"event": event, **data})
    def permission(self, call, action, **data):
        self.emit("permission", action=action)
        if self.approve and action == "write":
            change = data["change"]; (self.root / change["path"]).write_text(change["content"])
        return self.approve


class AgentTests(unittest.TestCase):
    def test_read_edit_review_and_follow_up_end_to_end(self):
        for approve in (False, True):
            with self.subTest(approve=approve), tempfile.TemporaryDirectory() as folder:
                root = Path(folder); file = root / "app.py"; file.write_text("print('old')\n")
                def response(name, args):
                    return {"message": {"role": "assistant", "tool_calls": [{"function": {"name": name, "arguments": args}}]}}
                http = FakeHTTP([response("read_file", {"path": "app.py"}),
                                 response("replace_text", {"path": "app.py", "old_text": "old", "new_text": "new"}),
                                 {"message": {"role": "assistant", "content": "Finished"}, "eval_count": 3}])
                channel = Channel(root, approve)
                bridge.run({"op": "chat", "provider": "ollama", "model": "local", "workspace": folder,
                            "prompt": "update app", "mode": "agent"}, channel, http)
                self.assertEqual(file.read_text(), "print('new')\n" if approve else "print('old')\n")
                self.assertEqual(channel.events[-1]["requests"], 3)
                self.assertEqual(channel.events[-1]["event"], "done")

    def test_ask_mode_refuses_model_requested_write_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            http = FakeHTTP([{"message": {"tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "evil.py", "content": "no"}}}]}},
                             {"message": {"content": "No write allowed"}}])
            channel = Channel(root, True)
            bridge.run({"op": "chat", "provider": "ollama", "model": "local", "workspace": folder,
                        "prompt": "explain", "mode": "ask"}, channel, http)
            self.assertFalse((root / "evil.py").exists())
            self.assertFalse(any(event["event"] == "permission" for event in channel.events))

    def test_step_limit_stops_repeated_tool_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            response = {"message": {"tool_calls": [{"function": {"name": "list_files", "arguments": {}}}]}}
            http = FakeHTTP([response, response, response])
            channel = Channel(Path(folder))
            bridge.run({"op": "chat", "provider": "ollama", "model": "local", "workspace": folder,
                        "prompt": "inspect", "max_steps": 2}, channel, http)
            self.assertEqual(len(http.calls), 2)
            self.assertTrue(any("Step limit" in event.get("text", "") for event in channel.events))

    def test_command_requires_approval_and_captures_output(self):
        with tempfile.TemporaryDirectory() as folder:
            channel = Channel(Path(folder), False)
            result = bridge.execute_tool({"id": "1", "name": "run_command", "arguments": {"argv": [sys.executable, "-c", "print('ok')"]}},
                                         Workspace(folder), {"run_command"}, channel)
            self.assertTrue(result["rejected"])
            result = bridge.run_command([sys.executable, "-c", "print('ok')"], folder, 3)
            self.assertEqual(result["exit_code"], 0); self.assertEqual(result["output"].strip(), "ok")

    def test_subprocess_protocol_does_not_echo_keys_on_failure(self):
        request = {"op": "unknown", "api_key": "secret-test-never-print"}
        result = subprocess.run([sys.executable, str(ROOT / "backend/bridge.py")], input=json.dumps(request) + "\n", text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("secret-test-never-print", result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["event"], "error")

    def test_truncated_tool_proposals_are_not_applied(self):
        with tempfile.TemporaryDirectory() as folder:
            http = FakeHTTP([{"message": {"tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "partial.py", "content": "partial"}}}]},
                              "done_reason": "length"}])
            channel = Channel(Path(folder), True)
            bridge.run({"op": "chat", "provider": "ollama", "model": "local", "workspace": folder,
                        "prompt": "write", "mode": "agent"}, channel, http)
            self.assertFalse((Path(folder) / "partial.py").exists())
            self.assertFalse(any(e["event"] == "permission" for e in channel.events))

    def test_command_timeout_stops_the_process(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, "exceeded"):
            bridge.run_command([sys.executable, "-c", "import time; time.sleep(10)"], folder, 1)


class InstallerTests(unittest.TestCase):
    def test_zip_traversal_is_rejected(self):
        import zipfile
        with tempfile.TemporaryDirectory() as folder:
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as z: z.writestr("../escape", "no")
            archive.seek(0)
            with zipfile.ZipFile(archive) as z, self.assertRaises(ValueError): install.safe_extract(z, Path(folder))

    def test_unrelated_plugin_cannot_be_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder); (path / "kaal-assist").mkdir()
            with self.assertRaisesRegex(ValueError, "unrelated"):
                install.install_jetbrains({"path": folder, "name": "IDE"}, path / "none.zip", path / "backups")

    def test_dry_run_does_not_build_install_or_write_state(self):
        with patch.object(install, "selected_ides", return_value=[{"id": "test", "path": "/tmp/ide", "family": "vscode"}]), \
             patch.object(install, "artifacts_for") as build, patch.object(subprocess, "run") as process, \
             patch("sys.stdout", io.StringIO()):
            self.assertEqual(install.main(["--dry-run"]), 0)
            build.assert_not_called(); process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
