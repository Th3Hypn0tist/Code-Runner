"""Stateless inference cycles; no persistent chat history."""
import json
from pathlib import Path
from ollama_fs_runner import atomic_json, request_json
from core.handover import initial, validate, merge_semantic, SEMANTIC_TEXT, SEMANTIC_LIST
from core.memory import Memory
from core.validation import check
import re
import hashlib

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
    def fs(self,name,args):
        result=self.r.rpc("tools/call",{"name":name,"arguments":args})
        if result.get("isError"):
            raise ValueError(str(result.get("content")))
        return result

    def read_full(self,path):
        result=self.fs("read_file",{"path":path})
        parts=result.get("content",[])
        if len(parts)!=1 or parts[0].get("type")!="text":
            raise ValueError("Unexpected read response")
        header,sep,body=parts[0]["text"].partition("\n\n")
        match=re.search(r"Total lines: (\d+)\nReturned lines: (\d+)-(\d+)",header)
        if not sep or not match:
            raise ValueError("Unrecognized file response")
        total,start,end=map(int,match.groups())
        if (start,end)!=( (1,total) if total else (0,0) ):
            raise ValueError("Partial read: mutation denied")
        return body

    def execute(self,fn,journal):
        name,args=fn.get("name"),fn.get("arguments")
        if not isinstance(args,dict):
            raise ValueError("Arguments must be an object")
        if name in ("list_files","read_file","search_files"):
            return self.fs(name,args)
        if name=="write_file":
            if set(args)!={"path","content"} or not all(isinstance(v,str) for v in args.values()):
                raise ValueError("Invalid create arguments")
            path,after=args["path"],args["content"]
            before=None
            operation="create_file"
            payload={"path":path,"content":after}
        elif name=="edit_file":
            if set(args)!={"path","old_text","new_text"} or not all(isinstance(v,str) for v in args.values()):
                raise ValueError("Invalid edit arguments")
            path,old,new=args["path"],args["old_text"],args["new_text"]
            before=self.read_full(path)
            if not old or before.count(old)!=1:
                raise ValueError("Edit must match exactly once")
            after=before.replace(old,new,1)
            operation="replace_file"
            payload={"path":path,"content":after,"expected_sha256":hashlib.sha256(before.encode()).hexdigest()}
        else:
            raise ValueError("Tool denied")
        try:
            check(path,before,after)
        except SyntaxError as ex:
            raise ValueError("Invalid Python syntax") from ex
        record={"operation":operation,"path":path,"before":before,"after":after,"status":"pending"}
        journal.setdefault("mutations",[]).append(record)
        atomic_json(self.journal,journal)
        # From here any failure is uncertain: retain journal and stop.
        result=self.r.rpc("tools/call",{"name":operation,"arguments":payload})
        if result.get("isError"):
            detail=result.get("content",[])
            message=detail[0].get("text","") if len(detail)==1 else ""
            if message.startswith(("CONFLICT:","ALREADY_EXISTS:","INVALID_ARGUMENT:","NOT_FOUND:","PERMISSION_DENIED:")):
                record["status"]="rejected"
                atomic_json(self.journal,journal)
                raise ValueError(message)
            raise RuntimeError("Mutation outcome requires reconciliation")
        try:
            actual=self.read_full(path)
        except Exception as ex:
            raise RuntimeError("Cannot verify edit") from ex
        if actual!=after:
            raise RuntimeError("Edit verification mismatch")
        record["status"]="verified"
        record["sha256"]=hashlib.sha256(actual.encode()).hexdigest()
        atomic_json(self.journal,journal)
        return result

    def run(self,resume=False):
        if self.journal.exists(): raise RuntimeError("Pending cycle requires human reconciliation")
        if not resume:
            page=self.r.memory_call("memory_list",{"symbol":self.root,"recursive":True,"offset":0,"limit":1})
            if page.get("entries") or page.get("next_offset") is not None:
                raise RuntimeError("Session already exists; use resume")
            self.memory.create(self.task,self.r.task)
            self.memory.create(self.address,json.dumps(initial(self.task)))
        for _ in range(self.cfg["rounds"]):
            original=self.memory.read(self.address)
            state=validate(json.loads(original),self.task)
            if state["status"]!="running": return state
            instructions=self.r.instruction_context()
            related={}
            for symbol in state["related_symbols"]:
                if not any(symbol.startswith(root+":") for root in [self.root]+self.r.instruction_roots):
                    raise ValueError("Related symbol outside permitted roots")
                related[symbol]=self.memory.read(symbol)
                if len(json.dumps(related,ensure_ascii=False).encode())>self.cfg["max_result"]:
                    raise ValueError("Related symbols exceed context budget")
            messages=[{"role":"system","content":self.r.system+"\n"+instructions},
                      {"role":"user","content":json.dumps({"task":self.memory.read(self.task),"handover":state,"related":related},ensure_ascii=False)}]
            msg=self.infer(messages,[t for t in self.r.tools if t["function"]["name"] in ("list_files","read_file","search_files","edit_file","write_file")])
            calls=msg.get("tool_calls") or []
            journal={"revision":state["revision"],"calls":calls,"results":[]}
            atomic_json(self.journal,journal)
            results=[]
            for call in calls:
                fn=call["function"]
                try:
                    result=self.execute(fn,journal)
                except ValueError as ex:
                    result={"isError":True,"content":[{"type":"text","text":str(ex)}]}
                journal["results"].append({"call":fn,"result":result})
                atomic_json(self.journal,journal)
                rendered=json.dumps(result,ensure_ascii=False)
                results.append({"name":fn.get("name"),"result":rendered[:self.cfg["max_result"]//max(1,len(calls))]})
            messages.append({"role":"user","content":json.dumps({"response":msg.get("content",""),"results":results},ensure_ascii=False)})
            messages.append({"role":"user","content":"Return only a JSON object with semantic fields: summary, phase, objective, next_action, status (running, complete, blocked), and string arrays constraints, completed, pending, decisions, findings, blockers. Preserve important previous findings. Do not return runner-owned fields."})
            update=json.loads(self.infer(messages)["content"])
            state=merge_semantic(state,update)
            state["revision"]+=1
            state["last_results"]=results
            state["modified_files"]=sorted(set(state.get("modified_files",[])) | {m["path"] for m in journal.get("mutations",[]) if m["status"]=="verified"})
            self.r.trace("cycle_journal",journal)
            validate(state,self.task)
            current=validate(json.loads(self.memory.read(self.address)),self.task)
            if current["revision"]!=state["revision"]-1:
                raise RuntimeError("Concurrent handover revision change")
            self.memory.replace(self.address,original,json.dumps(state,ensure_ascii=False))
            self.journal.unlink()
            print("CYCLE",state["revision"],state["status"],flush=True)
        return state
