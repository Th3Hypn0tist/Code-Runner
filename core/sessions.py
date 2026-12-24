"""Shared operator-controlled Code-Runner sessions."""
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from ollama_fs_runner import atomic_json, load_json

class Sessions:
    def __init__(self,base,endpoint):
        self.base=dict(base)
        self.endpoint=endpoint
        self.directory=Path("sessions").resolve()
        self.directory.mkdir(exist_ok=True,mode=0o700)
        self.current=None
        self.process=None
        self.index=0
        self.status=""
    def entries(self):
        return sorted(self.directory.glob("cr200-*/runner.json"),reverse=True)
    def active(self):
        if self.process is None: return False
        code=self.process.poll()
        if code is None: return True
        self.process=None
        if code:
            detail=self.metrics().get("current_action","")
            self.status=f"Runner exited ({code}). {detail} See F9."
        else:
            self.status="Runner stopped: "+self.metrics().get("task_status","unknown")
        return False
    def select(self,path):
        if self.active(): raise RuntimeError("Pause runner before switching sessions")
        self.current=path
        self.status="Session selected. Resume existing sessions."
    def config(self):
        return load_json(self.current) if self.current else self.base
    def create(self,task,title,related):
        if self.active(): raise RuntimeError("Pause before creating another session")
        ident=time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:8]
        folder=self.directory/("cr200-"+ident)
        folder.mkdir(mode=0o700)
        path=folder/"task.md"
        path.write_text(task,encoding="utf-8")
        cfg=dict(self.base)
        cfg.update(task=str(path),state=str(folder/"state.json"),log=str(folder/"debug.jsonl"),
                   event_file=str(folder/"events.json"),memory_mcp=self.endpoint,
                   memory_symbol="MCP#:SM:CodeRunner:Sessions:"+ident,
                   title=title,related_symbols=related)
        self.current=folder/"runner.json"
        atomic_json(self.current,cfg)
        self.status="Draft saved. Start the new task."
    def start(self,resume):
        if self.active(): raise RuntimeError("Runner already active")
        if not self.current: raise RuntimeError("Create or select a task first")
        cfg=self.config()
        if cfg.get("memory_mcp")!=self.endpoint: raise RuntimeError("Session memory endpoint differs")
        cmd=[sys.executable,"-u",str(Path(__file__).resolve().parents[1]/"runner.py"),
             "--config",str(self.current)]
        if resume: cmd.append("--resume")
        with (self.current.parent/"runner.out").open("a",encoding="utf-8") as out:
            self.process=subprocess.Popen(cmd,stdout=out,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                                          start_new_session=True)
        self.status="Resuming" if resume else "Starting"
    def pause(self):
        if self.active():
            self.process.send_signal(signal.SIGTERM)
            self.status="Pause requested; waiting for outstanding operation"
    def metrics(self):
        if not self.current: return {}
        try: return load_json(self.current.parent/"events.json")
        except (OSError,ValueError): return {}
    def setting(self,key,value):
        if self.active() or not self.current: raise RuntimeError("Select an inactive session first")
        cfg=self.config()
        if key=="num_ctx":
            cfg.setdefault("options",{})[key]=value
        else: cfg[key]=value
        atomic_json(self.current,cfg)
    def logs(self):
        if not self.current: return []
        path=self.current.parent/"runner.out"
        try:
            with path.open("rb") as f:
                f.seek(max(0,path.stat().st_size-65536))
                return f.read().decode("utf-8",errors="replace").splitlines()[-200:]
        except OSError: return []
    def can_write(self,symbol):
        # Sessions own their task and handover; never edit these via generic memory UI.
        return (not self.active() and not symbol.startswith("MCP#:SM:CodeRunner:Sessions:")
                and not symbol.lower().endswith((":task",":handover")))

