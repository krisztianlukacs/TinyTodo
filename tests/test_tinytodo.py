"""Offline contract tests. All tracker state lives in temporary directories."""
import ast
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import tinytodo as todo

SCRIPT = Path(todo.__file__).resolve()


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def cli(self, *args, input="", root=True):
        command = [sys.executable, "-W", "error", str(SCRIPT)]
        if root:
            command.extend(["--root", str(self.root)])
        return subprocess.run(command + list(args), input=input, text=True,
                              encoding="utf-8", capture_output=True, cwd=str(self.root))

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def install(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            todo.install(self.root, **kwargs)
        return output.getvalue()

    def uninstall(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            todo.uninstall(self.root, **kwargs)
        return output.getvalue()

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def test_slug_id_collision(self):
        self.assertEqual(todo.slug("árvíztűrő tükörfúrógép"), "arvizturo-tukorfurogep")
        self.assertEqual(todo.slug(""), "item")
        self.assertEqual(todo.slug("!?"), "item")
        self.assertEqual(todo.slug("A" * 80), "a" * 50)
        self.assertEqual(todo.slug("a" * 49 + " ! z"), "a" * 49)
        frozen = dt.datetime(2026, 12, 12, 14, 30, 5, tzinfo=dt.timezone.utc)
        with mock.patch.object(todo, "utcnow", return_value=frozen):
            first = todo.add(self.root, "bug", "árvíztűrő")
            todo.close(self.root, first["id"], "Fixed")
            second = todo.add(self.root, "bug", "árvíztűrő")
            third = todo.add(self.root, "bug", "árvíztűrő")
            empty = todo.add(self.root, "task", "")
        self.assertEqual(first["id"], "20261212-1430-arvizturo")
        self.assertEqual(second["id"], first["id"] + "-2")
        self.assertEqual(third["id"], first["id"] + "-3")
        self.assertTrue(empty["id"].endswith("-item"))
        self.assertEqual(first["created"], "2026-12-12T14:30:05Z")

    def test_api_lifecycle_and_sort(self):
        first = todo.add(self.root, "bug", "Árvíztűrő login", "Where: app.py:12\nTimeout retry", by="agent")
        other = todo.add(self.root, "idea", "Login faster", priority="high")
        self.assertEqual(todo.list_items(self.root)[0]["id"], other["id"])
        self.assertEqual(todo.search(self.root, "ARVIZTURO retry"), [first])
        self.assertEqual(todo.search(self.root, "retry missing"), [])
        self.assertIn("# Árvíztűrő login", todo.show(self.root, first["id"][:-2]))
        self.assertIn("# Árvíztűrő login", todo.show(self.root, "arvizturo"))
        with self.assertRaisesRegex(todo.TodoError, "Ambiguous.*login"):
            todo.show(self.root, "login")
        with self.assertRaisesRegex(todo.TodoError, "not found"):
            todo.show(self.root, "absent")
        closed = todo.close(self.root, first["id"], "Fixed in app.py:12", by="closer")
        self.assertEqual(closed["status"], "done")
        self.assertFalse((self.root / first["path"]).exists())
        text = todo.show(self.root, first["id"])
        meta, _, _ = todo.parse(text)
        self.assertEqual(meta["closed_by"], "closer")
        self.assertRegex(meta["closed"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertIn("## Resolution\n\nFixed in app.py:12", text)
        self.assertEqual(todo.search(self.root, "arvizturo"), [])
        self.assertEqual(len(todo.search(self.root, "arvizturo", True)), 1)
        self.assertEqual(len(todo.list_items(self.root, "done")), 1)

    def test_cli_lifecycle_export(self):
        result = self.cli("add", "--type", "bug", "--title", "Árvíztűrő login", "--body-file", "-", input="Timeout retry")
        self.assertEqual(result.returncode, 0, result.stderr)
        identifier = result.stdout.split()[0]
        listing = self.cli("list", "--json")
        items = json.loads(listing.stdout)
        self.assertEqual(items[0]["id"], identifier)
        self.assertIn(identifier, self.cli("search", "ARVIZTURO retry").stdout)
        self.assertIn("Timeout retry", self.cli("show", "arvizturo").stdout)
        self.assertIn("Timeout retry", self.cli("show", identifier[:-2]).stdout)
        exported = json.loads(self.cli("export").stdout)
        self.assertEqual(set(exported), {"tinytodo_version", "root", "items"})
        self.assertEqual(exported["tinytodo_version"], todo.__version__)
        self.assertEqual(exported["root"], str(self.root))
        self.assertEqual(set(exported["items"][0]), {"id", "type", "status", "priority", "created", "by", "title", "body", "path"})
        self.assertEqual(exported["items"][0]["body"], "Timeout retry")
        self.assertEqual(self.cli("close", identifier, "--resolution", "app.py:12", "--status", "dropped").returncode, 0)
        self.assertEqual(json.loads(self.cli("list", "--json").stdout), [])
        self.assertEqual(json.loads(self.cli("list", "--status", "done", "--json").stdout)[0]["status"], "dropped")
        self.assertEqual(self.cli("show", "absent").returncode, 1)
        self.assertEqual(self.cli("add").returncode, 2)
        self.assertEqual(self.cli("--version").stdout.strip(), todo.__version__)

    def test_lenient_parsing_unknown_metadata(self):
        self.write(".todo/README.md", "# Not an item")
        self.write(".todo/20261212-1430-hand.md", "# Hand written\n\nBody")
        path = self.write(".todo/20261212-1431-missing.md", "---\ncustom: 'hello: world'\n---\n# Partial\n\nBody")
        self.write(".todo/done/20261212-1432-closed.md", "No heading")
        items = todo.list_items(self.root, "all")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["type"], "task")
        self.assertEqual(items[0]["priority"], "normal")
        self.assertEqual(items[-1]["status"], "done")
        todo.close(self.root, "missing", "Hand edited")
        self.assertFalse(path.exists())
        self.assertEqual(todo.parse(todo.show(self.root, "missing"))[0]["custom"], "hello: world")

    def test_single_line_values_and_length(self):
        item = todo.add(self.root, "task", " X\r\nY " + "a" * 210, by="a\nstatus: done")
        meta, title, _ = todo.parse(todo.show(self.root, item["id"]))
        self.assertEqual(len(title), 200)
        self.assertNotIn("\n", title)
        self.assertEqual(meta["by"], "a status: done")
        self.assertEqual(meta["status"], "open")

    def test_secret_patterns_add_and_close(self):
        patterns = ["btk_" + "a" * 16, "sk-" + "a" * 20,
                    *["gh" + c + "_" + "a" * 30 for c in "pousr"],
                    "github_pat_" + "a" * 30, "AKIA" + "A" * 16,
                    *["xox" + c + "-" + "a" * 10 for c in "abprs"],
                    "-----BEGIN RSA " + "PRIVATE KEY-----", "eyJ" + "a" * 10 + ".eyJ" + "b" * 10 + "."]
        for secret in patterns:
            for field in ("title", "body"):
                with self.subTest(pattern=patterns.index(secret), field=field):
                    args = dict(type="bug", title="safe", body="safe")
                    args[field] = secret
                    with self.assertRaises(todo.TodoError) as raised:
                        todo.add(self.root, **args)
                    self.assertNotIn(secret, str(raised.exception))
                    self.assertIn("Redact", str(raised.exception))
                    self.assertFalse((self.root / ".todo").exists())
        item = todo.add(self.root, "task", "safe")
        before = self.snapshot()
        for secret in patterns:
            with self.assertRaises(todo.TodoError):
                todo.close(self.root, item["id"], secret)
            self.assertEqual(before, self.snapshot())
        result = self.cli("add", "--type", "task", "--title", patterns[0])
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(patterns[0], result.stderr)

    def test_hypothesis_type_round_trip(self):
        item = todo.add(self.root, "hypothesis", "Cache is the cause", "Test: disable the cache and re-measure.")
        self.assertIn("hypothesis", todo.TYPES)
        listed = json.loads(self.cli("list", "--type", "hypothesis", "--json").stdout)
        self.assertEqual([x["id"] for x in listed], [item["id"]])
        self.assertEqual(json.loads(self.cli("list", "--type", "bug", "--json").stdout), [])
        self.assertIn("type: hypothesis", self.cli("show", item["id"]).stdout)
        self.assertIn("1 hypothesis", self.cli("summary").stdout)
        exported = json.loads(self.cli("export").stdout)
        self.assertEqual([x["type"] for x in exported["items"]], ["hypothesis"])
        todo.close(self.root, item["id"], "Rejected: cache disabled, latency unchanged.")
        done = json.loads(self.cli("export", "--status", "done").stdout)
        self.assertEqual([x["type"] for x in done["items"]], ["hypothesis"])
        self.assertEqual(self.cli("add", "--type", "nonsense", "--title", "x").returncode, 2)
        self.assertIn("hypothesis", todo.BLOCK)

    def test_summary_empty_and_truncation_and_silent_error(self):
        result = self.cli("summary")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "TinyTodo: no open items in .todo/. Record unfinished bugs/tasks/ideas/hypotheses with the todo_add MCP tool (or: python3 .tinytodo/tinytodo.py add ...).")
        for i in range(22):
            todo.add(self.root, "bug", "Issue {}".format(i))
        result = self.cli("summary")
        self.assertIn("22 open item(s) in .todo/ (22 bug, 0 task, 0 idea, 0 hypothesis)", result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 22)
        self.assertTrue(result.stdout.endswith("... and 2 more (todo_list)\n"))
        with mock.patch.object(todo, "summary", side_effect=OSError()), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(todo.main(["--root", str(self.root), "summary"]), 0)
            self.assertEqual(out.getvalue(), "")

    def hook(self, payload):
        return self.cli("stop-hook", input=json.dumps(payload))

    def test_stop_hook_phrases_and_recent_items(self):
        result = self.hook(dict(stop_hook_active=True, last_assistant_message="later"))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        for phrase in ("later", "TODO", "to-do", "next steps", "follow-up", "follow up", "not yet", "remaining", "left to do", "out of scope", "known issue", "separately", "hypothesis", "Hypotheses", "Hypothesis (not verified):"):
            result = self.hook(dict(last_assistant_message="Work " + phrase + "."))
            self.assertEqual(json.loads(result.stdout)["decision"], "block", phrase)
        self.assertEqual(self.hook(dict(last_assistant_message="Completed." )).stdout, "")
        self.assertEqual(self.hook(dict(last_assistant_message="collateral todolist" )).stdout, "")
        self.write(".todo/README.md", "Fresh but not an item")
        self.assertIn("block", self.hook(dict(last_assistant_message="later")).stdout)
        item = todo.add(self.root, "task", "Recorded")
        self.assertEqual(self.hook(dict(last_assistant_message="later")).stdout, "")
        path = self.root / item["path"]
        os.utime(path, (1, 1))
        self.assertIn("block", self.hook(dict(last_assistant_message="later")).stdout)
        todo.close(self.root, item["id"], "done")
        self.assertEqual(self.hook(dict(last_assistant_message="later")).stdout, "")
        result = self.cli("stop-hook", input="garbage")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_stop_hook_ignores_words_not_built_in(self):
        for phrase in ("parked", "postponed"):
            self.assertEqual(self.hook(dict(last_assistant_message="Work " + phrase + ".")).stdout, "", phrase)

    def test_config_extends_words_stems_and_regex(self):
        self.write(".tinytodo/config.toml", "[stop_hook]\nwords = [\"parked\"]\nstems = [\"postpon\", \"deferr\"]\nregex = ['open (?:question|item)s?']\n")
        for text in ("We parked it.", "Postponed to Monday.", "postponing", "deferred", "Deferrals", "Two open questions remain", "And later."):
            self.assertIn("block", self.hook(dict(last_assistant_message=text)).stdout, text)
        for text in ("unparked", "Port 443 is open.", "Completed."):
            self.assertEqual(self.hook(dict(last_assistant_message=text)).stdout, "", text)
        self.assertNotIn("WARNING", self.cli("summary").stdout)

    def test_config_replace_mode(self):
        self.write(".tinytodo/config.toml", '[stop_hook]\nmode = "replace"\nwords = ["parked"]\n')
        self.assertIn("block", self.hook(dict(last_assistant_message="parked")).stdout)
        self.assertEqual(self.hook(dict(last_assistant_message="later")).stdout, "")

    def test_broken_config_is_reported_and_built_ins_stay(self):
        cases = {
            "[stop_hook\n": "using the built-in words only",
            "stop_hook = 3\n": "must be a table",
            '[stop_hook]\nmode = "both"\n': "mode must be extend or replace",
            '[stop_hook]\nregex = ["(unclosed"]\n': "does not compile",
            '[stop_hook]\nwords = "parked"\n': "must be a list",
            '[stop_hook]\nmode = "replace"\nregex = ["(bad"]\n': "no usable entry",
            '[stop_hook]\nstem = ["x"]\n': "unknown [stop_hook] key",
        }
        for text, warning in cases.items():
            self.write(".tinytodo/config.toml", text)
            self.assertIn("block", self.hook(dict(last_assistant_message="later")).stdout, text)
            summary = self.cli("summary")
            self.assertEqual(summary.returncode, 0)
            self.assertTrue(summary.stdout.startswith("TinyTodo WARNING: .tinytodo/config.toml"), text)
            self.assertIn(warning, summary.stdout, text)
        self.write(".tinytodo/config.toml", '[stop_hook]\nregex = ["(bad", "parked"]\n')
        self.assertIn("block", self.hook(dict(last_assistant_message="parked")).stdout)

    def test_stop_hook_check_command(self):
        self.write(".tinytodo/config.toml", '[stop_hook]\nstems = ["postpon"]\n')
        result = self.cli("stop-hook", "--check", "We postponed it.")
        self.assertEqual((result.returncode, result.stdout), (0, "match: postponed\n"))
        result = self.cli("stop-hook", "--check", "All done.")
        self.assertEqual((result.returncode, result.stdout), (1, "no match\n"))
        result = self.cli("stop-hook", "--check", "-", input="next steps: none")
        self.assertEqual((result.returncode, result.stdout), (0, "match: next steps\n"))
        self.write(".tinytodo/config.toml", "[stop_hook\n")
        result = self.cli("stop-hook", "--check", "later")
        self.assertEqual(result.returncode, 0)
        self.assertIn("warning: .tinytodo/config.toml", result.stderr)

    def test_stop_hook_transcript_tail_last_assistant(self):
        path = self.root / "transcript.jsonl"
        entries = [dict(type="assistant", message=dict(content="later")),
                   dict(type="assistant", message=dict(content=[dict(type="text", text="Completed"), dict(type="tool_use", name="later")])),
                   dict(type="user", message=dict(content="later"))]
        path.write_text("x" * (2 * 1024 * 1024 + 30) + "\n" + "\n".join(json.dumps(x) for x in entries), encoding="utf-8")
        self.assertEqual(self.hook(dict(transcript_path=str(path))).stdout, "")
        entries.append(dict(type="assistant", message=dict(content=[dict(type="text", text="Next steps"), dict(type="text", text="test")])))
        path.write_text("\n".join(json.dumps(x) for x in entries), encoding="utf-8")
        self.assertIn("block", self.hook(dict(transcript_path=str(path))).stdout)
        path.write_text(json.dumps(dict(type="assistant", message=dict(content="later"))), encoding="utf-8")
        self.assertIn("block", self.hook(dict(transcript_path=str(path))).stdout)
        self.assertEqual(self.hook(dict(transcript_path=str(path), last_assistant_message="Done")).stdout, "")

    def test_root_resolution(self):
        nested = self.root / "a/b"
        nested.mkdir(parents=True)
        (self.root / ".todo").mkdir()
        with mock.patch.object(Path, "cwd", return_value=nested), mock.patch.object(todo, "__file__", str(self.root / "source.py")):
            self.assertEqual(todo.find_root(), self.root)
            self.assertEqual(todo.find_root(installation=True), nested)
            self.assertEqual(todo.find_root(str(nested)), nested)
        installed = self.root / "host/.tinytodo/tinytodo.py"
        with mock.patch.object(todo, "__file__", str(installed)):
            self.assertEqual(todo.find_root(), self.root / "host")
            with mock.patch.dict(os.environ, {"TINYTODO_ROOT": str(nested)}):
                self.assertEqual(todo.find_root(), nested)
                self.assertEqual(todo.find_root(str(self.root)), self.root)

    def test_install_idempotence_and_uninstall(self):
        output = self.install(gemini=True)
        expected = {".tinytodo/tinytodo.py", ".todo/README.md", ".todo/done/.gitkeep", "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".mcp.json", ".claude/settings.json", ".gemini/settings.json"}
        self.assertEqual(set(self.snapshot()), expected)
        self.assertIn(str(self.root / ".tinytodo/tinytodo.py"), output)
        self.assertEqual((self.root / ".tinytodo/tinytodo.py").stat().st_mode & 0o777, 0o755)
        self.assertIn(todo.BLOCK, (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        before = self.snapshot()
        self.install(gemini=True)
        self.assertEqual(before, self.snapshot())
        # Installed script can upgrade itself and resolves the host root from elsewhere.
        result = subprocess.run([sys.executable, str(self.root / ".tinytodo/tinytodo.py"), "--root", str(self.root), "install", "--gemini"], capture_output=True, encoding="utf-8", cwd=str(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, self.snapshot())
        todo.add(self.root, "task", "Open")
        before = self.snapshot()
        with self.assertRaisesRegex(todo.TodoError, "1 open items would be lost"):
            self.uninstall()
        self.assertEqual(before, self.snapshot())
        self.uninstall(migrated_to="Central tracker")
        self.assertEqual(set(self.snapshot()), {"MIGRATED.md"})
        self.assertIn("Central tracker", (self.root / "MIGRATED.md").read_text(encoding="utf-8"))

    def test_install_merge_preserves_foreign_content(self):
        foreign = dict(hooks=[dict(type="command", command="echo hello")], matcher="*")
        old = dict(hooks=[dict(type="command", command="python3 old/tinytodo.py summary")])
        self.write(".mcp.json", json.dumps({"other": 2, "mcpServers": {"foreign": {"command": "hello"}}}))
        self.write(".claude/settings.json", json.dumps({"permissions": {"allow": ["Read"]}, "hooks": {"SessionStart": [foreign, old, old], "Stop": [foreign]}, "enabledMcpjsonServers": ["foreign"]}))
        self.write("AGENTS.md", "# Existing instructions\nKeep this.\n")
        self.write("CLAUDE.md", "# Local\n@AGENTS.md\nKeep this.\n")
        self.write("GEMINI.md", "Gemini instructions\n")
        claude_before = (self.root / "CLAUDE.md").read_bytes()
        self.install()
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), claude_before)
        config = json.loads((self.root / ".mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(list(config), ["other", "mcpServers"])
        self.assertIn("foreign", config["mcpServers"])
        settings = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"]["SessionStart"][0], foreign)
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 2)
        self.assertEqual(settings["enabledMcpjsonServers"], ["foreign", "tinytodo"])
        before = self.snapshot()
        self.install()
        self.assertEqual(before, self.snapshot())
        self.uninstall(migrated_to="Central")
        settings = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"], {"SessionStart": [foreign], "Stop": [foreign]})
        self.assertEqual(settings["enabledMcpjsonServers"], ["foreign"])
        self.assertEqual(settings["permissions"], {"allow": ["Read"]})
        self.assertEqual(json.loads((self.root / ".mcp.json").read_text(encoding="utf-8")), {"other": 2, "mcpServers": {"foreign": {"command": "hello"}}})
        self.assertEqual("# Existing instructions\nKeep this.\n", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), claude_before)
        self.assertNotIn(todo.BEGIN, (self.root / "GEMINI.md").read_text(encoding="utf-8"))

    def test_invalid_json_and_hook_optout(self):
        self.write(".mcp.json", "{ invalid")
        self.write("CLAUDE.md", "Custom rules\n")
        (self.root / ".gemini").mkdir()
        output = self.install(no_claude_hooks=True)
        self.assertIn("skipped: .mcp.json is not valid JSON", output)
        self.assertIn("WARNING", output)
        self.assertEqual((self.root / ".mcp.json").read_text(encoding="utf-8"), "{ invalid")
        self.assertFalse((self.root / ".claude/settings.json").exists())
        self.assertTrue((self.root / ".gemini/settings.json").exists())
        self.assertIn(todo.BEGIN, (self.root / "CLAUDE.md").read_text(encoding="utf-8"))
        before = self.snapshot()
        self.install(no_claude_hooks=True)
        self.assertEqual(before, self.snapshot())
        self.uninstall(force=True)
        self.assertEqual((self.root / ".mcp.json").read_text(encoding="utf-8"), "{ invalid")
        self.assertEqual((self.root / "CLAUDE.md").read_text(encoding="utf-8"), "Custom rules\n")

    def test_cli_install_uninstall(self):
        self.assertEqual(self.cli("install", "--no-claude-hooks", root=False).returncode, 0)
        todo.add(self.root, "bug", "Open")
        self.assertEqual(self.cli("uninstall").returncode, 1)
        result = self.cli("uninstall", "--migrated-to", "Central")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(self.snapshot()), {"MIGRATED.md"})

    def test_atomic_failure_preserves_source(self):
        item = todo.add(self.root, "bug", "Safe")
        before = (self.root / item["path"]).read_bytes()
        with mock.patch.object(todo.os, "replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
                todo.close(self.root, item["id"], "fixed")
        self.assertEqual((self.root / item["path"]).read_bytes(), before)
        self.assertEqual(list((self.root / ".todo/done").iterdir()), [])

    def test_mcp_roundtrip(self):
        requests = [
            dict(id=1, method="initialize", params=dict(protocolVersion=todo.SUPPORTED[0], clientInfo=dict(name="test-client", version="2.1"))),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/list"),
            dict(id=3, method="tools/call", params=dict(name="todo_add", arguments=dict(type="bug", title="Árvíztűrő MCP", body="app.py:12 retry"))),
            dict(id=4, method="tools/call", params=dict(name="todo_list", arguments={})),
            dict(id=5, method="tools/call", params=dict(name="todo_search", arguments=dict(query="arvizturo retry"))),
            dict(id=6, method="tools/call", params=dict(name="todo_show", arguments=dict(id="arvizturo"))),
            dict(id=7, method="tools/call", params=dict(name="todo_close", arguments=dict(id="arvizturo", resolution="Fixed app.py:12"))),
            dict(id=8, method="tools/call", params=dict(name="todo_show", arguments=dict(id="absent"))),
            dict(id=9, method="ping"), dict(id=10, method="unknown"),
            dict(id=11, method="initialize", params=dict(protocolVersion="unsupported")),
            dict(id=12, method="tools/call", params=dict(name="unknown")),
            dict(id=13, method="tools/call", params=dict(name="todo_add", arguments=dict(type="bad", title="x", body="y"))),
            dict(id=14, method="tools/call", params=dict(name="todo_add", arguments=dict(type="task", title="x"))),
            dict(id=15, method="tools/call", params=dict(name="todo_list", arguments=dict(extra=True))),
            dict(method="unknown-notification"),
        ]
        payload = "\n".join(json.dumps(dict(jsonrpc="2.0", **request)) for request in requests) + "\nmalformed\n"
        result = self.cli("mcp", input=payload)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(responses), 16)
        by_id = {response["id"]: response for response in responses}
        self.assertEqual(by_id[1]["result"]["protocolVersion"], todo.SUPPORTED[0])
        self.assertEqual(by_id[11]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(by_id[2]["result"]["tools"]), 5)
        for tool in by_id[2]["result"]["tools"]:
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        for identifier in range(3, 8):
            self.assertFalse(by_id[identifier]["result"]["isError"])
        self.assertIn("by: test-client 2.1", by_id[6]["result"]["content"][0]["text"])
        self.assertTrue(by_id[8]["result"]["isError"])
        self.assertEqual(by_id[9]["result"], {})
        self.assertEqual(by_id[10]["error"]["code"], -32601)
        self.assertEqual(by_id[12]["error"]["code"], -32602)
        self.assertEqual(by_id[None]["error"]["code"], -32700)
        for identifier in (13, 14, 15):
            self.assertTrue(by_id[identifier]["result"]["isError"])
        self.assertEqual(todo.list_items(self.root, "done")[0]["by"], "test-client 2.1")

    def test_python38_syntax_and_cli_ambiguity_body_file(self):
        ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 8))
        body = self.write("body.md", "Body from UTF-8 file: árvíz")
        result = self.cli("add", "--type", "task", "--title", "Repeated one", "--body-file", str(body))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("árvíz", todo.list_items(self.root)[0]["body"])
        self.cli("add", "--type", "task", "--title", "Repeated two")
        result = self.cli("show", "repeated")
        self.assertEqual(result.returncode, 1)
        self.assertIn("repeated-one", result.stderr)
        self.assertIn("repeated-two", result.stderr)

    def test_mcp_recovers_from_invalid_requests_and_secret(self):
        requests = [[], dict(id=1, method="tools/list", params=[]),
                    dict(id=2, method="tools/call", params=dict(name="todo_add", arguments=dict(type="bug", title="safe", body="sk-" + "x" * 20))),
                    dict(id=3, method="ping")]
        result = self.cli("mcp", input="\n".join(json.dumps(r) for r in requests) + "\n")
        self.assertEqual(result.returncode, 0)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32600)
        self.assertEqual(replies[1]["error"]["code"], -32602)
        self.assertTrue(replies[2]["result"]["isError"])
        self.assertIn("Redact", replies[2]["result"]["content"][0]["text"])
        self.assertNotIn("sk-" + "x" * 20, result.stdout)
        self.assertEqual(replies[3]["result"], {})
        self.assertFalse((self.root / ".todo").exists())

    def test_mcp_by_precedence_and_validation(self):
        with mock.patch.dict(os.environ, {"TINYTODO_BY": "environment"}):
            todo.call_tool(self.root, "todo_add", dict(type="task", title="one", body=""), "client")
            todo.call_tool(self.root, "todo_add", dict(type="task", title="two", body="", by="explicit"), "client")
        self.assertEqual({x["by"] for x in todo.list_items(self.root)}, {"environment", "explicit"})
        with self.assertRaises(todo.TodoError):
            todo.call_tool(self.root, "todo_search", {"query": "a", "include_closed": "false"}, "client")


if __name__ == "__main__":
    unittest.main()
