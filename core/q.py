"""Q backend: local Ollama inference adapter.

Routine execution, handover and filesystem operations are owned by the caller.
"""
import json
import time
import urllib.request


class OllamaQ:
    def __init__(self,cfg,events,trace):
        self.cfg=cfg
        self.events=events
        self.trace=trace

    def qc(self,command,parameters):
        """Q command entry point; no domain execution."""
        if command=="Q:infer":
            if set(parameters)-{"messages","tools","response_format","master_role","role"} or not isinstance(parameters.get("messages"),list):
                raise ValueError("Invalid inference parameters")
            return self.infer(**parameters)
        if command=="Q:models":
            if parameters: raise ValueError("Q:models takes no parameters")
            with urllib.request.urlopen(self.cfg["ollama"].rstrip("/")+"/api/tags",timeout=5) as response:
                return json.load(response)
        if command=="Q:embed":
            if set(parameters)!={"model","input"} or not isinstance(parameters["model"],str) or not (
                isinstance(parameters["input"],str) or isinstance(parameters["input"],list) and all(isinstance(v,str) for v in parameters["input"])):
                raise ValueError("Q:embed requires model and text input")
            req=urllib.request.Request(self.cfg["ollama"].rstrip("/")+"/api/embed",
                json.dumps(parameters,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=self.cfg["timeout"]) as response:
                return json.load(response)
        raise ValueError("Unknown Q command")

    def infer(self,messages,tools=None,response_format=None,master_role=None,role=None):
        for text in (master_role,role):
            if text is not None and not isinstance(text,str): raise ValueError("Role must be text")
        if master_role or role:
            messages=[{"role":"system","content":"\n\n".join(x for x in (master_role,role) if x)}]+messages
        payload={"model":self.cfg["model"],"messages":messages,"stream":True,
                 "options":self.cfg["resolved_options"]}
        if "think" in self.cfg: payload["think"]=self.cfg["think"]
        if tools: payload["tools"]=tools
        if response_format is not None: payload["format"]=response_format
        raw=json.dumps(payload,ensure_ascii=False).encode("utf-8")
        ctx=self.cfg["resolved_options"]["num_ctx"]
        # Conservative byte budget; this is not a tokenizer.
        budget=int(ctx*float(self.cfg.get("context_guard_fraction",0.8))*3)
        if len(raw)>budget:
            raise RuntimeError("Estimated context budget exceeded")
        self.trace("inference_request",payload)
        self.events.emit(current_action="inference",prompt_tokens=None,generated_tokens=None,
                         context_usage=None,generation_tok_s=None,inference_tok_s=None,
                         end_to_end_tok_s=None,ttft=None,reasoning="")
        req=urllib.request.Request(self.cfg["ollama"].rstrip("/")+"/api/chat",
             raw,{"Content-Type":"application/json","Accept":"application/x-ndjson"},method="POST")
        started=time.monotonic()
        first=None
        last_event=0.0
        message={"role":"assistant","content":"","thinking":"","tool_calls":[]}
        final=None
        received=0
        with urllib.request.urlopen(req,timeout=self.cfg["timeout"]) as response:
            for line in response:
                if not line.strip(): continue
                received+=len(line)
                if received>16*1024*1024: raise RuntimeError("Inference response size limit exceeded")
                chunk=json.loads(line)
                if chunk.get("error"): raise RuntimeError(str(chunk["error"]))
                part=chunk.get("message",{})
                if not isinstance(part,dict): raise ValueError("Invalid streamed message")
                now=time.monotonic()
                for field in ("content","thinking"):
                    value=part.get(field,"")
                    if not isinstance(value,str): raise ValueError("Invalid streamed text")
                    message[field]+=value
                    if value and first is None: first=now-started
                if part.get("tool_calls"):
                    if not isinstance(part["tool_calls"],list): raise ValueError("Invalid streamed calls")
                    message["tool_calls"].extend(part["tool_calls"])
                    if first is None: first=now-started
                if now-last_event>=0.25:
                    self.events.emit(ttft=first,reasoning=message["thinking"][-4000:])
                    last_event=now
                if chunk.get("done") is True:
                    final=chunk
                    break
        if final is None: raise RuntimeError("Incomplete inference stream")
        elapsed=time.monotonic()-started
        def rate(count,duration):
            return round(count*1e9/duration,2) if isinstance(count,int) and isinstance(duration,int) and duration>0 else None
        prompt=final.get("prompt_eval_count")
        generated=final.get("eval_count")
        self.events.emit(prompt_tokens=prompt,generated_tokens=generated,
            context_usage=round((prompt+generated)/ctx,4) if isinstance(prompt,int) and isinstance(generated,int) else None,
            ttft=first,reasoning=message["thinking"][-4000:],
            generation_tok_s=rate(generated,final.get("eval_duration")),
            inference_tok_s=rate(generated,final.get("total_duration")),
            end_to_end_tok_s=round(generated/elapsed,2) if isinstance(generated,int) and elapsed>0 else None)
        self.trace("inference_response",{"message":message,"metrics":{k:v for k,v in final.items() if k!="message"}})
        return message
