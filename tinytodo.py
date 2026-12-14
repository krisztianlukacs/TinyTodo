#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Webb & Flow Ltd. Full text: https://github.com/krisztianlukacs/TinyTodo/blob/main/LICENSE
"""TinyTodo: a repository-local Markdown tracker, CLI and stdio MCP server."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import tomllib
import time
import unicodedata

__version__ = "0.3.0"

ITEM = re.compile(r"^\d{8}-\d{4}-[a-z0-9-]+\.md$")
TYPES = ("bug", "task", "idea", "hypothesis")
PRIORITIES = ("high", "normal", "low")
SUPPORTED = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]
BEGIN, END = "<!-- tinytodo:begin -->", "<!-- tinytodo:end -->"
BLOCK = '''## Unfinished work goes into TinyTodo, never only into chat

This repository tracks bugs, tasks, ideas and hypotheses in `.todo/`, one Markdown file per item (closed ones in `.todo/done/`). Chat history gets lost; `.todo/` does not.

**At the start of every session** look at the open items: MCP tool `todo_list`, or `python3 .tinytodo/tinytodo.py list`.

**You MUST record an item, before you end your turn, when:**
1. you notice a bug that you do not fix right now (`bug`);
2. you are about to write "later", "next step", "TODO", "follow-up" or "not done yet": your final summary may not mention unfinished work that has no `.todo/` item;
3. the user asked for something that you did not start (`task`);
4. you have an improvement idea worth keeping (`idea`);
5. you state a hypothesis (an unproven claim, "Hypothesis (not verified):"): record it as type `hypothesis` with how to test it, and close it with the result (confirmed / rejected + evidence).

**How:** MCP tool `todo_add`, or `python3 .tinytodo/tinytodo.py add --type bug --title "..." --body "..."`. Search first (`todo_search`) and extend an existing item instead of creating a duplicate. Write items in English; include where (file:line), how to reproduce, and a fix idea. Never put secrets (tokens, passwords, keys) into an item.

**When you finish an item:** `todo_close` with what fixed it (commit or file:line); the file moves to `.todo/done/`.

No MCP and no python3? Write the file by hand: the format is in `.todo/README.md`.'''
README = '''# TinyTodo items

Never put secrets in items (tokens, passwords or private keys).
Open items live here; closed items live in done/. Only filenames matching
YYYYMMDD-HHMM-<slug>.md are items: eight date digits, four time digits,
then a lowercase ASCII slug containing letters, digits and hyphens.
The timestamp is UTC. Add -2, -3, etc. on collisions.

Example:

```markdown
---
id: 20261212-1430-login-timeout-is-not-retried
type: bug
status: open
priority: normal
created: 2026-12-12T14:30:05Z
by: claude-code
---
# Login timeout is not retried

Where: src/login.py:42
Reproduce: interrupt the login request.
Fix idea: retry transient timeouts.
```

Types: bug, task, idea, hypothesis. Status: open, done, dropped. Priority: high, normal,
low (default normal). Values are single lines; by is free text. The first
# heading after frontmatter is the title; the rest is free Markdown.
Unknown frontmatter keys are preserved. Missing keys are allowed.

To close by hand: edit status to done (or dropped), add closed (UTC ISO
with Z, seconds precision) and closed_by to frontmatter, append a
## Resolution section describing what fixed it or why it was dropped,
and move the file into done/.
'''
SECRETS = re.compile(
    r"btk_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\."
)
DEFERRED_DEFAULT = (
    r"(?<!\w)(?:later|to-?do|next steps?|follow[- ]up|not yet|remaining|left to do|"
    r"out of scope|known issue|separately|hypothes[ie]s)(?!\w)"
)
DEFERRED = re.compile(DEFERRED_DEFAULT, re.I)
CONFIG = ".tinytodo/config.toml"
CONFIG_MODES = ("extend", "replace")


class TodoError(Exception):
    """An actionable user error (never includes credential matches)."""


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def timestamp():
    return utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def single(value):
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value)
                   if not unicodedata.combining(c)).lower()


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", fold(title)).strip("-")[:50].rstrip("-") or "item"


def guard(*texts):
    if any(SECRETS.search(text) for text in texts):
        raise TodoError("Possible secret detected. Redact credentials and retry.")


def find_root(cli_root=None, installation=False):
    explicit = cli_root or os.environ.get("TINYTODO_ROOT")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if not installation:
        script = Path(__file__).resolve()
        if script.parent.name == ".tinytodo":
            return script.parent.parent
        cwd = Path.cwd()
        for candidate in (cwd,) + tuple(cwd.parents):
            if (candidate / ".todo").is_dir():
                return candidate
    return Path.cwd().resolve()


def file_mode(path):
    """Keep an existing file's permissions; new files get 0o666 minus the umask.

    NamedTemporaryFile creates 0o600 files, which would silently narrow a
    host repo's AGENTS.md or .mcp.json on every install."""
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        umask = os.umask(0)
        os.umask(umask)
        return 0o666 & ~umask


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = file_mode(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=str(path.parent), delete=False) as handle:
            temp = handle.name
            handle.write(text.replace("\r\n", "\n").replace("\r", "\n"))
        os.chmod(temp, mode)
        os.replace(temp, str(path))
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def parse(text):
    lines = text.splitlines()
    meta = {}
    start = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is not None:
            for line in lines[1:end]:
                if ":" in line:
                    key, value = (part.strip() for part in line.split(":", 1))
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    meta[key] = value
            start = end + 1
    content = lines[start:]
    heading = next((i for i, line in enumerate(content) if line.startswith("# ")), None)
    title = content[heading][2:].strip() if heading is not None else None
    if heading is not None:
        del content[heading]
    return meta, title, "\n".join(content).strip()


def render(meta, title, body):
    return "---\n" + "".join("{}: {}\n".format(single(k), single(v)) for k, v in meta.items()) + \
        "---\n# " + single(title)[:200] + "\n\n" + body.strip() + "\n"


def deferred_pattern(root):
    """The stop hook's pattern: the built-in English words, extended or replaced by the project's
    own [stop_hook] table in .tinytodo/config.toml. Returns (pattern, warnings); a broken config
    or entry never disables the hook silently: it is skipped and reported."""
    path = Path(root) / CONFIG
    if not path.exists():
        return DEFERRED, []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        return DEFERRED, ["{}: {} (using the built-in words only)".format(CONFIG, exc)]
    table = data.get("stop_hook", {})
    if not isinstance(table, dict):
        return DEFERRED, ["{}: [stop_hook] must be a table (using the built-in words only)".format(CONFIG)]
    warnings, parts = [], []
    unknown = sorted(set(table) - {"mode", "words", "stems", "regex"})
    if unknown:
        warnings.append("{}: unknown [stop_hook] key(s) ignored: {}".format(CONFIG, ", ".join(unknown)))
    mode = table.get("mode", "extend")
    if mode not in CONFIG_MODES:
        warnings.append("{}: mode must be extend or replace, not {!r} (using extend)".format(CONFIG, mode))
        mode = "extend"
    for key in ("words", "stems", "regex"):
        values = table.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            warnings.append("{}: {} must be a list of non-empty strings (ignored)".format(CONFIG, key))
            continue
        for value in values:
            if key == "words":       # whole word or phrase
                part = r"(?<!\w)" + re.escape(value.strip()) + r"(?!\w)"
            elif key == "stems":     # word start, any suffix or compound tail
                part = r"(?<!\w)" + re.escape(value.strip()) + r"\w*"
            else:
                part = value
            try:
                re.compile(part, re.I)
            except re.error as exc:
                warnings.append("{}: regex {!r} does not compile: {} (ignored)".format(CONFIG, value, exc))
                continue
            parts.append("(?:" + part + ")")
    if mode == "replace" and not parts:
        warnings.append("{}: mode = replace with no usable entry (using the built-in words)".format(CONFIG))
        mode = "extend"
    base = [] if mode == "replace" else ["(?:" + DEFERRED_DEFAULT + ")"]
    return re.compile("|".join(base + parts), re.I), warnings


def item_paths(root, status="all"):
    folders = [root / ".todo"] if status == "open" else [root / ".todo/done"] if status == "done" else [root / ".todo", root / ".todo/done"]
    return [p for folder in folders if folder.is_dir() for p in folder.iterdir()
            if ITEM.fullmatch(p.name) and p.is_file()]


def read_item(root, path):
    meta, title, body = parse(path.read_text(encoding="utf-8"))
    return dict(id=path.stem, type=meta.get("type", "task"),
                status=meta.get("status", "done" if path.parent.name == "done" else "open"),
                priority=meta.get("priority", "normal"), created=meta.get("created", ""),
                by=meta.get("by", ""), title=title or path.stem, body=body,
                path=path.relative_to(root).as_posix())


def list_items(root, status="open", type=None):
    if status not in ("open", "done", "all") or (type is not None and type not in TYPES):
        raise TodoError("Invalid status or type.")
    items = [read_item(root, p) for p in item_paths(root, status)]
    items = [item for item in items if type is None or item["type"] == type]
    return sorted(items, key=lambda x: (PRIORITIES.index(x["priority"]) if x["priority"] in PRIORITIES else 1,
                                        x["created"], x["id"]))


def add(root, type, title, body="", priority="normal", by=None):
    if type not in TYPES or priority not in PRIORITIES:
        raise TodoError("Invalid type or priority.")
    guard(title, body, by or "")
    title = single(title)[:200]
    base = utcnow().strftime("%Y%m%d-%H%M-") + slug(title)
    identifier = base
    suffix = 2
    while any((folder / (identifier + ".md")).exists() for folder in (root / ".todo", root / ".todo/done")):
        identifier = base + "-" + str(suffix)
        suffix += 1
    meta = dict(id=identifier, type=type, status="open", priority=priority,
                created=timestamp(), by=by if by is not None else os.environ.get("TINYTODO_BY", "cli"))
    path = root / ".todo" / (identifier + ".md")
    atomic_write(path, render(meta, title, body))
    return read_item(root, path)


def lookup(root, identifier):
    if not identifier:
        raise TodoError("An item id is required.")
    paths = sorted(item_paths(root), key=lambda p: str(p))
    for match in (lambda p: p.stem == identifier, lambda p: p.stem.startswith(identifier), lambda p: identifier in p.stem):
        found = [p for p in paths if match(p)]
        if len(found) == 1:
            return found[0]
        if found:
            raise TodoError("Ambiguous item: " + ", ".join(p.stem for p in found))
    raise TodoError("Item not found.")


def show(root, identifier):
    return lookup(root, identifier).read_text(encoding="utf-8")


def close(root, identifier, resolution, status="done", by=None):
    if status not in ("done", "dropped"):
        raise TodoError("Invalid closing status.")
    guard(resolution, by or "")
    source = lookup(root, identifier)
    original = source.read_text(encoding="utf-8")
    meta, title, body = parse(original)
    meta.setdefault("id", source.stem)
    meta.setdefault("type", "task")
    meta.setdefault("priority", "normal")
    meta.update(status=status, closed=timestamp(), closed_by=by if by is not None else os.environ.get("TINYTODO_BY", "cli"))
    destination = root / ".todo/done" / source.name
    if destination != source and destination.exists():
        raise TodoError("Closed destination already exists; resolve the duplicate id first.")
    atomic_write(destination, render(meta, title or source.stem, body + "\n\n## Resolution\n\n" + resolution))
    if source != destination:
        source.unlink()
    return read_item(root, destination)


def search(root, query, include_closed=False):
    words = fold(query).split()
    return [item for item in list_items(root, "all" if include_closed else "open")
            if all(word in fold(item["title"] + "\n" + item["body"]) for word in words)]


def item_line(item):
    return "{id}  [{type}/{priority}]  {title}".format(**item)


def lines(items):
    return "\n".join(item_line(item) for item in items)


def summary(root):
    try:
        warnings = deferred_pattern(root)[1]
    except Exception as exc:  # the summary must never fail on the config
        warnings = ["{}: {}".format(CONFIG, exc)]
    notes = ["TinyTodo WARNING: " + w for w in warnings]
    text = _summary(root)
    return "\n".join(notes + [text]) if notes else text


def _summary(root):
    items = list_items(root)
    if not items:
        return "TinyTodo: no open items in .todo/. Record unfinished bugs/tasks/ideas/hypotheses with the todo_add MCP tool (or: python3 .tinytodo/tinytodo.py add ...)."
    counts = [sum(item["type"] == kind for item in items) for kind in TYPES]
    output = ["TinyTodo: {} open item(s) in .todo/ ({} bug, {} task, {} idea, {} hypothesis). Review them before starting; close what you finish with todo_close.".format(len(items), *counts)]
    output.extend("- {id} [{type}/{priority}] {title}".format(**item) for item in items[:20])
    if len(items) > 20:
        output.append("... and {} more (todo_list)".format(len(items) - 20))
    return "\n".join(output)


def assistant_text(payload):
    if isinstance(payload.get("last_assistant_message"), str):
        return payload["last_assistant_message"]
    with open(payload["transcript_path"], "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - 2 * 1024 * 1024))
        data = handle.read(2 * 1024 * 1024)
    for line in reversed(data.splitlines()):
        try:
            entry = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeError):
            continue
        if isinstance(entry, dict) and entry.get("type") == "assistant":
            content = entry.get("message", {}).get("content", "")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "\n".join(block["text"] for block in content if isinstance(block, dict)
                                 and block.get("type") == "text" and isinstance(block.get("text"), str))
            return ""
    return ""


def stop_hook(root, payload):
    if payload.get("stop_hook_active"):
        return None
    match = deferred_pattern(root)[0].search(assistant_text(payload))
    if match and not any(p.stat().st_mtime >= time.time() - 900 for p in item_paths(root)):
        return dict(decision="block", reason='TinyTodo: your last message mentions unfinished work (e.g. "{}"). Record each unfinished bug/task/idea/hypothesis with todo_add (search first with todo_search) before ending, or reply that everything mentioned is already recorded or done.'.format(match.group()))
    return None


def changed(root, path, text):
    exists = path.exists()
    if exists and path.read_text(encoding="utf-8") == text:
        action = "unchanged"
    else:
        atomic_write(path, text)
        action = "updated" if exists else "created"
    print("{}: {}".format(action, path.relative_to(root)))


def managed(text, content):
    block = BEGIN + "\n" + content + "\n" + END
    if BEGIN in text and END in text:
        return re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), lambda _: block, text, flags=re.S)
    return text.rstrip("\n") + ("\n\n" if text else "") + block + "\n"


def load_config(root, path):
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError):
        print("skipped: {} is not valid JSON".format(path.relative_to(root)))
        print("WARNING: configuration left untouched.")
        return None


def save_config(root, path, value, remove_empty=False):
    if remove_empty and (not value or value == {"mcpServers": {}}):
        if path.exists():
            path.unlink()
            print("removed: {}".format(path.relative_to(root)))
            # .claude/ or .gemini/ that only held our settings file goes too.
            if path.parent != root and not any(path.parent.iterdir()):
                path.parent.rmdir()
                print("removed: {}/".format(path.parent.relative_to(root)))
    else:
        changed(root, path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def ours(entry):
    return isinstance(entry, dict) and any(isinstance(hook, dict) and
        "tinytodo.py" in str(hook.get("command", "")) for hook in entry.get("hooks", []))


def merge_server(root, path, server):
    config = load_config(root, path)
    if config is None:
        return
    if not isinstance(config.get("mcpServers", {}), dict):
        print("skipped: {} has invalid mcpServers".format(path.relative_to(root)))
        return
    config.setdefault("mcpServers", {})["tinytodo"] = server
    save_config(root, path, config)


def install(root, gemini=False, no_claude_hooks=False):
    target = root / ".tinytodo/tinytodo.py"
    if Path(__file__).resolve() != target.resolve():
        changed(root, target, Path(__file__).read_text(encoding="utf-8"))
    else:
        print("unchanged: .tinytodo/tinytodo.py")
    target.chmod(0o755)
    changed(root, root / ".todo/done/.gitkeep", "")
    changed(root, root / ".todo/README.md", README)
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        path = root / name
        exists = path.exists()
        text = path.read_text(encoding="utf-8") if exists else ""
        if name == "GEMINI.md" and not (exists or gemini):
            continue
        if name == "CLAUDE.md":
            result = "@AGENTS.md\n" if not exists else text if "@AGENTS.md" in text.splitlines() else managed(text, "@AGENTS.md")
        else:
            result = managed(text or ("# Agent instructions\n" if name == "AGENTS.md" else ""), BLOCK)
        changed(root, path, result)
    server = dict(command="python3", args=[".tinytodo/tinytodo.py", "mcp"])
    merge_server(root, root / ".mcp.json", dict(type="stdio", **server))
    if not no_claude_hooks:
        path = root / ".claude/settings.json"
        config = load_config(root, path)
        if config is not None:
            hooks = config.setdefault("hooks", {})
            enabled = config.setdefault("enabledMcpjsonServers", [])
            if not isinstance(hooks, dict) or not isinstance(enabled, list) or any(not isinstance(hooks.get(event, []), list) for event in ("SessionStart", "Stop")):
                print("skipped: .claude/settings.json has invalid hook settings")
            else:
                for event, command in (("SessionStart", "summary"), ("Stop", "stop-hook")):
                    replacement = {"hooks": [{"type": "command", "command": 'python3 "$CLAUDE_PROJECT_DIR/.tinytodo/tinytodo.py" ' + command}]}
                    entries, inserted = [], False
                    for entry in hooks.get(event, []):
                        if ours(entry):
                            if not inserted:
                                entries.append(replacement)
                                inserted = True
                        else:
                            entries.append(entry)
                    if not inserted:
                        entries.append(replacement)
                    hooks[event] = entries
                if "tinytodo" not in enabled:
                    enabled.append("tinytodo")
                save_config(root, path, config)
    if gemini or (root / ".gemini").exists():
        merge_server(root, root / ".gemini/settings.json", server)
    print("Codex: codex mcp add tinytodo -- python3 {} mcp".format(target))
    print("Done. Commit .todo/, .tinytodo/, AGENTS.md, CLAUDE.md and .claude/settings.json; "
          "commit .mcp.json only if it holds no secrets (other servers' tokens).")


def uninstall(root, migrated_to=None, force=False):
    count = len(item_paths(root, "open"))
    if count and not (migrated_to or force):
        raise TodoError("{} open items would be lost; export them first or pass --migrated-to / --force".format(count))
    agents_deleted = False
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        path = root / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        result = re.sub(r"(?P<gap>\n\n)?" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?",
                        lambda match: "\n" if match.group("gap") else "", text, flags=re.S)
        if not result.strip() or (name == "AGENTS.md" and result.strip() == "# Agent instructions") or (name == "CLAUDE.md" and result.strip() == "@AGENTS.md" and agents_deleted):
            path.unlink()
            agents_deleted = agents_deleted or name == "AGENTS.md"
            print("removed: " + name)
        elif result != text:
            changed(root, path, result)
    for relative in (".mcp.json", ".gemini/settings.json", ".claude/settings.json"):
        path = root / relative
        if not path.exists():
            continue
        config = load_config(root, path)
        if config is None:
            continue
        if relative != ".claude/settings.json":
            servers = config.get("mcpServers")
            if isinstance(servers, dict):
                servers.pop("tinytodo", None)
        else:
            hooks = config.get("hooks")
            if isinstance(hooks, dict):
                for event in list(hooks):
                    if isinstance(hooks[event], list):
                        hooks[event] = [entry for entry in hooks[event] if not ours(entry)]
                        if not hooks[event]:
                            del hooks[event]
                if not hooks:
                    config.pop("hooks")
            enabled = config.get("enabledMcpjsonServers")
            if isinstance(enabled, list):
                config["enabledMcpjsonServers"] = [v for v in enabled if v != "tinytodo"]
                if not config["enabledMcpjsonServers"]:
                    config.pop("enabledMcpjsonServers")
        save_config(root, path, config, remove_empty=True)
    if migrated_to:
        changed(root, root / "MIGRATED.md", "# TinyTodo migrated\n\nThe open items of .todo/ were migrated to: {}\n\nMigrated at {}; TinyTodo {}. Do not recreate .todo/ — record new work there.\n".format(single(migrated_to), timestamp(), __version__))
    for name in (".todo", ".tinytodo"):
        path = root / name
        if path.exists():
            shutil.rmtree(str(path))
            print("removed: " + name + "/")


def schema(properties, required=()):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def string(enum=None, description=None):
    value = {"type": "string"}
    if enum:
        value["enum"] = list(enum)
    if description:
        value["description"] = description
    return value


TOOLS = [
    dict(name="todo_add", description="Record a bug, task, idea or hypothesis (an unproven claim, with how to test it) you are NOT finishing right now so it is not lost in chat history. Search first with todo_search to avoid duplicates. Never include secrets.", inputSchema=schema(dict(type=string(TYPES), title=string(), body=string(description="Markdown: where (file:line), how to reproduce, and a fix idea."), priority=string(PRIORITIES), by=string()), ("type", "title", "body"))),
    dict(name="todo_list", description="Review open work at the start of a session; optionally inspect closed items.", inputSchema=schema(dict(status=dict(string(("open", "done", "all")), default="open"), type=string(TYPES)))),
    dict(name="todo_show", description="Read an item before investigating or closing it. Accepts a unique id prefix or substring.", inputSchema=schema(dict(id=string()), ("id",))),
    dict(name="todo_close", description="Close finished work with evidence (commit or file:line), or explain why it was dropped. Never include secrets.", inputSchema=schema(dict(id=string(), resolution=string(description="What fixed it (commit or file:line), or why dropped."), status=dict(string(("done", "dropped")), default="done"), by=string()), ("id", "resolution"))),
    dict(name="todo_search", description="Search before recording work to avoid duplicates. Every word must match, ignoring accents and case.", inputSchema=schema(dict(query=string(), include_closed=dict(type="boolean", default=False)), ("query",))),
]


def call_tool(root, name, args, client):
    definition = next(tool for tool in TOOLS if tool["name"] == name)["inputSchema"]
    if not isinstance(args, dict):
        raise TodoError("Tool arguments must be an object.")
    unknown = sorted(set(args) - set(definition["properties"]))
    missing = [key for key in definition["required"] if key not in args]
    if unknown or missing:
        raise TodoError("Invalid arguments for {}: {}{}Allowed: {}.".format(
            name,
            "unknown " + ", ".join(unknown) + ". " if unknown else "",
            "missing " + ", ".join(missing) + ". " if missing else "",
            ", ".join(definition["properties"])))
    for key, value in args.items():
        spec = definition["properties"][key]
        if not isinstance(value, bool if spec["type"] == "boolean" else str) or ("enum" in spec and value not in spec["enum"]):
            raise TodoError("Invalid value for {}{}.".format(
                key, " (one of: " + ", ".join(spec["enum"]) + ")" if "enum" in spec else ""))
    args = dict(args)
    if name in ("todo_add", "todo_close"):
        args.setdefault("by", os.environ.get("TINYTODO_BY", client))
    if name == "todo_add":
        item = add(root, **args)
        return "Recorded {id} ({path})".format(**item)
    if name == "todo_close":
        args["identifier"] = args.pop("id")
        return "Closed {id} ({path})".format(**close(root, **args))
    if name == "todo_show":
        return show(root, args["id"])
    if name == "todo_list":
        return lines(list_items(root, **args))
    return lines(search(root, **args))


def mcp(root):
    client = "mcp"
    for raw in sys.stdin.buffer:
        identifier = None
        try:
            try:
                request = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeError):
                response = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
            else:
                if not isinstance(request, dict):
                    response = dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid request"))
                elif "id" not in request:
                    continue
                else:
                    identifier = request["id"]
                    method, params = request.get("method"), request.get("params", {})
                    response = dict(jsonrpc="2.0", id=identifier)
                    if not isinstance(params, dict):
                        response["error"] = dict(code=-32602, message="Invalid params")
                    elif method == "initialize":
                        info = params.get("clientInfo", {})
                        if isinstance(info, dict):
                            client = " ".join(str(info[key]) for key in ("name", "version") if info.get(key)) or "mcp"
                        version = params.get("protocolVersion")
                        response["result"] = dict(protocolVersion=version if version in SUPPORTED else "2025-06-18", capabilities={"tools": {}}, serverInfo=dict(name="tinytodo", version=__version__), instructions="TinyTodo tracks repository bugs, tasks, ideas and hypotheses in .todo/ Markdown files. Review open items at session start, search before recording duplicates, record unfinished work before ending, and close completed items with evidence. Never record secrets.")
                    elif method == "ping":
                        response["result"] = {}
                    elif method == "tools/list":
                        response["result"] = {"tools": TOOLS}
                    elif method == "tools/call":
                        name = params.get("name")
                        if name not in [tool["name"] for tool in TOOLS]:
                            response["error"] = dict(code=-32602, message="Unknown tool")
                        else:
                            try:
                                result = call_tool(root, name, params.get("arguments", {}), client)
                                error = False
                            except TodoError as exc:
                                result = str(exc)
                                error = True
                            except (OSError, ValueError, TypeError):
                                result = "Tool failed: check arguments, item id and filesystem access; redact any credentials and retry."
                                error = True
                            response["result"] = dict(content=[dict(type="text", text=result)], isError=error)
                    else:
                        response["error"] = dict(code=-32601, message="Method not found")
        except Exception:
            response = dict(jsonrpc="2.0", id=identifier, error=dict(code=-32603, message="Internal error"))
        sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--root")
    result.add_argument("--version", action="version", version=__version__)
    commands = result.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("add")
    cmd.add_argument("--type", choices=TYPES, required=True)
    cmd.add_argument("--title", required=True)
    group = cmd.add_mutually_exclusive_group()
    group.add_argument("--body", default="")
    group.add_argument("--body-file")
    cmd.add_argument("--priority", choices=PRIORITIES, default="normal")
    cmd.add_argument("--by")
    for name in ("list", "export"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--status", choices=("open", "done", "all"), default="open")
        if name == "list":
            cmd.add_argument("--type", choices=TYPES)
            cmd.add_argument("--json", action="store_true")
    commands.add_parser("show").add_argument("id")
    cmd = commands.add_parser("close")
    cmd.add_argument("id")
    cmd.add_argument("--resolution", required=True)
    cmd.add_argument("--status", choices=("done", "dropped"), default="done")
    cmd.add_argument("--by")
    cmd = commands.add_parser("search")
    cmd.add_argument("query")
    cmd.add_argument("--all", action="store_true")
    for name in ("summary", "mcp"):
        commands.add_parser(name)
    cmd = commands.add_parser("stop-hook")
    cmd.add_argument("--check", metavar="TEXT",
                     help="test the stop-hook words on TEXT ('-' = stdin): prints the match, exit 0; no match, exit 1")
    cmd = commands.add_parser("install")
    cmd.add_argument("--gemini", action="store_true")
    cmd.add_argument("--no-claude-hooks", action="store_true")
    cmd = commands.add_parser("uninstall")
    cmd.add_argument("--migrated-to")
    cmd.add_argument("--force", action="store_true")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        root = find_root(args.root, args.command in ("install", "uninstall"))
        if args.command == "summary":
            print(summary(root))
        elif args.command == "stop-hook" and args.check is not None:
            pattern, warnings = deferred_pattern(root)
            for warning in warnings:
                print("warning: " + warning, file=sys.stderr)
            text = sys.stdin.read() if args.check == "-" else args.check
            match = pattern.search(text)
            print("match: " + match.group() if match else "no match")
            return 0 if match else 1
        elif args.command == "stop-hook":
            response = stop_hook(root, json.load(sys.stdin))
            if response:
                print(json.dumps(response, ensure_ascii=False))
        elif args.command == "add":
            body = args.body
            if args.body_file:
                body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
            print("{id} ({path})".format(**add(root, args.type, args.title, body, args.priority, args.by)))
        elif args.command == "list":
            items = list_items(root, args.status, args.type)
            print(json.dumps(items, ensure_ascii=False) if args.json else lines(items))
        elif args.command == "export":
            print(json.dumps(dict(tinytodo_version=__version__, root=str(root), items=list_items(root, args.status)), ensure_ascii=False))
        elif args.command == "show":
            print(show(root, args.id), end="")
        elif args.command == "close":
            print("Closed {id} ({path})".format(**close(root, args.id, args.resolution, args.status, args.by)))
        elif args.command == "search":
            print(lines(search(root, args.query, args.all)))
        elif args.command == "mcp":
            mcp(root)
        elif args.command == "install":
            install(root, args.gemini, args.no_claude_hooks)
        elif args.command == "uninstall":
            uninstall(root, args.migrated_to, args.force)
        return 0
    except Exception as exc:
        if args.command == "summary" or (args.command == "stop-hook" and args.check is None):
            return 0
        print("tinytodo: " + (str(exc) if isinstance(exc, TodoError) else "{}: {}".format(type(exc).__name__, exc)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
