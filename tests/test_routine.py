import unittest
from core.routine import RoutineRunner
from core.backend import BackendRegistry

class RoutineTests(unittest.TestCase):
    def test_order_and_binding(self):
        seen=[]
        steps=[{"id":str(i),"command":cmd,"parameters":params} for i,(cmd,params) in enumerate([
            ("Q:embed",{"model":"x","input":"a"}),("Q:models",{}),("Q:embed",{"model":"x","input":"a"})])]
        r=RoutineRunner()
        r.start(steps,lambda command,params:seen.append((command,params)))
        r.thread.join(1)
        self.assertEqual(r.status["status"],"complete")
        self.assertEqual([x[0] for x in seen],["Q:embed","Q:models","Q:embed"])
        self.assertEqual(seen[0][1],{"model":"x","input":"a"})

    def test_runner_forwards_unknown_command_without_validation(self):
        seen=[]
        r=RoutineRunner()
        r.start([{"id":"x","command":"X:exec","parameters":{"arbitrary":1}}],
                lambda command,args:seen.append((command,args)))
        r.thread.join(1)
        self.assertEqual(seen,[("X:exec",{"arbitrary":1})])

    def test_failed_call_stops_routine(self):
        r=RoutineRunner()
        seen=[]
        def qc(command,parameters):
            seen.append(command)
            raise RuntimeError("offline")
        r.start([{"id":str(i),"command":"Q:models","parameters":{}} for i in range(2)],qc)
        r.thread.join(1)
        self.assertEqual(r.status["status"],"error")
        self.assertEqual(seen,[ "Q:models"])

    def test_authority_gate(self):
        b=BackendRegistry()
        b.register("RE:start",lambda:self.fail("Unexpected call"),label="Start")
        with self.assertRaises(PermissionError):
            b.dispatch("RE:start",{},authorize=lambda *_:False)
