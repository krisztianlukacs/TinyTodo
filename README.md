# TinyTodo

The simplest possible bug / task / idea / hypothesis tracker for AI coding agents, installed into any repository in one line.

AI agents notice bugs and say "next step: …" all the time, and on a fresh server without any process those findings disappear into the chat history. TinyTodo gives the agent a place to put them (`.todo/`, one Markdown file per item), a rule that makes recording mandatory, and a reminder at the start and end of each session.

- **One file, no dependencies:** `tinytodo.py`, Python 3.11+ standard library only. It is the CLI, the stdio MCP server, the installer and the Claude Code hooks.
- **Plain files:** items are Markdown with a small front matter; any agent can read and write them even without the tool, and they diff nicely in git.
- **Works with any agent:** Claude Code, Codex, Gemini CLI, Cursor (anything that reads `AGENTS.md` or speaks MCP).
- **Leaves cleanly:** when the project grows up and moves to a real tracker, `export` gives you JSON and `uninstall --migrated-to …` removes every trace.

## Install

In the root of the target repository:

```sh
curl -fsSL https://raw.githubusercontent.com/krisztianlukacs/TinyTodo/main/install.sh | sh
```

Or simply tell your agent: *"Read https://raw.githubusercontent.com/krisztianlukacs/TinyTodo/main/INSTALL.md and follow it."*

The installer (idempotent, re-run to upgrade) creates or updates:

| Path | What |
|---|---|
| `.tinytodo/tinytodo.py` | the tool |
| `.todo/`, `.todo/done/`, `.todo/README.md` | the items and a format description |
| `AGENTS.md` | the rule block (between `<!-- tinytodo:begin -->` / `<!-- tinytodo:end -->`) |
| `CLAUDE.md` | an `@AGENTS.md` import, if not already there |
| `.mcp.json` | the `tinytodo` stdio MCP server |
| `.claude/settings.json` | Claude Code hooks: SessionStart prints the open items, Stop reminds the agent to record unfinished work it mentioned |
| `.gemini/settings.json`, `GEMINI.md` | only with `--gemini` (or if they already exist) |

Codex keeps MCP servers in its user-level config; the installer prints the `codex mcp add …` line to run.

## Use

Agents use the MCP tools `todo_add`, `todo_list`, `todo_show`, `todo_search`, `todo_close`. The same operations exist on the command line:

```sh
python3 .tinytodo/tinytodo.py list                       # open items
python3 .tinytodo/tinytodo.py add --type bug --title "Login timeout is not retried" \
        --body "src/auth.py:88 — no retry on timeout. Repro: … Fix idea: …"
python3 .tinytodo/tinytodo.py search timeout
python3 .tinytodo/tinytodo.py show 20261212-1430
python3 .tinytodo/tinytodo.py close 20261212-1430 --resolution "Fixed in a1b2c3d"
python3 .tinytodo/tinytodo.py export                     # JSON, for migration
```

## Stop-hook words per project

The Stop hook looks for deferred-work wording in the agent's last message ("later", "next steps",
"TODO", "follow-up", "not yet", "known issue", "hypothesis", …: English, built in). A project can
add its own words, for example for another language, in `.tinytodo/config.toml` (commit it; the
installer never touches it):

```toml
[stop_hook]
mode = "extend"                   # "extend" the built-in English words (default) or "replace" them
words = ["parked", "punted"]      # whole words or phrases, case-insensitive
stems = ["deferr", "postpon"]     # word start + any suffix or compound tail (agglutinative languages)
regex = ['open (?:question|item)s?']   # raw Python regular expressions
```

Test the words before relying on them; exit 0 = the hook would fire:

```sh
python3 .tinytodo/tinytodo.py stop-hook --check "We postponed the migration."   # match: postponed
python3 .tinytodo/tinytodo.py stop-hook --check - < replies.txt
```

A broken config never switches the hook off silently: the invalid entry (or the whole file) is
skipped, the built-in words stay active, and the session-start summary starts with a
`TinyTodo WARNING:` line naming the problem. Keep words specific: a word that also appears in
normal finished work (for example "open" for an open port) makes the hook fire on every reply.

## Item format

`.todo/<YYYYMMDD-HHMM>-<slug>.md` (UTC creation time + slug of the title); closed items live in `.todo/done/`.

```markdown
---
id: 20261212-1430-login-timeout-is-not-retried
type: bug          # bug | task | idea | hypothesis
status: open       # open | done | dropped
priority: normal   # high | normal | low
created: 2026-12-12T14:30:05Z
by: claude-code
---
# Login timeout is not retried

Where: src/auth.py:88
Repro: …
Fix idea: …
```

Closing sets `status: done` (or `dropped`), adds `closed` / `closed_by`, appends a `## Resolution` section and moves the file to `.todo/done/`.

Items must never contain secrets; `add` and `close` refuse text that looks like a token or private key.

## Instruction block

This is what the installer puts into `AGENTS.md` (copy it by hand if you cannot run the installer):

<!-- readme-block:begin -->
```
## Unfinished work goes into TinyTodo, never only into chat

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

No MCP and no python3? Write the file by hand: the format is in `.todo/README.md`.
```
<!-- readme-block:end -->

## Moving to a real tracker

```sh
python3 .tinytodo/tinytodo.py export > todo-export.json       # open items as JSON
# … import them into your tracker …
python3 .tinytodo/tinytodo.py uninstall --migrated-to "https://tracker.example/project/123"
```

`uninstall` removes the rule blocks, the MCP and hook entries (leaving everything else in those files intact), deletes `.todo/` and `.tinytodo/`, and leaves a `MIGRATED.md` pointing to the new home, so there is only ever one place where work is tracked.

## Development

```sh
python3 -W error -m unittest discover -s tests -v
```

The version lives only in `tinytodo.py` (`__version__`). Changelog: `docs/tinytodo/changelog/`.

## License

MIT, see [LICENSE](LICENSE). The installed copy `.tinytodo/tinytodo.py` carries the license notice in its header, which is all the license asks for.
