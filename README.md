# Code-Runner 1.1.0

Dependency-free local coding bot: Ollama native `/api/chat` + existing restricted Filesystem MCP.

## Run (from repository root)

Filesystem MCP is assumed to already be listening on `127.0.0.1:9999/mcp`.

```bash
python3 ollama_fs_runner.py --config config/runner.json
```

Edit `prompts/task.md` before running. Prompt files can be `.md` or `.json` (JSON syntax checked, raw original text sent to Ollama). To select a model profile:

```bash
python3 ollama_fs_runner.py --profile config/profiles/example.json
```

Run options have precedence: CLI `--context`/`--predict` > config `options` > profile `options` > Ollama's native defaults. The default config has **no sampling overrides**, so Ollama defaults are preserved. `think` is also omitted unless explicitly set in configuration, profile, or CLI. `--think` supports `true`, `false`, `low`, `medium`, `high` (model-dependent).

Fresh sessions use `sessions/runner_state.json`. Continue them with:

```bash
python3 ollama_fs_runner.py --resume
```

To start a new task, move/remove the old state and log files or supply a new `--state`/`--log`. Changing prompts, model, options or MCP address invalidates resume intentionally.

Set `progress_file` to a checkpoint maintained by the bot within the MCP workspace if you want `--resume --reset-context` or `auto_compact`. With no checkpoint path, context reset intentionally refuses to discard history. The context guard is active when `num_ctx` is explicitly configured. Token counts are Ollama-reported counts and **not** a measured cache hit rate.

All requests, responses and basic counters are persisted under `sessions/`. **Debug logs contain model messages and full file/tool contents**; do not publish them. User must run tests, review changes and perform Git operations. Bot can only call the six restricted filesystem tools; no shell, execution or Git is exposed through MCP. The filesystem daemon is a separate project: https://github.com/Th3Hypn0tist/FS-MCP. Code-Runner communicates with it exclusively through its existing HTTP MCP endpoint. Do not copy or vendor the FS-MCP server into this repository.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests use an in-memory mocked Ollama/MCP transport; production Ollama and FS-MCP are not contacted by the tests.

## 1.2.0 terminal panel

Run `python3 panel.py` from the repository. New tasks use numbered session directories, a minimum 24576-token configured context, and FS/SM endpoints from the optional MCP-ControlPanel registry. Start both servers first. The runner routes the five memory tools separately and restricts model memory calls to the session symbol subtree. Automatic compaction writes and reads back a model-generated checkpoint before replacing conversation context. Checkpoints may omit information; verify workspace changes. Existing 1.1.0 session hashes are not compatible. Direct CLI configuration supports `memory_mcp`, `memory_symbol`, and `auto_compact` in JSON. No third-party Python dependencies.


## 2.0.0 headless development preview

The 2.0 engine uses symbolic handover state instead of a persistent chat
history. It requires FS-MCP 1.5.0 (create_file, replace_file) and
SymbolicMemoryMCP 1.2.0 (memory_create_session, memory_replace).
Restart the corresponding MCP services after updating them.

Use a new, unique `memory_symbol` for a new task. Existing sessions are
never overwritten during initialization.

```bash
python3 runner.py --config config/runner.json
python3 runner.py --config config/runner.json --resume
```

SIGINT (Ctrl+C) and SIGTERM request cooperative pause. The runner finishes
the outstanding request, reconciles the cycle if necessary, and exits.
The next invocation with --resume reads the handover from symbolic memory.
A second signal also requests pause; it does not forcibly kill the request.

The 2.0 pending journal and local session lock reside in
`~/.local/state/code-runner/<session-key>/`. The key hashes the configured
memory endpoint and exact session symbol. Always use the same local account,
memory endpoint spelling and workspace for a session. The lock prevents
concurrent runners with the same key on this host, not across hosts or
different endpoint spellings. Do not edit session memory concurrently.
Old pending journals next to the configured legacy state file require
manual reconciliation; do not delete them without reviewing their contents.

Recovery compares the full original and proposed file contents and only
uses exact handover CAS. It never replays a saved mutation. Unexpected
file or handover contents stop execution and retain the journal for
operator review. Journals and logs contain full file contents.

### 2.0 terminal panel – first live test

From the repository root, after updating and starting both MCP services:

```bash
python3 tui.py
```

- F3 / 1: create a task, enter the title, edit the multiline task (Ctrl-G saves,
  Ctrl-X cancels), optionally configure related instruction symbols.
- F2 / 1: connect to symbolic memory; create or edit operator instructions
  using the scrollable editor. Session-owned task/handover symbols are not
  writable in the generic memory manager.
- F1 / 1: start a new task. F1 / 3 asks for a cooperative pause; F1 / 2 resumes.
- F4 shows inference metrics and streamed local-model thinking. F5 shows recent
  tool results; F6 lists verified changes; F7 hardware; F8 model/context/think
  settings; F9 runner output. The debug log is stored in each session folder.
- Q requests a pause if the subprocess is running. Wait for it to stop and
  press Q again to quit.

Each task gets a unique local configuration and symbolic memory session.
The TUI starts the runner as an operator-controlled subprocess, not a tool
available to the bot. Context budgeting uses a byte-based estimate rather
than an exact tokenizer. A blocked or complete handover will not resume
automatically; it requires operator review.

Tests:

```bash
python3 -m unittest discover -s tests -v
python3 tests/integration_smoke.py --fs /path/to/FS-MCP/fs_mcp.py --sm /path/to/SymbolicMemoryMCP/server.py
```

The HTTP smoke test creates disposable temporary directories, uses real FS
and SM HTTP services on temporary loopback ports and scripted Ollama NDJSON.
It exercises create-only, SIGTERM during a cycle, recovery, resume and CAS
edit. It does not evaluate a real model or exercise the interactive curses UI.


### Standalone WebEngine workspace (experimental)

Run from the Code-Runner root with the separate WebEngine browser-runtime
checkout next to it:

```bash
python3 web.py --webengine ../WebEngine --host 0.0.0.0 --port 8885
```

Open `http://<server-ip>:8885` using the server's numeric IPv4 address.
LAN binding shows a temporary operator login in Q-Cue (or prints it in headless mode).
The Q-Cue terminal panel monitors the same routine as the browser: R runs,
P pauses the routine, T pauses the coding task, Q requests a graceful exit.
Use `--headless` to run without the panel (also automatic without a TTY).
HTTP is not encrypted; use only on a trusted LAN. This is **not** AccessCore.
The default bind is loopback (`127.0.0.1`) and default port is 8885.
For loopback-only remote use, tunnel with `ssh -L 8885:127.0.0.1:8885 salanimi@homebrain`.

- `web.py` is the launcher; `core/webserver.py` owns HTTP, `core/expose.py`
  owns projections and actions, and `ui/qcue.py` is the terminal panel.
- `core/sessions.py` owns coding task sessions shared by both interfaces.
- WebEngine projects task/session state and exposes operator actions.
- See developer/WORKLIST.md for current status.
- File adapters resolve extensionless symbols into definitions under MCP, TOOLS, ROLES, ROUTINES and CHATTYPES. Tool arguments are JSON Schema contracts. Routine steps bind arguments and optionally a role, under a routine master role.
- RoutineRunner forwards ordered bound calls to qc. The tool adapter dispatches Q (Ollama) or a configured MCP instance. Local shell/Python execution is disabled until an execution boundary exists.
- Chat types lock a routine per chat. Text and generated routine/tool/role drafts are displayed; drafts are not executed or saved automatically.
- The old routine-design.json is not migrated automatically. Pause stops before the next command; it does not cancel an in-flight call.
- The existing Code-Runner coding workflow (start/pause/resume and FS/SM
  operations) still uses its existing verified state machine; it is not yet
  represented as the editable routine list. No node editor or training.
