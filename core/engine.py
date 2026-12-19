"""Stateless inference cycles; no persistent chat history."""
import json
from pathlib import Path
from ollama_fs_runner import atomic_json, request_json
from core.handover import initial, validate, merge_semantic, SEMANTIC_TEXT, SEMANTIC_LIST
from core.memory import Memory
from core.validation import check
import re
import hashlib
import os
import fcntl
from contextlib import contextmanager

class Engine:
    def __init__(self, transport):
        self.r=transport
        self.cfg=transport.cfg
        self.root=self.cfg["memory_symbol"]
        self.memory=Memory(transport)
        self.task=self.root+":task"
        self.address=self.root+":handover"
        self.identity={"memory":self.cfg["memory_mcp"],"filesystem":self.cfg["mcp"],"root":self.root}
        key=hashlib.sha256(json.dumps([self.identity["memory"],self.root]).encode()).hexdigest()
        self.session_dir=Path.home()/".local/state/code-runner"/key
        self.journal=self.session_dir/"cycle.pending.json"
        self.legacy_journal=Path(self.cfg["state"]).with_suffix(".pending.json")
        self.paused=False

    def request_pause(self):
        self.paused=True

    @contextmanager
    def session_lock(self):
        self.session_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd=os.open(self.session_dir/"runner.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as ex: raise RuntimeError("Session already running") from ex
            yield
        finally:
            os.close(fd)

    def sync_directory(self):
        fd=os.open(self.journal.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)

    def save_journal(self,journal):
        if len(json.dumps(journal,ensure_ascii=False).encode())>32*1024*1024:
            raise RuntimeError("Journal size limit exceeded")
        atomic_json(self.journal,journal)
        self.sync_directory()

    def clear_journal(self):
        self.journal.unlink()
        self.sync_directory()

    def recover(self):
        # Never replay a filesystem tool call. Reconcile observable content only.
        journal=json.loads(self.journal.read_text(encoding="utf-8"))
        if journal.get("identity")!=self.identity or journal.get("version")!=1:
            raise RuntimeError("Unknown journal identity or version; manual reconciliation required")
        original=journal["original"]
        state=validate(json.loads(original),self.task)
        if journal["revision"]!=state["revision"]:
            raise RuntimeError("Journal revision mismatch")
        current=self.memory.read(self.address)
        target=journal.get("target")
        if current!=original and (target is None or current!=target):
            raise RuntimeError("Handover diverged; manual reconciliation required")
        for record in journal.get("mutations",[]):
            status=record["status"]
            if status=="rejected":
                continue
            if status not in ("pending","uncertain","verified"):
                raise RuntimeError("Unknown mutation state")
            actual=self.read_full(record["path"],allow_missing=True)
            if actual==record["after"]:
                record["status"]="verified"
                record["sha256"]=hashlib.sha256(actual.encode()).hexdigest()
            elif status!="verified" and target is None and actual==record["before"]:
                record["status"]="rejected"
                record["recovery"]="Original content observed; saved call not replayed"
            else:
                raise RuntimeError("File diverged: "+record["path"])
        if target is None:
            state["revision"]+=1
            state["modified_files"]=sorted(set(state["modified_files"]) |
                {m["path"] for m in journal.get("mutations",[]) if m["status"]=="verified"})
            state["last_results"]=[{"name":"recovery","result":m["status"]+": "+m["path"]}
                for m in journal.get("mutations",[])]
            state["next_action"]="Review recovered file changes and continue the task; prior calls were not replayed."
            target=json.dumps(validate(state,self.task),ensure_ascii=False)
            journal["target"]=target
        recovered=validate(json.loads(target),self.task)
        if recovered["revision"]!=json.loads(original)["revision"]+1:
            raise RuntimeError("Invalid recovery target revision")
        self.save_journal(journal)
        if current!=target:
            self.memory.replace(self.address,original,target)
        self.clear_journal()
        self.r.trace("cycle_recovered",{"revision":recovered["revision"],"status":recovered["status"]})
        return recovered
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

    def read_full(self,path,allow_missing=False):
        result=self.r.rpc("tools/call",{"name":"read_file","arguments":{"path":path}})
        if result.get("isError"):
            detail=result.get("content",[])
            message=detail[0].get("text","") if len(detail)==1 else ""
            if allow_missing and message.startswith("NOT_FOUND:"):
                return None
            raise ValueError(str(detail))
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
        if any(m["path"]==path and m["status"]!="rejected" for m in journal.get("mutations",[])):
            raise ValueError("Only one mutation per path per cycle")
        if before==after:
            raise ValueError("No-op edit")
        try:
            check(path,before,after)
        except SyntaxError as ex:
            raise ValueError("Invalid Python syntax") from ex
        record={"operation":operation,"path":path,"before":before,"after":after,"status":"pending"}
        journal.setdefault("mutations",[]).append(record)
        self.save_journal(journal)
        # From here any failure is uncertain: retain journal and stop.
        try:
            result=self.r.rpc("tools/call",{"name":operation,"arguments":payload})
        except Exception as ex:
            raise RuntimeError("Mutation outcome requires reconciliation") from ex
        if result.get("isError"):
            detail=result.get("content",[])
            message=detail[0].get("text","") if len(detail)==1 else ""
            if message.startswith(("CONFLICT:","ALREADY_EXISTS:","INVALID_ARGUMENT:")):
                record["status"]="rejected"
                self.save_journal(journal)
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
        self.save_journal(journal)
        return result

    def run(self,resume=False):
        with self.session_lock():
            return self.run_locked(resume)

    def run_locked(self,resume):
        if self.legacy_journal.exists():
            raise RuntimeError("Legacy pending journal requires manual reconciliation")
        if self.journal.exists():
            if not resume: raise RuntimeError("Pending cycle exists; use --resume")
            self.recover()
        if not resume:
            page=self.r.memory_call("memory_list",{"symbol":self.root,"recursive":True,"offset":0,"limit":1})
            if page.get("entries") or page.get("next_offset") is not None:
                raise RuntimeError("Session already exists; use resume")
            self.memory.create(self.task,self.r.task)
            self.memory.create(self.address,json.dumps(initial(self.task)))
        if self.memory.read(self.task)!=self.r.task and not resume:
            raise RuntimeError("Session task mismatch")
        for _ in range(self.cfg["rounds"]):
            original=self.memory.read(self.address)
            state=validate(json.loads(original),self.task)
            if state["status"]!="running" or self.paused: return state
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
            if self.paused: return state
            calls=msg.get("tool_calls") or []
            if not isinstance(calls,list) or len(calls)>64: raise ValueError("Invalid tool calls")
            journal={"version":1,"identity":self.identity,"original":original,"revision":state["revision"],"calls":calls,"results":[]}
            self.save_journal(journal)
            results=[]
            for call in calls:
                if self.paused: return self.recover()
                fn=call.get("function",{}) if isinstance(call,dict) else {}
                if not isinstance(fn,dict): fn={}
                try:
                    result=self.execute(fn,journal)
                except ValueError as ex:
                    result={"isError":True,"content":[{"type":"text","text":str(ex)}]}
                journal["results"].append({"call":fn,"result":result})
                self.save_journal(journal)
                rendered=json.dumps(result,ensure_ascii=False)
                results.append({"name":fn.get("name"),"result":rendered[:self.cfg["max_result"]//max(1,len(calls))]})
            if self.paused: return self.recover()
            messages.append({"role":"user","content":json.dumps({"response":msg.get("content",""),"results":results},ensure_ascii=False)})
            messages.append({"role":"user","content":"Return only a JSON object with semantic fields: summary, phase, objective, next_action, status (running, complete, blocked), and string arrays constraints, completed, pending, decisions, findings, blockers. Preserve important previous findings. Do not return runner-owned fields."})
            update=json.loads(self.infer(messages)["content"])
            if self.paused: return self.recover()
            state=merge_semantic(state,update)
            state["revision"]+=1
            state["last_results"]=results
            state["modified_files"]=sorted(set(state.get("modified_files",[])) | {m["path"] for m in journal.get("mutations",[]) if m["status"]=="verified"})
            self.r.trace("cycle_journal",journal)
            validate(state,self.task)
            current=validate(json.loads(self.memory.read(self.address)),self.task)
            if current["revision"]!=state["revision"]-1:
                raise RuntimeError("Concurrent handover revision change")
            journal["target"]=json.dumps(state,ensure_ascii=False)
            self.save_journal(journal)
            self.memory.replace(self.address,original,journal["target"])
            self.clear_journal()
            print("CYCLE",state["revision"],state["status"],flush=True)
        return state
