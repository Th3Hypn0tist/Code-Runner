"""Versioned, bounded execution state."""
import json

def initial(task):
    return {"schema_version":"1.0.0","task":task,"revision":0,"status":"running",
            "summary":"","next_action":"","related_symbols":[],"last_results":[]}

def validate(state, task):
    if not isinstance(state,dict) or state.get("schema_version")!="1.0.0" or state.get("task")!=task:
        raise ValueError("Invalid handover identity")
    if type(state.get("revision")) is not int or state["revision"]<0:
        raise ValueError("Invalid revision")
    if state.get("status") not in ("running","complete","blocked"):
        raise ValueError("Invalid status")
    for k in ("summary","next_action"):
        if not isinstance(state.get(k),str): raise ValueError(k)
    for k in ("related_symbols","last_results"):
        if not isinstance(state.get(k),list): raise ValueError(k)
    if len(json.dumps(state,ensure_ascii=False).encode())>120000:
        raise ValueError("Handover too large")
    return state
