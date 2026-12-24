# Routine Engine — implementation worklist

## First standalone slice

- [x] Filesystem symbol adapters: #MCP:filesystem:FS → MCP/filesystem/FS.json, #TOOLS, #ROLES, #ROUTINES, #CHATTYPES.
- [x] Tool editor: description, implementation, argument schema and return definition. The argument schema is also the source of the model tool-calling schema.
- [x] Role editor, one routine master role and per-step roles.
- [x] Routine editor: ordered list and argument binding, with no command semantics in the runner.
- [x] Tool adapter checks the receiving contract and dispatches Q and configured HTTP MCP calls. No free shell.
- [x] Chat type editor: one routine linked to an output type. New chats freeze the routine and its referenced definitions.
- [x] Chat types for conversation, routine, tool and role drafts; operator opens generated drafts in the corresponding editor and saves explicitly.

## Next slices

- [ ] Live verification on homebrain, including WebEngine projector, actual Ollama and MCP endpoints.
- [ ] Bind project namespace and symbol #ARCHITECTURE to exact SymbolicMemory address; create/replace and readback verification owned by memory adapter.
- [ ] Migrate existing fixed Code-Runner coding workflow to routines; retain journal/recovery invariants and required output verification.
- [ ] Dynamic tool exposure for chat routines: provide only explicitly bound tool schemas, model tool-call result handling and controlled loop. The current chat turn executes a fixed list; no automatic tool-call execution.
- [ ] Safe Python/shell tool execution boundary and AC integration. Definitions may describe them now, but execution is disabled.
- [ ] Additional binding sources (previous outputs), nodes later; keep list-based MVP.
- [ ] Migrate legacy sessions/routine-design.json manually after reviewing the bindings; existing file remains untouched.
