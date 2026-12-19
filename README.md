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
