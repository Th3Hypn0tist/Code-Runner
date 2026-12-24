import tempfile
import unittest
from pathlib import Path
from core.definitions import Definitions
from core.tool_adapter import ToolQC, tool_schema
from core.binder import bind
from core.routine import RoutineRunner
from core.chats import Chats

class DefinitionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.defs=Definitions(self.root)
        self.tool={"description":"Test","implementation":{"type":"q","command":"Q:infer"},
                   "arguments":{"type":"object","properties":{"messages":{"type":"array"},"role":{"type":"string"},"master_role":{"type":"string"}},"required":["messages"],"additionalProperties":False}}
        self.defs.put("#TOOLS:Q:test",self.tool)
        self.defs.put("#ROLES:master",{"text":"Master"})
        self.defs.put("#ROLES:step",{"text":"Step"})
        self.routine={"master_role":"#ROLES:master","steps":[{"tool":"#TOOLS:Q:test","role":"#ROLES:step","arguments":{"messages":{"$input":"messages"}}}]}
        self.defs.put("#ROUTINES:chat",self.routine)
        self.defs.put("#CHATTYPES:test",{"routine":"#ROUTINES:chat","output":"text"})

    def test_symbol_mapping(self):
        self.assertEqual(self.defs.path("#MCP:filesystem:FS"),self.root/"MCP/filesystem/FS.json")
        self.assertTrue((self.root/"TOOLS/Q/test.json").exists())
        self.assertEqual((self.root/"ROLES/master.md").read_text(),"Master")
        with self.assertRaises(ValueError): self.defs.path("#TOOLS:..:bad")
        (self.root/"TOOLS"/"else").symlink_to("/tmp")
        with self.assertRaises(ValueError): self.defs.path("#TOOLS:else:bad")

    def test_binder_and_adapter(self):
        catalog=self.defs.catalog()
        steps=bind(self.routine,catalog,{"messages":[]})
        self.assertEqual(steps[0]["parameters"],{"messages":[],"master_role":"Master","role":"Step"})
        seen=[]
        qc=ToolQC(catalog,lambda cmd,args:seen.append((cmd,args)))
        qc(steps[0]["command"],steps[0]["parameters"])
        self.assertEqual(seen[0][0],"Q:infer")
        with self.assertRaises(ValueError): qc("#TOOLS:Q:test",{"messages":"bad"})
        self.assertEqual(tool_schema("#TOOLS:Q:test",self.tool)["function"]["parameters"],self.tool["arguments"])

    def test_chat_freezes_routine(self):
        runner=RoutineRunner()
        chats=Chats(self.root/"chats",self.defs,runner)
        created=chats.create("#CHATTYPES:test")
        self.defs.put("#ROLES:master",{"text":"Changed"})
        def fake(cmd,args):
            self.assertEqual(args["master_role"],"Master")
            return {"role":"assistant","content":"Hello"}
        chats.send(created["id"],"Hi",fake)
        runner.thread.join(1)
        public=chats.read(created["id"])
        self.assertEqual(public["status"],"complete")
        self.assertEqual(public["messages"][-1]["content"],"Hello")

    def test_local_execution_disabled(self):
        catalog=self.defs.catalog()
        catalog["TOOLS"]["#TOOLS:bad"]={"arguments":{"type":"object"},"implementation":{"type":"python"}}
        with self.assertRaises(PermissionError): ToolQC(catalog,lambda *_:None)("#TOOLS:bad",{})
