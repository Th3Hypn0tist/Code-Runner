#!/usr/bin/env python3
"""Real HTTP FS/SM services + scripted Ollama. Run explicitly, not on production paths."""
import argparse
import json
import os
import socket
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def wait_service(port,proc):
    for _ in range(100):
        if proc.poll() is not None: raise RuntimeError("MCP exited before startup")
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=.1): return
        except OSError: time.sleep(.05)
    raise RuntimeError("MCP startup timed out")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--fs",required=True,type=Path)
    parser.add_argument("--sm",required=True,type=Path)
    args=parser.parse_args()
    runner=Path(__file__).resolve().parents[1]/"runner.py"
    fs,sm=args.fs.resolve(),args.sm.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        workspace=root/"workspace"
        workspace.mkdir()
        (root/"system.md").write_text("Use permitted tools only.")
        (root/"task.md").write_text("Create and edit test file.")
        fs_port,sm_port=free_port(),free_port()
        while sm_port==fs_port: sm_port=free_port()
        stages=[
            {"tool_calls":[{"function":{"name":"write_file","arguments":{"path":"smoke.py","content":"value = 1\n"}}}]},
            {"content":json.dumps({"status":"running","summary":"Created smoke.py","next_action":"Edit smoke.py"})},
            {"tool_calls":[{"function":{"name":"edit_file","arguments":{"path":"smoke.py","old_text":"1","new_text":"2"}}}]},
            {"content":json.dumps({"status":"complete","summary":"Created and edited smoke.py"})}]
        calls=[]
        entered=threading.Event()
        pause_gate=threading.Event()
        class Model(BaseHTTPRequestHandler):
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(req)
                msg=stages[len(calls)-1]
                if len(calls)==2:
                    entered.set()
                    if not pause_gate.wait(10): raise RuntimeError("Pause signal test timed out")
                data=json.dumps({"message":msg,"done":False})+"\n"+json.dumps({
                    "done":True,"prompt_eval_count":100,"eval_count":20,
                    "eval_duration":1000000000,"total_duration":2000000000})+"\n"
                self.send_response(200)
                self.send_header("Content-Type","application/x-ndjson")
                self.end_headers()
                self.wfile.write(data.encode())
        server=HTTPServer(("127.0.0.1",0),Model)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        children=[]
        env=dict(os.environ,HOME=str(root))
        try:
            for script,param,port in ((fs,workspace,fs_port),(sm,root/"memory.db",sm_port)):
                proc=subprocess.Popen([sys.executable,str(script),str(param),str(port)],cwd=root,
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                children.append(proc)
                wait_service(port,proc)
            cfg={"model":"scripted","ollama":f"http://127.0.0.1:{server.server_port}",
                 "mcp":f"http://127.0.0.1:{fs_port}/mcp","memory_mcp":f"http://127.0.0.1:{sm_port}/mcp",
                 "memory_symbol":"MCP#:SM:Smoke:Session","system":str(root/"system.md"),
                 "task":str(root/"task.md"),"state":str(root/"state.json"),"log":str(root/"debug.jsonl"),
                 "event_file":str(root/"events.json"),"rounds":1,"timeout":5,"options":{"num_ctx":24576}}
            cfg_path=root/"runner.json"
            cfg_path.write_text(json.dumps(cfg))
            cmd=[sys.executable,str(runner),"--config",str(cfg_path)]
            first=subprocess.Popen(cmd,env=env,cwd=root)
            try:
                assert entered.wait(10),"Semantic inference not reached"
                first.send_signal(signal.SIGTERM)
                pause_gate.set()
                assert first.wait(timeout=30)==0
            finally:
                pause_gate.set()
                if first.poll() is None: first.kill(); first.wait()
            assert (workspace/"smoke.py").read_text()=="value = 1\n"
            paused=json.loads((root/"events.json").read_text())
            assert paused["task_status"]=="paused" and paused["handover_revision"]==1
            subprocess.run(cmd+["--resume"],check=True,env=env,cwd=root,timeout=30)
            assert (workspace/"smoke.py").read_text()=="value = 2\n"
            event=json.loads((root/"events.json").read_text())
            assert event["task_status"]=="complete" and event["handover_revision"]==2
            assert event["file_edits"]==1 and event["generated_tokens"]==20
            assert len(calls)==4 and len(calls[2]["messages"])==2
            assert all(call["stream"] for call in calls)
            print("HTTP integration smoke: PASS")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            for proc in children:
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()


if __name__=="__main__": main()
