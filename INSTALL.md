# Installing TinyTodo — instructions for the AI agent

You were asked to install TinyTodo into the repository you are working in. TinyTodo keeps unfinished bugs, tasks, ideas and hypotheses in `.todo/` (one Markdown file per item) so they are not lost in chat history. Do the steps below in the **root of the repository**.

## 1. Run the installer (preferred)

```sh
curl -fsSL https://raw.githubusercontent.com/krisztianlukacs/TinyTodo/main/install.sh | sh
```

Add `-s -- --gemini` after `sh` if this repository is used with Gemini CLI (`... | sh -s -- --gemini`). The installer is idempotent: running it again upgrades TinyTodo and changes nothing else.

It needs `python3` (3.11 or newer) and `curl` or `wget`. If it succeeds, go to step 3.

## 2. Manual fallback (only if step 1 is impossible)

- **python3 exists, but no download tool or no network:** obtain `tinytodo.py` some other way (copy it from another machine), put it in `.tinytodo/tinytodo.py`, then run `python3 .tinytodo/tinytodo.py install`.
- **No python3 at all:** TinyTodo still works without its tool, because the format is plain files:
  1. Create `.todo/` and `.todo/done/`.
  2. Append the rule block from the "Instruction block" section of the TinyTodo README to `AGENTS.md` (create it if missing), between the lines `<!-- tinytodo:begin -->` and `<!-- tinytodo:end -->`. If `CLAUDE.md` exists and does not contain a line `@AGENTS.md`, add that line.
  3. Write items by hand in the format described in the README ("Item format"). There is no MCP server in this mode.

## 3. Verify and report

1. `python3 .tinytodo/tinytodo.py summary` prints the open-item summary (on a new install: "no open items").
2. Record a test item and close it, to prove the round trip:
   `python3 .tinytodo/tinytodo.py add --type task --title "TinyTodo install check" --body "Installed TinyTodo."`
   then `python3 .tinytodo/tinytodo.py close <id> --resolution "Install verified."`
3. Tell the user:
   - which files were created or changed (the installer prints them);
   - that the **MCP server becomes available after the agent session is restarted** (Claude Code: restart, then approve the `tinytodo` server if asked);
   - for **Codex**, the one-line `codex mcp add ...` command the installer printed (Codex keeps MCP servers in the user-level config, so it cannot be set per repository);
   - that `.todo/`, `.tinytodo/`, `AGENTS.md`, `CLAUDE.md` and `.claude/settings.json` should be committed if this is a git repository, and `.mcp.json` too unless it holds secrets (tokens of other servers).

From now on, follow the rule block in `AGENTS.md`.
