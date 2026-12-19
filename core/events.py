"""Atomic operator metrics snapshots; no bot-controlled execution."""
import time
from pathlib import Path
from ollama_fs_runner import atomic_json


class Events:
    def __init__(self,cfg):
        self.path=Path(cfg.get("event_file") or Path(cfg["state"]).with_suffix(".events.json"))
        self.started=time.monotonic()
        self.data={"model":cfg["model"],"sampling_parameters":cfg["resolved_options"],
                   "task_status":"starting","current_action":"initializing","cycle":0,
                   "tool_calls":0,"tool_success":0,"tool_failed":0,"tool_rejected":0,
                   "file_reads":0,"file_writes":0,"file_edits":0,"directories":0,
                   "prompt_tokens":None,"generated_tokens":None,"context_usage":None,
                   "generation_tok_s":None,"inference_tok_s":None,"end_to_end_tok_s":None,
                   "ttft":None,"reasoning":None,"handover_revision":None,
                   "handover_size":None,"related_symbols":[],"completed":[],"pending":[],
                   "blockers":[],"modified_files":[],"tools":[]}
    def emit(self,**fields):
        self.data.update(fields)
        self.data.update(runtime=round(time.monotonic()-self.started,2),updated_at=time.time())
        atomic_json(self.path,self.data)
    def handover(self,state,size):
        self.emit(cycle=state["revision"],handover_revision=state["revision"],handover_size=size,
                  task_status=state["status"],related_symbols=state["related_symbols"],
                  completed=state["completed"],pending=state["pending"],blockers=state["blockers"],
                  modified_files=state["modified_files"],current_action="checkpoint")
    def tool(self,name,path,status):
        self.data["tool_calls"]+=1
        self.data["tool_"+status]+=1
        metric={"read_file":"file_reads","write_file":"file_writes","edit_file":"file_edits",
                "create_directory":"directories"}.get(name)
        if metric and status=="success": self.data[metric]+=1
        history=self.data["tools"][-99:]+[{"name":name,"path":path,"status":status}]
        self.emit(tools=history,current_action=name)


class NullEvents:
    def emit(self,**fields): pass
    def handover(self,state,size): pass
    def tool(self,name,path,status): pass
