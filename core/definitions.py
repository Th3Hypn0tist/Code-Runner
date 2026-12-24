"""Filesystem symbol adapters. Symbols are addresses, not memory objects."""
import json
import re
from pathlib import Path
from ollama_fs_runner import atomic_json

ROOTS={"TOOLS":".json","MCP":".json","ROLES":".md","ROUTINES":".json","CHATTYPES":".json"}
SEGMENT=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class Definitions:
    def __init__(self,root):
        self.root=Path(root).resolve()

    def path(self,symbol):
        if not isinstance(symbol,str) or not symbol.startswith("#"):
            raise ValueError("Expected symbol")
        parts=symbol[1:].split(":")
        if len(parts)<2 or parts[0] not in ROOTS or any(not SEGMENT.fullmatch(p) for p in parts):
            raise ValueError("Invalid definition symbol")
        path=self.root.joinpath(*parts).with_suffix(ROOTS[parts[0]])
        # Never follow symlinks, including intermediate directories.
        for parent in (path,*path.parents):
            if parent==self.root: break
            if parent.is_symlink(): raise ValueError("Symlinks not allowed")
        return path

    def get(self,symbol):
        path=self.path(symbol)
        if path.stat().st_size>524288: raise ValueError("Definition too large")
        if path.suffix==".md": return {"text":path.read_text(encoding="utf-8")}
        data=json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data,dict): raise ValueError("Expected JSON object")
        return data

    @staticmethod
    def check(domain,d):
        # Definition contract belongs to the adapter/editor, not the runner.
        def ref(value,prefix):
            if not isinstance(value,str) or not value.startswith("#"+prefix+":"): raise ValueError("Expected "+prefix+" symbol")
        def obj(value):
            if not isinstance(value,dict): raise ValueError("Expected object")
        if domain=="TOOLS":
            obj(d.get("implementation"));obj(d.get("arguments"))
            if not isinstance(d.get("description"),str) or d["arguments"].get("type")!="object":
                raise ValueError("Tool needs description and object arguments")
            impl=d["implementation"]
            if impl.get("type")=="q":
                if not isinstance(impl.get("command"),str): raise ValueError("Q command required")
            elif impl.get("type")=="mcp":
                ref(impl.get("instance"),"MCP")
                if not isinstance(impl.get("tool"),str): raise ValueError("MCP tool required")
            elif impl.get("type") not in ("shell","python"): raise ValueError("Unknown implementation")
        elif domain=="MCP":
            if not isinstance(d.get("endpoint"),str) or not isinstance(d.get("tools"),list) or not all(isinstance(t,str) for t in d["tools"]):
                raise ValueError("MCP instance requires endpoint and tool list")
        elif domain=="ROUTINES":
            if d.get("master_role"): ref(d["master_role"],"ROLES")
            if not isinstance(d.get("steps"),list) or len(d["steps"])>512: raise ValueError("Expected routine step list")
            for step in d["steps"]:
                obj(step);ref(step.get("tool"),"TOOLS");obj(step.get("arguments"))
                if step.get("role"): ref(step["role"],"ROLES")
        elif domain=="CHATTYPES":
            ref(d.get("routine"),"ROUTINES")
            if d.get("output") not in ("text","routine","tool","role"): raise ValueError("Invalid output type")

    def put(self,symbol,definition):
        path=self.path(symbol)
        if not isinstance(definition,dict) or len(json.dumps(definition,ensure_ascii=False).encode())>262144:
            raise ValueError("Invalid definition")
        self.check(symbol[1:].split(":")[0],definition)
        if path.suffix==".md":
            if set(definition)!={"text"} or not isinstance(definition["text"],str): raise ValueError("Role requires text")
            path.parent.mkdir(parents=True,exist_ok=True)
            import os, tempfile
            fd,temp=tempfile.mkstemp(dir=path.parent,prefix=".role-")
            try:
                with os.fdopen(fd,"w",encoding="utf-8") as out: out.write(definition["text"])
                os.replace(temp,path)
            finally:
                if os.path.exists(temp): os.unlink(temp)
        else:
            atomic_json(path,definition)
        return self.get(symbol)

    def symbols(self,domain):
        if domain not in ROOTS: raise ValueError("Unknown adapter")
        root=self.root/domain
        if not root.is_dir() or root.is_symlink(): return []
        result=[]
        for path in sorted(root.rglob("*"+ROOTS[domain])):
            symbol="#"+":".join(path.relative_to(self.root).with_suffix("").parts)
            try:
                if self.path(symbol).is_file(): result.append(symbol)
            except ValueError: continue
        return result

    def catalog(self):
        return {domain:{symbol:self.get(symbol) for symbol in self.symbols(domain)} for domain in ROOTS}
