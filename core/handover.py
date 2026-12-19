"""Versioned, bounded execution state."""
import json

SEMANTIC_TEXT = ("summary", "phase", "objective", "next_action")
SEMANTIC_LIST = ("constraints", "completed", "pending", "decisions", "findings", "blockers")
RUNNER_LIST = ("related_symbols", "modified_files", "verification", "errors", "last_results")

def initial(task):
    state = {"schema_version": "1.0.0", "task": task, "revision": 0, "status": "running"}
    state.update({key: "" for key in SEMANTIC_TEXT})
    state.update({key: [] for key in SEMANTIC_LIST + RUNNER_LIST})
    state["phase"] = "discovery"
    return state

def validate(state, task):
    if not isinstance(state, dict) or state.get("schema_version") != "1.0.0" or state.get("task") != task:
        raise ValueError("Invalid handover identity")
    if type(state.get("revision")) is not int or state["revision"] < 0:
        raise ValueError("Invalid revision")
    if state.get("status") not in ("running", "complete", "blocked"):
        raise ValueError("Invalid status")
    # Upgrade legacy checkpoints without discarding existing fields.
    for key, value in initial(task).items():
        state.setdefault(key, value)
    for key in SEMANTIC_TEXT:
        if not isinstance(state[key], str):
            raise ValueError(key)
    for key in SEMANTIC_LIST + ("related_symbols", "modified_files"):
        if not isinstance(state[key], list) or not all(isinstance(x, str) for x in state[key]):
            raise ValueError(key)
    for key in ("verification", "errors", "last_results"):
        if not isinstance(state[key], list):
            raise ValueError(key)
    if len(json.dumps(state, ensure_ascii=False, allow_nan=False).encode()) > 120000:
        raise ValueError("Handover too large")
    return state

def merge_semantic(state, update):
    if not isinstance(update, dict):
        raise ValueError("Expected semantic update object")
    allowed = set(SEMANTIC_TEXT + SEMANTIC_LIST + ("status",))
    if set(update) - allowed:
        raise ValueError("Attempt to update runner-owned fields")
    candidate = dict(state)
    candidate.update(update)
    return validate(candidate, state["task"])
