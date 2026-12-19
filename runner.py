#!/usr/bin/env python3
import argparse
import signal
from ollama_fs_runner import Runner, configuration
from core.engine import Engine
from core.events import Events

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--config",default="config/runner.json")
    p.add_argument("--resume",action="store_true")
    p.add_argument("--context",type=int)
    p.add_argument("--predict",type=int)
    p.add_argument("--think")
    a=p.parse_args()
    cfg=configuration(a)
    if not cfg.get("memory_symbol") or not cfg.get("memory_mcp"):
        p.error("Configure memory_symbol and memory_mcp")
    events=Events(cfg)
    events.emit(current_action="MCP preflight")
    try:
        run(cfg,a.resume,events)
    except Exception as exc:
        events.emit(task_status="error",current_action=str(exc))
        raise

def run(cfg,resume,events):
    r=Runner(cfg)
    for endpoint in (cfg["mcp"],cfg["memory_mcp"]):
        r.rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"CodeRunner","version":"2.0.0"}},endpoint=endpoint)
        r.rpc("notifications/initialized",notify=True,endpoint=endpoint)
        available=r.rpc("tools/list",endpoint=endpoint)["tools"]
        required=({"list_files","read_file","search_files","edit_file","write_file","create_directory","create_file","replace_file"}
                  if endpoint==cfg["mcp"] else {"memory_list","memory_read","memory_create_session","memory_replace"})
        missing=required-{t["name"] for t in available}
        if missing: raise RuntimeError("Missing MCP capabilities: "+", ".join(sorted(missing)))
        if endpoint==cfg["mcp"]:
            for t in available:
                if t["name"] in ("list_files","read_file","search_files","edit_file","write_file","create_directory"):
                    r.tools.append({"type":"function","function":{"name":t["name"],"description":"Create a new UTF-8 file; existing files are never overwritten." if t["name"]=="write_file" else t["description"],"parameters":t["inputSchema"]}})
    engine=Engine(r,events)
    def pause(signum,frame):
        engine.request_pause()
    signal.signal(signal.SIGINT,pause)
    signal.signal(signal.SIGTERM,pause)
    state=engine.run(resume)
    status="paused" if engine.paused else ("round_limit" if state["status"]=="running" else state["status"])
    events.emit(task_status=status,current_action="stopped")
    print(state,flush=True)
    if engine.paused: print("PAUSED: resume with --resume",flush=True)
if __name__=="__main__": main()
