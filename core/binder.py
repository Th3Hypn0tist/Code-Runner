"""Resolve operator-defined bindings before handing the list to the runner."""
import copy


def bind(routine,catalog,inputs=None):
    inputs=inputs or {}
    master=routine.get("master_role")
    def role(symbol):
        return catalog["ROLES"][symbol]["text"] if symbol else ""
    def value(v):
        if isinstance(v,dict):
            if set(v)=={"$input"}: return copy.deepcopy(inputs[v["$input"]])
            return {k:value(x) for k,x in v.items()}
        if isinstance(v,list): return [value(x) for x in v]
        return v
    steps=[]
    for i,step in enumerate(routine["steps"]):
        symbol=step["tool"]
        definition=catalog["TOOLS"][symbol]
        arguments=value(step.get("arguments",{}))
        properties=definition["arguments"].get("properties",{})
        if "master_role" in properties:
            if master: arguments["master_role"]=role(master)
            else: arguments.pop("master_role",None)
        if "role" in properties:
            if step.get("role"): arguments["role"]=role(step["role"])
            else: arguments.pop("role",None)
        steps.append({"id":str(i+1),"command":symbol,"parameters":arguments})
    return steps
