"""Ordered routine execution. The only backend dependency is the injected qc."""
import json
import threading


class RoutineRunner:
    def __init__(self):
        self.status={"status":"idle","results":[]}
        self.thread=None
        self.stop=threading.Event()

    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self,design,qc,allowed):
        if self.active(): raise ValueError("Routine already active")
        # Freeze the bindings for this run; editing the catalog affects the next run.
        design=json.loads(json.dumps(design))
        steps=[(ref,design["commands"][ref]) for ref in design["routine"]]
        if not steps: raise ValueError("Routine list is empty")
        for _,record in steps:
            if record["command"] not in allowed:
                raise ValueError("Unbound backend command: "+record["command"])
        self.stop.clear()
        self.status={"status":"running","results":[],
                     "steps":[{"id":ref,"command":record["command"]} for ref,record in steps]}
        def run():
            try:
                for ref,record in steps:
                    if self.stop.is_set():
                        self.status["status"]="paused"
                        return
                    self.status["current"]=ref
                    result=qc(record["command"],record["parameters"])
                    rendered=json.dumps(result,ensure_ascii=False)
                    self.status["results"].append({"id":ref,"result":rendered[:65536]})
                self.status["status"]="complete"
            except Exception as exc:
                self.status.update(status="error",error=str(exc))
        self.thread=threading.Thread(target=run,daemon=True)
        self.thread.start()
        return self.status

    def pause(self):
        self.stop.set()
        return self.status
