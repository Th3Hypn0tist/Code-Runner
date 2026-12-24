"""Tool adapter and qc routing; the runner only forwards ordered calls."""
import hashlib
import json
from urllib.parse import urlparse
from ollama_fs_runner import request_json


def validate(schema,value,path="arguments"):
    """Supported JSON Schema subset for invocation contracts, not runner logic."""
    if not isinstance(schema,dict): raise ValueError("Invalid schema")
    unknown=set(schema)-{"type","description","properties","required","additionalProperties","items","enum","default","minimum","maximum","minLength","maxLength","minItems","maxItems","title"}
    if unknown: raise ValueError("Unsupported schema keywords: "+", ".join(sorted(unknown)))
    kinds={"object":lambda v:isinstance(v,dict),"array":lambda v:isinstance(v,list),
           "string":lambda v:isinstance(v,str),"integer":lambda v:type(v) is int,
           "number":lambda v:type(v) in (int,float),"boolean":lambda v:type(v) is bool,
           "null":lambda v:v is None}
    kind=schema.get("type")
    if kind is not None and (kind not in kinds or not kinds[kind](value)): raise ValueError(path+": expected "+str(kind))
    if "enum" in schema and value not in schema["enum"]: raise ValueError(path+": not in enum")
    if isinstance(value,dict):
        properties=schema.get("properties",{})
        if not set(schema.get("required",[]))<=set(value): raise ValueError(path+": missing required field")
        if schema.get("additionalProperties") is False and set(value)-set(properties): raise ValueError(path+": unexpected field")
        for key,v in value.items():
            if key in properties: validate(properties[key],v,path+"."+key)
            elif isinstance(schema.get("additionalProperties"),dict): validate(schema["additionalProperties"],v,path+"."+key)
    if isinstance(value,list) and "items" in schema:
        for i,v in enumerate(value): validate(schema["items"],v,path+"."+str(i))
    for key,op in (("minimum",lambda v,b:v<b),("maximum",lambda v,b:v>b)):
        if key in schema and type(value) in (int,float) and op(value,schema[key]): raise ValueError(path+": "+key)
    for key,op in (("minLength",lambda v,b:len(v)<b),("maxLength",lambda v,b:len(v)>b),
                   ("minItems",lambda v,b:len(v)<b),("maxItems",lambda v,b:len(v)>b)):
        if key in schema and isinstance(value,(list,str)) and op(value,schema[key]): raise ValueError(path+": "+key)


def tool_schema(symbol,definition):
    name="t_"+hashlib.sha256(symbol.encode()).hexdigest()[:20]
    return {"type":"function","function":{"name":name,
        "description":symbol+" — "+definition.get("description",""),
        "parameters":definition["arguments"]}}


class ToolQC:
    def __init__(self,catalog,qc):
        self.catalog=catalog
        self.qc=qc

    def __call__(self,symbol,arguments):
        tool=self.catalog["TOOLS"][symbol]
        validate(tool["arguments"],arguments)
        impl=tool["implementation"]
        if impl["type"]=="q":
            return self.qc(impl["command"],arguments)
        if impl["type"]=="mcp":
            instance=self.catalog["MCP"][impl["instance"]]
            return self.mcp(instance,impl["tool"],arguments)
        if impl["type"] in ("python","shell"):
            raise PermissionError("Local execution is not enabled before an execution boundary is available")
        raise ValueError("Unknown tool implementation")

    @staticmethod
    def mcp(instance,name,arguments):
        if name not in instance["tools"]: raise PermissionError("Tool not in configured MCP scope")
        parsed=urlparse(instance["endpoint"])
        if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Invalid MCP endpoint")
        seq=0
        def rpc(method,params,notify=False):
            nonlocal seq
            seq+=1
            payload={"jsonrpc":"2.0","method":method,"params":params}
            if not notify: payload["id"]=seq
            answer=request_json(instance["endpoint"],payload,instance.get("timeout",60))
            if notify: return None
            if not isinstance(answer,dict) or answer.get("id")!=seq or "error" in answer:
                raise RuntimeError("MCP RPC failed")
            return answer["result"]
        rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"Q","version":"1"}})
        rpc("notifications/initialized",{},True)
        result=rpc("tools/call",{"name":name,"arguments":arguments})
        if result.get("isError"): raise RuntimeError(str(result.get("content"))[:4000])
        return result
