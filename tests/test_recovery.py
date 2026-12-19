"""Recovery regressions; no network or model required."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.engine import Engine
from core.handover import initial


class Transport:
    def __init__(self, path):
        self.cfg={"memory_symbol":"MCP#:SM:Test:Session", "memory_mcp":"memory",
                  "mcp":"filesystem", "state":str(path/"state.json"), "rounds":1}
        self.task="Test"
        self.traces=[]
    def trace(self,kind,data):
        self.traces.append(kind)


class Memory:
    def __init__(self, original):
        self.value=original
        self.writes=0
    def read(self,symbol):
        return self.value
    def replace(self,symbol,before,after):
        if self.value!=before:
            raise RuntimeError("CAS conflict")
        self.value=after
        self.writes+=1


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home=Path(self.tmp.name)
        with patch("core.engine.Path.home",return_value=home):
            self.engine=Engine(Transport(home))
        self.engine.session_dir.mkdir(parents=True)
        self.original=json.dumps(initial(self.engine.task))
        self.engine.memory=Memory(self.original)
        self.files={}
        self.engine.read_full=lambda path,allow_missing=False:self.files.get(path)
        self.engine.execute=lambda *args: self.fail("Recovery replayed a tool call")

    def journal(self,status="pending",before=None,after="new",target=None):
        value={"version":1,"identity":self.engine.identity,"original":self.original,
               "revision":0,"calls":[],"results":[],
               "mutations":[{"path":"file.txt","before":before,"after":after,"status":status}]}
        if target is not None: value["target"]=target
        self.engine.save_journal(value)
        return value

    def test_interrupted_before_create(self):
        self.journal()
        state=self.engine.recover()
        self.assertEqual(state["modified_files"],[])
        self.assertEqual(state["revision"],1)
        self.assertFalse(self.engine.journal.exists())

    def test_interrupted_after_create(self):
        self.journal()
        self.files["file.txt"]="new"
        state=self.engine.recover()
        self.assertEqual(state["modified_files"],["file.txt"])
        self.assertEqual(self.engine.memory.writes,1)

    def test_interrupted_after_replace_before_verification(self):
        self.journal(before="old")
        self.files["file.txt"]="new"
        self.assertEqual(self.engine.recover()["modified_files"],["file.txt"])

    def test_unknown_content_retains_journal(self):
        self.journal(before="old")
        self.files["file.txt"]="third party content"
        with self.assertRaises(RuntimeError): self.engine.recover()
        self.assertTrue(self.engine.journal.exists())
        self.assertEqual(self.engine.memory.writes,0)

    def test_committed_handover_is_not_committed_again(self):
        state=initial(self.engine.task)
        state.update(revision=1,modified_files=["file.txt"])
        target=json.dumps(state)
        self.journal(status="verified",target=target)
        self.files["file.txt"]="new"
        self.engine.memory.value=target
        self.assertEqual(self.engine.recover(),state)
        self.assertEqual(self.engine.memory.writes,0)
        self.assertFalse(self.engine.journal.exists())

    def test_conflicting_handover_retains_journal(self):
        self.journal()
        self.engine.memory.value="different"
        with self.assertRaises(RuntimeError): self.engine.recover()
        self.assertTrue(self.engine.journal.exists())

    def test_local_session_lock(self):
        with self.engine.session_lock():
            with self.assertRaises(RuntimeError):
                with self.engine.session_lock(): pass
        with self.engine.session_lock(): pass

    def test_paused_before_next_cycle(self):
        original_read=self.engine.memory.read
        self.engine.memory.read=lambda symbol:"Test" if symbol==self.engine.task else original_read(symbol)
        self.engine.request_pause()
        self.engine.infer=lambda *args:self.fail("Paused runner inferred")
        state=self.engine.run(resume=True)
        self.assertEqual(state["revision"],0)


if __name__=="__main__":
    unittest.main()
