"""Stateless inference cycles; no persistent chat history."""
import json
from pathlib import Path
from ollama_fs_runner import atomic_json, request_json
from core.handover import initial, validate
from core.memory import Memory

class Engine:
    def __init__(self, transport):
        self.r=transport
        self.cfg=transport.cfg
        self.root=self.cfg["memory_symbol"]
        self.memory=Memory(transport)
        self.task=self.root+":task"
        self.address=self.root+":handover"
        self.journal=Path(self.cfg["state"]).with_suffix(".pending.json")
    def infer(self,messages,tools=None):
        payload={"model":self.cfg["model"],"messages":messages,"stream":False,
                 "options":self.cfg["resolved_options"]}
        if "think" in self.cfg: payload["think"]=self.cfg["think"]
        if tools: payload["tools"]=tools
        self.r.trace("inference_request",payload)
        result=request_json(self.cfg["ollama"].rstrip("/")+"/api/chat",payload,self.cfg["timeout"])
        self.r.trace("inference_response",result)
        return result["message"]
    def run(self,resume=False):
        if self.journal.exists(): raise RuntimeError("Pending cycle requires human reconciliation")
        if not resume:
            self.memory.write(self.task,self.r.task)
            self.memory.write(self.address,json.dumps(initial(self.task)))
        for _ in range(self.cfg["rounds"]):
            state=validate(json.loads(self.memory.read(self.address)),self.task)
            if state["status"]!="running": return state
            instructions=self.r.instruction_context()
            messages=[{"role":"system","content":self.r.system+"\n"+instructions},
                      {"role":"user","content":json.dumps({"task":self.memory.read(self.task),"handover":state},ensure_ascii=False)}]
            msg=self.infer(messages,[t for t in self.r.tools if t["function"]["name"] in ("list_files","read_file","search_files")])
            calls=msg.get("tool_calls") or []
            atomic_json(self.journal,{"revision":state["revision"],"calls":calls})
            results=[]
            for call in calls:
                fn=call["function"]
                if fn["name"] not in ("list_files","read_file","search_files"): raise ValueError("Tool denied in read-only prototype")
                result=self.r.rpc("tools/call",{"name":fn["name"],"arguments":fn["arguments"]})
                results.append({"call":fn,"result":result})
            messages.append({"role":"user","content":json.dumps({"response":msg.get("content",""),"results":results},ensure_ascii=False)})
            messages.append({"role":"user","content":"Return only JSON with summary, next_action and status (running, complete, blocked). Preserve important previous findings."})
            update=json.loads(self.infer(messages)["content"])
            state.update({k:update[k] for k in ("summary","next_action","status")})
            state["revision"]+=1
            state["last_results"]=results
            validate(state,self.task)
            self.memory.write(self.address,json.dumps(state,ensure_ascii=False))
            self.journal.unlink()
            print("CYCLE",state["revision"],state["status"],flush=True)
        return state
