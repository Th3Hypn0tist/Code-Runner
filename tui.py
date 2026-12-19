#!/usr/bin/env python3
"""Operator-only curses control panel for Code-Runner 2.0."""
import argparse
import curses
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from ollama_fs_runner import request_json, atomic_json, load_json
from ui.memory import Browser, edit_text

PAGES=("Overview","Memory","Tasks","Inference","Tools","File changes","Hardware","Settings","Logs")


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
        self.status="Session selected. F1 / 2 resumes existing sessions."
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
        self.status="Draft saved. F1 / 1 starts the new task."
    def start(self,resume):
        if self.active(): raise RuntimeError("Runner already active")
        if not self.current: raise RuntimeError("Create or select a task on F3")
        cfg=self.config()
        if cfg.get("memory_mcp")!=self.endpoint: raise RuntimeError("Session memory endpoint differs")
        cmd=[sys.executable,"-u",str(Path(__file__).resolve().with_name("runner.py")),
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


def hardware():
    lines=[f"CPU threads: {os.cpu_count() or 'N/A'}"]
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith(("MemTotal:","MemAvailable:","SwapTotal:","SwapFree:")):
                lines.append(line)
    except OSError: lines.append("RAM: N/A")
    try:
        result=subprocess.run(["nvidia-smi","--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw",
                               "--format=csv"],capture_output=True,text=True,timeout=3,check=True)
        lines.extend(result.stdout.splitlines())
    except (OSError,subprocess.SubprocessError): lines.append("GPU telemetry: N/A")
    return lines


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default="config/runner.json")
    parser.add_argument("--memory")
    args=parser.parse_args()
    base=load_json(args.config)
    endpoint=args.memory or base.get("memory_mcp") or "http://127.0.0.1:9998/mcp"
    sessions=Sessions(base,endpoint)
    seq=0
    def rpc(method,params,notify=False):
        nonlocal seq
        seq+=1
        req={"jsonrpc":"2.0","method":method,"params":params}
        if not notify: req["id"]=seq
        result=request_json(endpoint,req,10)
        if notify: return
        if result.get("id")!=seq or "error" in result: raise RuntimeError(str(result))
        return result["result"]
    def connect():
        rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"CodeRunner-TUI","version":"2.0.0"}})
        rpc("notifications/initialized",{},True)
    def call(name,arguments):
        result=rpc("tools/call",{"name":name,"arguments":arguments})
        if result.get("isError"): raise RuntimeError(str(result["content"]))
        return json.loads(result["content"][0]["text"])
    def prompt(screen,label):
        h,w=screen.getmaxyx()
        screen.move(h-2,0); screen.clrtoeol()
        screen.addnstr(h-2,0,label,w-1)
        screen.move(h-1,0); screen.clrtoeol()
        curses.echo(); screen.timeout(-1)
        try: return screen.getstr(h-1,0,w-2).decode("utf-8")
        finally: curses.noecho(); screen.timeout(200)
    def val(value):
        return "N/A" if value is None else str(value)
    def run(screen):
        screen.keypad(True); screen.timeout(200)
        browser=None
        page=1
        scroll=0
        hw=[]
        msg=""
        while True:
            screen.erase()
            h,w=screen.getmaxyx()
            if h<6 or w<25:
                screen.addnstr(0,0,"Resize terminal",max(0,w-1))
                screen.refresh()
                if screen.getch() in (ord("q"),ord("Q")) and not sessions.active(): break
                continue
            def line(y,text,attr=0):
                if 0<=y<h:
                    try: screen.addnstr(y,0,str(text).replace("\t"," "),w-1,attr)
                    except curses.error: pass
            line(0,"Code-Runner 2.0.0  |  "+"  ".join("F"+str(i+1)+" "+p for i,p in enumerate(PAGES)))
            line(1,f"F{page} {PAGES[page-1]} | "+("ACTIVE" if sessions.active() else "STOPPED")+" | Q Quit",curses.A_BOLD)
            metrics=sessions.metrics()
            cfg=sessions.config()
            data=[]
            if page==1:
                data=[f"Session: {cfg.get('title','N/A')}",f"Symbol: {cfg.get('memory_symbol','N/A')}",
                      f"Model: {val(metrics.get('model',cfg.get('model')))}",
                      f"Status: {val(metrics.get('task_status'))}",
                      f"Action: {val(metrics.get('current_action'))}",
                      f"Cycle: {val(metrics.get('cycle'))}   Runtime: {val(metrics.get('runtime'))} s",
                      f"Revision: {val(metrics.get('handover_revision'))}   Handover: {val(metrics.get('handover_size'))} bytes",
                      f"Tools: {val(metrics.get('tool_calls'))}   Success: {val(metrics.get('tool_success'))}   Rejected: {val(metrics.get('tool_rejected'))}   Failed: {val(metrics.get('tool_failed'))}",
                      "", "1 Start new  |  2 Resume  |  3 Pause  |  F3 Tasks", "", "Completed:",
                      *metrics.get("completed",[]),"Pending:",*metrics.get("pending",[]),"Blockers:",*metrics.get("blockers",[])]
            elif page==2:
                if browser is None: data=["1 Connect memory manager"]
                else: browser.draw(screen)
            elif page==3:
                entries=sessions.entries()
                sessions.index=min(sessions.index,max(0,len(entries)-1))
                data=["1 New task   2 Select highlighted task   3 Related symbols (draft only)   4 Required files",""]
                for i,path in enumerate(entries):
                    label=load_json(path).get("title",path.parent.name)
                    data.append(("> " if i==sessions.index else "  ")+label+(" [selected]" if path==sessions.current else ""))
                data.extend(["","Related symbols:",*cfg.get("related_symbols",[]),"Required files:",*cfg.get("required_files",[])])
            elif page==4:
                keys=("model","sampling_parameters","prompt_tokens","generated_tokens","context_usage","generation_tok_s","inference_tok_s","end_to_end_tok_s","ttft")
                data=[f"{k}: {val(metrics.get(k))}" for k in keys]
                data.extend(["","Local model thinking (last 4000 characters):",*str(metrics.get("reasoning") or "N/A").splitlines()])
            elif page==5:
                data=["Recent restricted MCP calls (up to 100):"]
                data.extend(f"{x.get('status')}: {x.get('name')} {x.get('path') or ''}" for x in reversed(metrics.get("tools",[])))
            elif page==6:
                data=["Verified files:",*metrics.get("modified_files",[])]
            elif page==7:
                data=["1 Refresh hardware",*hw]
            elif page==8:
                data=["1 Model   2 Context size   3 Think (true/false/low/medium/high)","",
                      *json.dumps(cfg,indent=2,ensure_ascii=False).splitlines()]
            elif page==9:
                data=sessions.logs() or ["No runner output yet"]
            if not (page==2 and browser):
                if page==3 and sessions.index+2>=scroll+h-4: scroll=sessions.index+2-(h-5)
                scroll=max(0,min(scroll,max(0,len(data)-h+4)))
                for y,value in enumerate(data[scroll:scroll+h-4],2): line(y,value)
                line(h-2,sessions.status)
                line(h-1,msg)
            screen.refresh()
            k=screen.getch()
            if k==-1: continue
            try:
                if k in (ord("q"),ord("Q")):
                    if sessions.active(): sessions.pause(); msg="Wait until paused before quitting."
                    else: break
                elif curses.KEY_F1<=k<=curses.KEY_F9:
                    page=k-curses.KEY_F1+1; scroll=0; msg=""
                    if page==7 and not hw: hw=hardware()
                elif page==2:
                    if browser is None and k==ord("1"):
                        connect(); browser=Browser(call,sessions.can_write)
                    elif browser:
                        browser.message=""; browser.key(screen,k)
                elif page==1 and k==ord("1"): sessions.start(False)
                elif page==1 and k==ord("2"): sessions.start(True)
                elif page==1 and k==ord("3"): sessions.pause()
                elif page==3 and k==ord("1"):
                    title=prompt(screen,"Task title:")
                    if title:
                        task=edit_text(screen,"")
                        if task and task.strip():
                            related=[x.strip() for x in prompt(screen,"Related symbols, comma separated (optional):").split(",") if x.strip()]
                            sessions.create(task,title,related)
                elif page==3 and k==ord("2"):
                    entries=sessions.entries()
                    if entries: sessions.select(entries[sessions.index])
                elif page==3 and k==ord("3"):
                    if not sessions.current: raise RuntimeError("Select a draft")
                    if (sessions.current.parent/"events.json").exists(): raise RuntimeError("Related symbols are fixed after start")
                    related=[x.strip() for x in prompt(screen,"Related symbols, comma separated:").split(",") if x.strip()]
                    sessions.setting("related_symbols",related)
                elif page==3 and k==ord("4"):
                    if not sessions.current: raise RuntimeError("Select a task first")
                    files=[x.strip() for x in prompt(screen,"Required output files, relative paths, comma separated:").split(",") if x.strip()]
                    sessions.setting("required_files",files)
                elif page==3 and k==curses.KEY_UP: sessions.index=max(0,sessions.index-1)
                elif page==3 and k==curses.KEY_DOWN:
                    sessions.index=min(max(0,len(sessions.entries())-1),sessions.index+1)
                elif page==7 and k==ord("1"): hw=hardware()
                elif page==8 and k==ord("1"):
                    model=prompt(screen,"Model tag:")
                    if model: sessions.setting("model",model)
                elif page==8 and k==ord("2"):
                    size=int(prompt(screen,"Context (>=24576):"))
                    if size<24576: raise ValueError("Minimum context 24576")
                    sessions.setting("num_ctx",size)
                elif page==8 and k==ord("3"):
                    value=prompt(screen,"Think:")
                    if value not in ("true","false","low","medium","high"): raise ValueError("Invalid think value")
                    sessions.setting("think",value)
                elif k in (curses.KEY_UP,curses.KEY_PPAGE): scroll=max(0,scroll-(1 if k==curses.KEY_UP else h-5))
                elif k in (curses.KEY_DOWN,curses.KEY_NPAGE): scroll+=1 if k==curses.KEY_DOWN else h-5
                msg=""
            except Exception as exc:
                msg=str(exc)
                if page==2 and browser: browser.message=msg
    try: curses.wrapper(run)
    finally:
        if sessions.active(): sessions.pause()

if __name__=="__main__": main()
