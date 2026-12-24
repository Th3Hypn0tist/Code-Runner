import unittest
from core.routine import RoutineRunner
from core.backend import BackendRegistry


class RoutineTests(unittest.TestCase):
    def test_order_and_binding(self):
        seen=[]
        design={"commands":{"a":{"command":"Q:models","parameters":{}},
                            "b":{"command":"Q:embed","parameters":{"model":"x","input":"a"}}},
                "routine":["b","a","b"]}
        r=RoutineRunner()
        r.start(design,lambda command,params:seen.append((command,params)),{"Q:models","Q:embed"})
        r.thread.join(1)
        self.assertEqual(r.status["status"],"complete")
        self.assertEqual([x[0] for x in seen],["Q:embed","Q:models","Q:embed"])
        self.assertEqual(seen[0][1],{"model":"x","input":"a"})

    def test_unknown_command_rejected_before_run(self):
        r=RoutineRunner()
        with self.assertRaises(ValueError):
            r.start({"commands":{"x":{"command":"X:exec","parameters":{}}},"routine":["x"]},
                    lambda *_:self.fail("Unexpected call"),{"Q:models"})
        self.assertFalse(r.active())

    def test_failed_call_stops_routine(self):
        r=RoutineRunner()
        seen=[]
        def qc(command,parameters):
            seen.append(command)
            raise RuntimeError("offline")
        r.start({"commands":{"a":{"command":"Q:models","parameters":{}}},"routine":["a","a"]},
                qc,{"Q:models"})
        r.thread.join(1)
        self.assertEqual(r.status["status"],"error")
        self.assertEqual(seen,["Q:models"])

    def test_authority_gate(self):
        b=BackendRegistry()
        b.register("RE:start",lambda:self.fail("Unexpected call"),label="Start")
        with self.assertRaises(PermissionError):
            b.dispatch("RE:start",{},authorize=lambda *_:False)
