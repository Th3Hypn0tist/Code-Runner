#!/usr/bin/env python3
"""Local WebEngine Expose bridge. No shell, Git or arbitrary file endpoint."""
import argparse
import base64
import ipaddress
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from core.backend import BackendRegistry
from ollama_fs_runner import atomic_json, load_json, OPTION_KEYS
from core.q import OllamaQ
from core.routine import RoutineRunner
from core.events import NullEvents
from tui import Sessions

ROOT=Path(__file__).resolve().parent
INITIAL_COMMANDS=[
    {"id":"models","command":"Q:models","parameters":{}},
    {"id":"chat","command":"Q:infer","parameters":{"messages":[{"role":"user","content":"Hello"}]}},
    {"id":"embedding","command":"Q:embed","parameters":{"model":"nomic-embed-text-v2-moe","input":"Example text"}},
]
SEGMENT=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
COMMAND=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*:[A-Za-z0-9][A-Za-z0-9_-]*$")


class Expose:
    def __init__(self,base,endpoint,design_path=None):
        self.sessions=Sessions(base,endpoint)
        self.design_path=design_path or ROOT/"sessions"/"routine-design.json"
        self.registry=BackendRegistry()
        self.routine=RoutineRunner()
        def fields(**types): return {k:{"type":v} for k,v in types.items()}
        def add(ref,handler,label,params=None,required=()):
            self.registry.register(ref,handler,label=label,fields=params,required=required)
        add("RE:create",self.create,"New task",fields(title="string",task="string",required_files="array",related_symbols="array"),("title","task"))
        add("RE:select",self.select,"Select task",fields(id="string"),("id",))
        add("RE:start",lambda:self.start(False),"Start")
        add("RE:resume",lambda:self.start(True),"Resume")
        add("RE:pause",self.pause,"Pause")
        add("RE:save_design",self.save_design,"Save routine draft",fields(commands="object",routine="array"),("commands","routine"))
        add("Q:configure",self.configure,"Save model settings",fields(model="string",options="object",think="string"),("model","options","think"))
        add("Q:models",self.models,"Refresh models")
        add("RE:run_routine",self.run_routine,"Run command list")
        add("RE:pause_routine",self.pause_routine,"Pause command list")

    def design(self):
        if self.design_path.exists(): return load_json(self.design_path)
        return {"commands":{c["id"]:{"command":c["command"],"parameters":c["parameters"]} for c in INITIAL_COMMANDS},
                "routine":["models"]}

    def save_design(self,commands,routine):
        if len(commands)>256 or len(routine)>512: raise ValueError("Design too large")
        for key,value in commands.items():
            if not isinstance(key,str) or not SEGMENT.fullmatch(key): raise ValueError("Invalid command id")
            if not isinstance(value,dict) or set(value)!={"command","parameters"}: raise ValueError("Invalid command record")
            if not isinstance(value["command"],str) or not COMMAND.fullmatch(value["command"]): raise ValueError("Use DOMAIN:ACTION")
            if not isinstance(value["parameters"],dict): raise ValueError("Parameters must be an object")
        if any(ref not in commands for ref in routine): raise ValueError("Unknown routine command binding")
        design={"commands":commands,"routine":routine}
        if len(json.dumps(design).encode())>262144: raise ValueError("Design too large")
        atomic_json(self.design_path,design)
        return design

    def create(self,title,task,required_files=None,related_symbols=None):
        if not title.strip() or not task.strip() or len(title)>200 or len(task)>120000: raise ValueError("Task/title invalid")
        self.sessions.create(task,title,related_symbols or [])
        self.sessions.setting("required_files",required_files or [])
        return self.snapshot()

    def select(self,id):
        match=next((x for x in self.sessions.entries() if x.parent.name==id),None)
        if match is None: raise ValueError("Unknown task")
        self.sessions.select(match)
        return self.snapshot()

    def start(self,resume):
        if self.routine.active(): raise ValueError("Routine already active")
        self.sessions.start(resume)
        return self.snapshot()

    def pause(self):
        self.sessions.pause()
        return self.snapshot()

    def configure(self,model,options,think):
        if not model.strip() or len(model)>200 or set(options)-OPTION_KEYS: raise ValueError("Invalid model options")
        if "num_ctx" in options and (type(options["num_ctx"]) is not int or options["num_ctx"]<24576):
            raise ValueError("Minimum context 24576")
        if think not in ("","true","false","low","medium","high"): raise ValueError("Invalid think")
        if self.sessions.active() or not self.sessions.current: raise ValueError("Select an inactive task first")
        cfg=self.sessions.config()
        cfg.update(model=model,options=options)
        if think: cfg["think"]=think
        else: cfg.pop("think",None)
        atomic_json(self.sessions.current,cfg)
        return self.snapshot()

    def q(self):
        cfg=dict(self.sessions.config())
        cfg.setdefault("ollama","http://127.0.0.1:11434")
        cfg.setdefault("timeout",900)
        cfg.setdefault("model","gpt-oss:20b")
        cfg["resolved_options"]=dict(cfg.get("options",{}))
        cfg["resolved_options"].setdefault("num_ctx",32768)
        cfg["resolved_options"]["presence_penalty"]=0
        if cfg.get("think") in ("true","false"): cfg["think"]=cfg["think"]=="true"
        return OllamaQ(cfg,NullEvents(),lambda *args:None)

    def run_routine(self):
        if self.sessions.active() or self.routine.active():
            raise ValueError("Another inference routine is active")
        return self.routine.start(self.design(),self.q().qc,("Q:models","Q:infer","Q:embed"))

    def pause_routine(self):
        return self.routine.pause()

    def models(self):
        data=self.q().qc("Q:models",{})
        return {"models":[x.get("name") for x in data.get("models",[]) if isinstance(x.get("name"),str)]}

    def snapshot(self):
        active=self.sessions.active()
        cfg=self.sessions.config()
        tasks=[]
        for path in self.sessions.entries():
            try: item=load_json(path)
            except (OSError,ValueError): continue
            tasks.append({"id":path.parent.name,"title":item.get("title",path.parent.name)})
        task=""
        if self.sessions.current:
            task=(Path(cfg["task"]).read_text(encoding="utf-8")[:120000])
        return {"active":active,"status":self.sessions.status,"tasks":tasks,
                "selected":self.sessions.current.parent.name if self.sessions.current else None,
                "task":task,"title":cfg.get("title",""),"required_files":cfg.get("required_files",[]),
                "related_symbols":cfg.get("related_symbols",[]),"model":cfg.get("model","gpt-oss:20b"),
                "options":cfg.get("options",{}),"think":cfg.get("think",""),
                "metrics":self.sessions.metrics(),"logs":self.sessions.logs()}

    def project(self,symbol,context):
        if symbol=="#SITE": data={"id":"workspace","label":"AI Workspace","path":"/","children":[]}
        elif symbol=="#WEB":
            if context.get("path")!="/": raise ValueError("Unknown page")
            data={"page":{"id":"workspace","title":"AI Workspace","menuitem":"Workspace","description":""},
                  "children":[],"placements":[{"id":"workbench","kind":"projector","order":0,
                  "ref":"RE:workspace","title":None}]}
        elif symbol=="#PROJECTOR:RE:workspace":
            data={"renderer":"/app/re/renderers/workspace.js","projection":{"state":"#RE:STATE","design":"#RE:DESIGN"}}
        elif symbol=="#RE:STATE": data=self.snapshot()
        elif symbol=="#RE:DESIGN": data=self.design()
        elif symbol=="#RE:ROUTINE_STATUS": data=self.routine.status
        elif symbol=="#Q:CAPABILITIES": data={"backend":"Ollama","options":sorted(OPTION_KEYS),"actions":self.registry.capabilities()}
        elif symbol.startswith("#ACTION:"): data=self.registry.declaration(symbol[len("#ACTION:"):])
        else: raise ValueError("Unknown projection")
        return {"symbol":symbol,"data":data}


class Handler(BaseHTTPRequestHandler):
    def reply(self,status,data,mime="application/json; charset=utf-8"):
        if isinstance(data,dict): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        address=self.connection.getsockname()[0]
        hosts={f"{address}:{self.server.server_port}"}
        if ipaddress.ip_address(address).is_loopback:
            hosts.add(f"localhost:{self.server.server_port}")
        return self.headers.get("Host") in hosts

    def authorized(self):
        if not self.valid_host():
            self.reply(403,{"error":"Access via the server IP address"})
            return False
        expected=self.server.operator_auth
        if expected and not secrets.compare_digest(
                self.headers.get("Authorization","").encode(),expected):
            self.send_response(401)
            self.send_header("WWW-Authenticate",'Basic realm="Code-Runner"')
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length","0")
            self.end_headers()
            return False
        return True

    def do_GET(self):
        if not self.authorized(): return
        static={"/":("index.html","text/html"),"/web/boot.js":("boot.js","text/javascript"),
                "/web/style.css":("style.css","text/css"),"/app/re/renderers/workspace.js":("workspace.js","text/javascript")}
        if self.path in static:
            name,mime=static[self.path]
            data=(ROOT/"web"/name).read_bytes()
            if self.path=="/": data=data.replace(b"__TOKEN__",self.server.token.encode())
            return self.reply(200,data,mime+"; charset=utf-8")
        prefix="/lib/webengine/"
        if self.path.startswith(prefix):
            rel=self.path[len(prefix):]
            if rel=="webengine.js" or re.fullmatch(r"core/[A-Za-z0-9_-]+\.js",rel):
                root=self.server.webengine
                path=(root/rel).resolve()
                if path.is_relative_to(root) and path.is_file():
                    return self.reply(200,path.read_bytes(),"text/javascript; charset=utf-8")
        self.reply(404,{"error":"Not found"})

    def do_POST(self):
        if not self.authorized(): return
        if self.headers.get("Origin") not in (None,"http://"+self.headers.get("Host","")) or not secrets.compare_digest(self.headers.get("X-Expose-Token",""),self.server.token):
            return self.reply(403,{"error":"Local operator boundary"})
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            return self.reply(415,{"error":"JSON required"})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=524288: raise ValueError("Invalid body length")
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict): raise ValueError("Object required")
            if self.path=="/api/project":
                result=self.server.expose.project(body["symbol"],body.get("context",{}))
            elif self.path=="/api/action":
                # Standalone local operator boundary, not a substitute for AccessCore.
                result=self.server.expose.registry.dispatch(body["action"],body.get("parameters",{}),authorize=lambda ref,args:True)
            else: return self.reply(404,{"error":"Not found"})
            self.reply(200,{"result":result} if self.path=="/api/action" else result)
        except (ValueError,TypeError,KeyError,RuntimeError,OSError) as exc:
            self.reply(400,{"error":str(exc)})


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default="config/runner.json")
    parser.add_argument("--webengine",type=Path,default=ROOT.parent/"WebEngine")
    parser.add_argument("--host",type=ipaddress.IPv4Address,default=ipaddress.IPv4Address("127.0.0.1"))
    parser.add_argument("--port",type=int,default=8885)
    args=parser.parse_args()
    base=load_json(Path(args.config))
    webengine=args.webengine.resolve()
    if not (webengine/"webengine.js").is_file(): parser.error("Provide local WebEngine checkout with --webengine")
    expose=Expose(base,base.get("memory_mcp") or "http://127.0.0.1:9998/mcp")
    with HTTPServer((str(args.host),args.port),Handler) as server:
        server.expose=expose
        server.webengine=webengine
        server.token=secrets.token_urlsafe(32)
        server.operator_auth=None
        if not args.host.is_loopback:
            password=secrets.token_urlsafe(24)
            server.operator_auth=b"Basic "+base64.b64encode(("operator:"+password).encode())
            print("LAN login: operator / "+password,flush=True)
            print("Trusted LAN only: HTTP is not encrypted. No AccessCore.",flush=True)
        print(f"WebEngine Expose: http://{args.host}:{server.server_port}",flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally: expose.pause(); expose.pause_routine()


if __name__=="__main__": main()
