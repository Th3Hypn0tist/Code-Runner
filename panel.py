#!/usr/bin/env python3
"""Code-Runner terminal panel. No external dependencies."""
import json
import subprocess
import sys
from pathlib import Path
from ollama_fs_runner import atomic_json, load_json, read_prompt

ROOT = Path(__file__).resolve().parent
SESSIONS = ROOT / "sessions"
CONFIG = ROOT / "config/runner.json"

def choose(items):
    for i, item in enumerate(items, 1):
        print(f" {i}  {item}")
    value = input("Select [0 Back]: ").strip()
    return items[int(value)-1] if value.isdigit() and 1 <= int(value) <= len(items) else None

def launch(folder, resume=False, reset=False):
    command = [sys.executable, str(ROOT/"ollama_fs_runner.py"), "--config", str(folder/"config.json")]
    if resume:
        command.append("--resume")
    if reset:
        command.append("--reset-context")
    subprocess.run(command, cwd=ROOT, check=False)

def new_task():
    cfg = load_json(CONFIG)
    project = input("Project: ").strip()
    if not project:
        return
    task = input(f"Task prompt [{cfg['task']}]: ").strip() or cfg["task"]
    system = input(f"System prompt [{cfg['system']}]: ").strip() or cfg["system"]
    for field, value in (("task",task),("system",system)):
        path = (ROOT / value).resolve()
        read_prompt(path)
        cfg[field] = str(path)
    cfg["model"] = input(f"Model [{cfg['model']}]: ").strip() or cfg["model"]
    profile = input("Profile JSON [configured default]: ").strip()
    if profile:
        cfg["profile"] = str((ROOT/profile).resolve())
    context = input("Context [32768]: ").strip()
    context = int(context or "32768")
    if context < 24576:
        raise ValueError("Minimum context is 24576")
    cfg.setdefault("options",{})["num_ctx"] = context
    SESSIONS.mkdir(exist_ok=True)
    number = max([int(p.name) for p in SESSIONS.iterdir() if p.is_dir() and p.name.isdigit()] or [0])+1
    folder = SESSIONS/f"{number:04d}"
    folder.mkdir(mode=0o700)
    cfg.update(state=str(folder/"state.json"),log=str(folder/"debug.jsonl"),project=project)
    if ':' in project or any(ord(c)<32 for c in project):
        raise ValueError('Invalid project symbol')
    registry=input('MCP registry path [configured/default endpoints]: ').strip() or cfg.get('mcp_registry')
    if registry:
        services=load_json(Path(registry).expanduser())['services']
        endpoints={item.get('id'): 'http://127.0.0.1:'+str(item['port'])+'/mcp' for item in services}
        cfg['mcp']=endpoints['FS']
        cfg['memory_mcp']=endpoints['SM']
    else:
        cfg.setdefault('memory_mcp','http://127.0.0.1:9998/mcp')
    cfg['memory_symbol']='MCP#:SM:'+project+':'+folder.name
    cfg['auto_compact']=True
    atomic_json(folder/"config.json",cfg)
    launch(folder)

def sessions(resume=False):
    folders = sorted(p for p in SESSIONS.glob("*") if (p/"config.json").is_file())
    folder = choose(folders)
    if folder is None:
        return
    if resume:
        launch(folder,True,input("Reset context? [y/N]: ").lower()=="y")
    else:
        state=folder/"state.json"
        if state.exists():
            data=load_json(state)
            print(json.dumps({"round":data.get("round"),"stats":data.get("stats"),"pending_uncertain":data.get("pending_uncertain")},indent=2))
        print("Log:",folder/"debug.jsonl")

def edit_config():
    cfg=load_json(CONFIG)
    print(json.dumps(cfg,indent=2))
    field=input("Setting name [Enter Back]: ").strip()
    if field:
        cfg[field]=json.loads(input("New JSON value: "))
        atomic_json(CONFIG,cfg)

def main():
    while True:
        try:
            cfg=load_json(CONFIG)
            print("\n CODE-RUNNER 1.2.0 PANEL")
            print(" Model:",cfg.get("model")," Ollama:",cfg.get("ollama"))
            print(" 1 New task\n 2 Resume task\n 3 Sessions\n 4 Settings / sampling\n Q Quit")
            action=input("Select: ").strip().lower()
            if action=="q": return
            if action=="1": new_task()
            elif action=="2": sessions(True)
            elif action=="3": sessions()
            elif action=="4": edit_config()
        except (ValueError,OSError,KeyError,RuntimeError) as exc:
            print("ERROR:",exc)
        except (EOFError,KeyboardInterrupt):
            return

if __name__=="__main__":
    main()
