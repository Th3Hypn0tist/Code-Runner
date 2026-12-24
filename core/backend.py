"""Transport-neutral, explicitly registered backend operations.

Domain handlers own behavior. The caller supplies authority at dispatch time.
No runtime discovery of Python functions and no implicit execution.
"""
import re

REF=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*:[A-Za-z0-9][A-Za-z0-9_-]*$")


class BackendRegistry:
    def __init__(self):
        self._operations={}
    def register(self,ref,handler,*,label,fields=None,required=()):
        if not isinstance(ref,str) or not REF.fullmatch(ref) or ref in self._operations:
            raise ValueError("Invalid or duplicate operation")
        if not callable(handler): raise TypeError("Handler required")
        fields=dict(fields or {})
        if not set(required)<=set(fields): raise ValueError("Unknown required field")
        self._operations[ref]=(handler,{"label":label,"fields":fields,"required":list(required)})
    def declaration(self,ref):
        if ref not in self._operations: raise ValueError("Unknown operation")
        return {"id":ref.split(":")[1],"label":self._operations[ref][1]["label"],"action":ref}
    def capabilities(self):
        return [{"action":ref,**spec} for ref,(_,spec) in self._operations.items()]
    def dispatch(self,ref,args,*,authorize):
        if ref not in self._operations: raise ValueError("Unknown operation")
        if not isinstance(args,dict): raise ValueError("Arguments must be an object")
        handler,spec=self._operations[ref]
        if set(args)-set(spec["fields"]) or not set(spec["required"])<=set(args):
            raise ValueError("Invalid operation arguments")
        for key,value in args.items():
            kind=spec["fields"][key]["type"]
            if not ((kind=="string" and isinstance(value,str)) or
                    (kind=="array" and isinstance(value,list) and all(isinstance(v,str) for v in value)) or
                    (kind=="object" and isinstance(value,dict)) or
                    (kind=="boolean" and type(value) is bool) or
                    (kind=="integer" and type(value) is int)):
                raise ValueError("Invalid field: "+key)
        if not authorize(ref,args): raise PermissionError("Operation denied")
        return handler(**args)
