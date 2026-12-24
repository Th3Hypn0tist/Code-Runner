"""Transport-neutral WebEngine projections and operator actions."""
from pathlib import Path
from core.backend import BackendRegistry
from ollama_fs_runner import atomic_json, load_json, OPTION_KEYS
from core.q import OllamaQ
from core.routine import RoutineRunner
from core.events import NullEvents
from core.sessions import Sessions
from core.definitions import Definitions
from core.binder import bind
from core.tool_adapter import ToolQC, tool_schema
from core.chats import Chats

ROOT=Path(__file__).resolve().parents[1]


class Expose:
    def __init__(self,base,endpoint):
        self.sessions=Sessions(base,endpoint)
        self.definitions=Definitions(ROOT)
        self.selected_routine="#ROUTINES:models"
        self.registry=BackendRegistry()
        self.routine=RoutineRunner()
        self.chats=Chats(ROOT/"sessions"/"chats",self.definitions,self.routine)
        def fields(**types): return {k:{"type":v} for k,v in types.items()}
        def add(ref,handler,label,params=None,required=()):
            self.registry.register(ref,handler,label=label,fields=params,required=required)
        add("RE:create",self.create,"New task",fields(title="string",task="string",required_files="array",related_symbols="array"),("title","task"))
        add("RE:select",self.select,"Select task",fields(id="string"),("id",))
        add("RE:start",lambda:self.start(False),"Start")
        add("RE:resume",lambda:self.start(True),"Resume")
        add("RE:pause",self.pause,"Pause")
        add("RE:save_definition",self.save_definition,"Save definition",fields(symbol="string",definition="object"),("symbol","definition"))
        add("RE:select_routine",self.select_routine,"Select routine",fields(symbol="string"),("symbol",))
        add("RE:new_chat",self.chats.create,"New chat",fields(type="string"),("type",))
        add("RE:send_chat",self.send_chat,"Send chat message",fields(id="string",text="string"),("id","text"))
        add("Q:configure",self.configure,"Save model settings",fields(model="string",options="object",think="string"),("model","options","think"))
        add("Q:models",self.models,"Refresh models")
        add("RE:run_routine",self.run_routine,"Run command list")
        add("RE:pause_routine",self.pause_routine,"Pause command list")

    def design(self):
        return self.definitions.get(self.selected_routine)

    def select_routine(self,symbol):
        if not symbol.startswith("#ROUTINES:"): raise ValueError("Expected routine symbol")
        self.definitions.get(symbol)
        self.selected_routine=symbol
        return self.design()

    def save_definition(self,symbol,definition):
        return self.definitions.put(symbol,definition)

    def send_chat(self,id,text):
        if self.sessions.active(): raise ValueError("Coding task already active")
        return self.chats.send(id,text,self.q().qc)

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
        catalog=self.definitions.catalog()
        steps=bind(self.design(),catalog)
        return self.routine.start(steps,ToolQC(catalog,self.q().qc))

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
        elif symbol=="#RE:CATALOG": data=self.definitions.catalog()
        elif symbol=="#RE:SELECTED_ROUTINE": data={"symbol":self.selected_routine}
        elif symbol=="#RE:CHATS": data={"chats":self.chats.list()}
        elif symbol=="#RE:CHAT": data=self.chats.read(context["id"])
        elif symbol=="#RE:TOOL_SCHEMAS": data={"tools":[tool_schema(ref,value) for ref,value in self.definitions.catalog()["TOOLS"].items()]}
        elif symbol=="#RE:ROUTINE_STATUS": data=self.routine.status
        elif symbol=="#Q:CAPABILITIES": data={"backend":"Ollama","options":sorted(OPTION_KEYS),"actions":self.registry.capabilities()}
        elif symbol.startswith("#ACTION:"): data=self.registry.declaration(symbol[len("#ACTION:"):])
        else: raise ValueError("Unknown projection")
        return {"symbol":symbol,"data":data}


