"""Chats bind one frozen routine; generated artifacts remain drafts."""
import json
import re
import uuid
from pathlib import Path
from ollama_fs_runner import atomic_json, load_json
from core.binder import bind
from core.tool_adapter import ToolQC


class Chats:
    def __init__(self,directory,definitions,runner):
        self.directory=Path(directory)
        self.definitions=definitions
        self.runner=runner
        self.active_id=None

    def path(self,id):
        if not isinstance(id,str) or not re.fullmatch(r"[a-f0-9]{32}",id):
            raise ValueError("Invalid chat id")
        return self.directory/(id+".json")

    def list(self):
        result=[]
        for path in sorted(self.directory.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True):
            try:
                c=load_json(path)
                result.append({"id":c["id"],"type":c["type"],"title":c["title"]})
            except (ValueError,OSError,KeyError): continue
        return result

    def create(self,type):
        catalog=self.definitions.catalog()
        chat_type=catalog["CHATTYPES"][type]
        routine=catalog["ROUTINES"][chat_type["routine"]]
        if chat_type["output"] not in ("text","routine","tool","role"): raise ValueError("Unknown chat output")
        tools={s["tool"]:catalog["TOOLS"][s["tool"]] for s in routine["steps"]}
        roles={r:catalog["ROLES"][r] for r in [routine.get("master_role")]+[s.get("role") for s in routine["steps"]] if r}
        mcp={t["implementation"]["instance"]:catalog["MCP"][t["implementation"]["instance"]]
             for t in tools.values() if t["implementation"]["type"]=="mcp"}
        id=uuid.uuid4().hex
        c={"id":id,"type":type,"title":type.split(":")[-1],"output":chat_type["output"],
           "routine":routine,"catalog":{"TOOLS":tools,"ROLES":roles,"MCP":mcp},
           "messages":[],"status":"idle"}
        atomic_json(self.path(id),c)
        return self.read(id)

    def read(self,id):
        c=load_json(self.path(id))
        public={k:c[k] for k in ("id","type","title","output","messages","status")}|{"error":c.get("error","")}
        if public["status"]=="running" and self.active_id!=id: public["status"]="interrupted"
        return public

    def send(self,id,text,qc):
        if self.runner.active(): raise ValueError("Routine already active")
        if not isinstance(text,str) or not text.strip() or len(text)>120000: raise ValueError("Invalid message")
        path=self.path(id)
        chat=load_json(path)
        # A stopped process cannot leave a permanent running chat.
        chat["messages"].append({"role":"user","content":text})
        if len(json.dumps(chat["messages"]).encode())>512000: raise ValueError("Chat history limit; start a new chat")
        messages=list(chat["messages"])
        if chat["output"] in ("routine","tool","role"):
            catalog=self.definitions.catalog()
            names={key:list(catalog[key]) for key in ("TOOLS","MCP","ROLES","ROUTINES")}
            messages=[{"role":"system","content":"Available symbols: "+json.dumps(names)}]+messages
        steps=bind(chat["routine"],chat["catalog"],{"messages":messages})
        def finish(status,outputs):
            chat["status"]=status
            if status=="complete" and outputs:
                answer=outputs[-1]
                content=answer.get("content") if isinstance(answer,dict) and answer.get("role")=="assistant" else json.dumps(answer,ensure_ascii=False)
                if not isinstance(content,str): content=json.dumps(answer,ensure_ascii=False)
                if len(content)>524288: raise ValueError("Chat output too large")
                chat["messages"].append({"role":"assistant","content":content})
            atomic_json(path,chat)
            self.active_id=None
        chat["status"]="running"
        self.active_id=id
        atomic_json(path,chat)
        try:
            self.runner.start(steps,ToolQC(chat["catalog"],qc),finish)
        except Exception:
            chat["status"]="error"
            self.active_id=None
            atomic_json(path,chat)
            raise
        return self.read(id)
