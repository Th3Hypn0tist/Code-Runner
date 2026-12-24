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

    def start(self,steps,qc,on_finish=None):
        if self.active(): raise ValueError("Routine already active")
        steps=json.loads(json.dumps(steps))
        self.stop.clear()
        self.status={"status":"running","results":[],
                     "steps":[{"id":record["id"],"command":record["command"]} for record in steps]}
        def run():
            outputs=[]
            try:
                for record in steps:
                    if self.stop.is_set():
                        self.status["status"]="paused"
                        return
                    ref=record["id"]
                    self.status["current"]=ref
                    result=qc(record["command"],record["parameters"])
                    outputs.append(result)
                    rendered=json.dumps(result,ensure_ascii=False)
                    self.status["results"].append({"id":ref,"result":rendered[:65536]})
                self.status["status"]="complete"
            except Exception as exc:
                self.status.update(status="error",error=str(exc))
            finally:
                if on_finish:
                    try: on_finish(self.status["status"],outputs)
                    except Exception as exc: self.status.update(status="error",error=str(exc))
        self.thread=threading.Thread(target=run,daemon=True)
        self.thread.start()
        return self.status

    def pause(self):
        self.stop.set()
        return self.status
