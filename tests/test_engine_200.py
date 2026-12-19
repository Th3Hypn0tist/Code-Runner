"""Offline regression tests for 2.0 streaming, mutation routes and TUI config."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.engine import Engine, parse_semantic, SEMANTIC_SCHEMA
from core.events import Events
from core.handover import initial
from tui import Sessions


class Transport:
    def __init__(self,root):
        self.cfg={"memory_symbol":"MCP#:SM:Test:Session","memory_mcp":"memory",
                  "mcp":"filesystem","state":str(root/"state.json"),"model":"mock",
                  "ollama":"http://127.0.0.1:11434","resolved_options":{"num_ctx":24576},
                  "timeout":5}
        self.files={}
        self.dirs=set()
        self.calls=[]
    def trace(self,*args): pass
    def rpc(self,method,params):
        name=params["name"]
        args=params["arguments"]
        self.calls.append((name,args))
        path=args.get("path")
        if name=="read_file":
            if path not in self.files:
                return {"isError":True,"content":[{"type":"text","text":"NOT_FOUND: missing"}]}
            body=self.files[path]
            n=len(body.splitlines())
            text=f"Path: {path}\nTotal lines: {n}\nReturned lines: {1 if n else 0}-{n}\n\n"+body
        elif name=="create_file":
            if path in self.files:
                return {"isError":True,"content":[{"type":"text","text":"ALREADY_EXISTS: exists"}]}
            self.files[path]=args["content"]; text="OK"
        elif name=="replace_file":
            import hashlib
            assert args["expected_sha256"]==hashlib.sha256(self.files[path].encode()).hexdigest()
            self.files[path]=args["content"]; text="OK"
        elif name=="create_directory":
            self.dirs.add(path); text="Created"
        elif name=="list_files":
            text=json.dumps({"entries":[{"name":x,"type":"directory"} for x in self.dirs],"next_offset":None})
        else: raise AssertionError(name)
        return {"content":[{"type":"text","text":text}]}


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.r=Transport(self.root)
        self.events=Events(self.r.cfg)
        with patch("core.engine.Path.home",return_value=self.root):
            self.engine=Engine(self.r,self.events)
        self.engine.session_dir.mkdir(parents=True)
    def mutate(self,name,**args):
        journal={}
        self.engine.execute({"name":name,"arguments":args},journal)
        return journal["mutations"][0]
    def test_create_and_verify(self):
        record=self.mutate("write_file",path="a.py",content="x=1\n")
        self.assertEqual(record["status"],"verified")
        self.assertEqual(self.r.calls[0][0],"create_file")
        with self.assertRaisesRegex(ValueError,"ALREADY_EXISTS"):
            self.mutate("write_file",path="a.py",content="x=2\n")
        self.assertEqual(self.r.files["a.py"],"x=1\n")
    def test_edit_conditional_hash(self):
        self.r.files["a.py"]="x=1\n"
        self.assertEqual(self.mutate("edit_file",path="a.py",old_text="1",new_text="2")["status"],"verified")
        self.assertEqual(self.r.files["a.py"],"x=2\n")
        self.assertIn("replace_file",[x[0] for x in self.r.calls])
    def test_invalid_python_not_written(self):
        with self.assertRaisesRegex(ValueError,"syntax"):
            self.mutate("write_file",path="a.py",content="x=")
        self.assertEqual(self.r.calls,[])
    def test_directory_verified(self):
        self.assertEqual(self.mutate("create_directory",path="folder")["status"],"verified")
        with self.assertRaisesRegex(ValueError,"exists"):
            self.mutate("create_directory",path="folder")
    def test_inference_stream_metrics(self):
        chunks=[{"message":{"thinking":"thinking","content":""},"done":False},
                {"message":{"content":"hello"},"done":False},
                {"message":{"tool_calls":[{"function":{"name":"list_files","arguments":{"path":"."}}}]},"done":False},
                {"done":True,"prompt_eval_count":30,"eval_count":10,"eval_duration":1000000000,
                 "total_duration":2000000000}]
        body=io.BytesIO(b"".join(json.dumps(x).encode()+b"\n" for x in chunks))
        with patch("core.engine.urllib.request.urlopen",return_value=body):
            msg=self.engine.infer([{"role":"user","content":"task"}],[{"type":"function"}])
        self.assertEqual(msg["content"],"hello")
        self.assertEqual(len(msg["tool_calls"]),1)
        self.assertEqual(self.events.data["generation_tok_s"],10)
        self.assertEqual(self.events.data["inference_tok_s"],5)
        self.assertEqual(json.loads(self.events.path.read_text())["prompt_tokens"],30)
    def test_semantic_marker(self):
        self.assertEqual(parse_semantic('{"status":"complete"}\nTASK_COMPLETE')["status"],"complete")
        with self.assertRaises(ValueError):
            parse_semantic('{"status":"running"}\nTASK_COMPLETE')
        with self.assertRaises(ValueError):
            parse_semantic('{"status":"running"}\n{"status":"complete"}')
    def test_semantic_retries_without_tools(self):
        state=initial(self.engine.task)
        responses=[{"content":'{"status":"running"}\nextra'},{"content":'{"status":"running","summary":"ok"}'}]
        with patch.object(self.engine,"infer",side_effect=responses) as infer:
            result=self.engine.semantic_checkpoint(state,{"task":"task"},[],"")
        self.assertEqual(result["summary"],"ok")
        self.assertEqual(infer.call_count,2)
        for args in infer.call_args_list:
            self.assertEqual(len(args.args),1)
            self.assertIn("checkpoint summarizer",args.args[0][0]["content"])
        self.assertEqual(self.r.calls,[])
    def test_semantic_retries_bounded(self):
        state=initial(self.engine.task)
        with patch.object(self.engine,"infer",return_value={"content":"invalid"}) as infer:
            with self.assertRaisesRegex(ValueError,"three attempts"):
                self.engine.semantic_checkpoint(state,{},[],"")
        self.assertEqual(infer.call_count,3)
        self.assertEqual(self.r.calls,[])
    def test_pending_blocks_completion(self):
        state=initial(self.engine.task)
        state.update(status="complete",pending=["Create ARCHITECTURE.md"])
        self.assertTrue(self.engine.guard_completion(state))
        self.assertEqual(state["status"],"running")
    def test_required_output_missing_or_empty(self):
        self.r.cfg["required_files"]=["ARCHITECTURE.md"]
        for content in (None,"","  "):
            if content is not None: self.r.files["ARCHITECTURE.md"]=content
            state=initial(self.engine.task)
            state["status"]="complete"
            self.assertTrue(self.engine.guard_completion(state))
            self.assertIn("ARCHITECTURE.md",state["next_action"])
        self.r.files["ARCHITECTURE.md"]="# Architecture"
        state=initial(self.engine.task)
        state["status"]="complete"
        self.assertFalse(self.engine.guard_completion(state))
    def test_resume_reopens_inconsistent_completed_session(self):
        from unittest.mock import Mock
        state=initial(self.engine.task)
        state.update(status="complete",pending=["Create ARCHITECTURE.md"])
        checkpoint=[json.dumps(state)]
        memory=Mock()
        memory.read.side_effect=lambda symbol: "Task" if symbol==self.engine.task else checkpoint[0]
        def cas(symbol,before,after):
            self.assertEqual(before,checkpoint[0])
            checkpoint[0]=after
        memory.replace.side_effect=cas
        self.engine.memory=memory
        self.r.cfg.update(rounds=1,max_result=48000)
        self.r.system="System"
        self.r.instruction_context=lambda: ""
        self.r.instruction_roots=[]
        self.r.tools=[]
        def stop(*args):
            self.engine.request_pause()
            return {}
        self.engine.infer=stop
        result=self.engine.run(resume=True)
        self.assertEqual(result["status"],"running")
        self.assertEqual(result["revision"],1)
        self.assertEqual(memory.replace.call_count,1)
        self.assertFalse(self.engine.journal.exists())
    def test_subprocess_failure_status(self):
        with patch("tui.Path.resolve",return_value=self.root):
            sessions=Sessions({"model":"mock"},"memory")
        from unittest.mock import Mock
        sessions.process=Mock()
        sessions.process.poll.return_value=1
        self.assertFalse(sessions.active())
        self.assertIn("exited (1)",sessions.status)
    def test_incomplete_stream_rejected(self):
        body=io.BytesIO(b'{"message":{"content":"unfinished"},"done":false}\n')
        with patch("core.engine.urllib.request.urlopen",return_value=body):
            with self.assertRaisesRegex(RuntimeError,"Incomplete"):
                self.engine.infer([{"role":"user","content":"task"}])
    def test_task_config(self):
        with patch("tui.Path.resolve",return_value=self.root):
            sessions=Sessions({"model":"mock"},"memory")
        sessions.create("do something","Title",[])
        cfg=sessions.config()
        self.assertTrue(cfg["memory_symbol"].startswith("MCP#:SM:CodeRunner:Sessions:"))
        self.assertEqual(Path(cfg["task"]).read_text(),"do something")
        self.assertFalse(sessions.can_write(cfg["memory_symbol"]+":task"))
        sessions.setting("num_ctx",24576)
        self.assertEqual(sessions.config()["options"]["num_ctx"],24576)


if __name__=="__main__":
    unittest.main()
