import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ollama_fs_runner as mod


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'system.md').write_text('You are a bot', encoding='utf-8')
        (self.root / 'task.json').write_text('{"task":"create test"}', encoding='utf-8')
        self.cfg = {
            'model': 'mock:1', 'ollama': 'http://127.0.0.1:11434',
            'mcp': 'http://127.0.0.1:9999/mcp',
            'system': str(self.root / 'system.md'),
            'task': str(self.root / 'task.json'),
            'state': str(self.root / 'state.json'),
            'log': str(self.root / 'debug.jsonl'),
            'rounds': 5, 'timeout': 10, 'max_result': 48000,
            'max_repeat': 3, 'max_errors': 8, 'context_guard_fraction': 0.8,
            'resolved_options': {}, 'auto_compact': False
        }

    def test_prompts(self):
        self.assertEqual(mod.read_prompt(self.root / 'task.json'), '{"task":"create test"}')
        (self.root / 'bad.json').write_text('{invalid')
        with self.assertRaises(json.JSONDecodeError):
            mod.read_prompt(self.root / 'bad.json')
        with self.assertRaises(ValueError):
            mod.read_prompt(self.root / 'system.txt')

    def test_native_sampling_default_and_write(self):
        runner = mod.Runner(self.cfg)
        calls = []
        def mock_post(url, payload, timeout):
            calls.append((url, payload))
            if url.endswith('/api/chat'):
                count = len([1 for u, _ in calls if u.endswith('/api/chat')])
                if count == 1:
                    return {'message': {'role':'assistant', 'content':'', 'tool_calls':[
                        {'function': {'name':'write_file', 'arguments': {'path':'hello.md', 'content':'hello'}}}]},
                        'done_reason':'stop', 'prompt_eval_count':30, 'eval_count':12}
                return {'message':{'role':'assistant','content':'Done\nTASK_COMPLETE'},
                        'done_reason':'stop', 'prompt_eval_count':40, 'eval_count':15}
            if payload['method']=='initialize':
                return {'id':payload['id'],'result':{'capabilities':{}}}
            if payload['method']=='tools/list':
                return {'id':payload['id'],'result':{'tools':[
                    {'name':n, 'description':n, 'inputSchema':{'type':'object'}} for n in mod.ALLOW]}}
            if payload['method']=='tools/call':
                return {'id':payload['id'],'result':{'content':[{'type':'text','text':'OK'}]}}
            return {}
        with patch.object(mod, 'request_json', side_effect=mock_post):
            runner.run()
        ollama_calls = [p for u,p in calls if u.endswith('/api/chat')]
        self.assertEqual(len(ollama_calls),2)
        self.assertNotIn('options', ollama_calls[0])
        self.assertNotIn('think', ollama_calls[0])
        self.assertEqual(runner.stats['tool_write_file'],1)
        self.assertEqual(runner.stats['generated_tokens'],27)
        self.assertFalse(runner.pending)
        self.assertTrue(Path(self.cfg['state']).exists())

    def test_normalize_empty_path_and_signature(self):
        call1={'id':'aa','function':{'name':'list_files','arguments':{'path':''}}}
        call2={'id':'bb','function':{'name':'list_files','arguments':{'path':'.'}}}
        self.assertEqual(mod.Runner.signature(call1),mod.Runner.signature(call2))
        runner=mod.Runner(self.cfg)
        runner.schemas={"list_files":{}}
        received=[]
        def rpc(method, params=None, notify=False, endpoint=None):
            received.append(params)
            return {'content':[{'type':'text','text':'[]'}]}
        runner.rpc=rpc
        self.assertFalse(runner.one_tool(call1)[2])
        self.assertEqual(received[0]['arguments']['path'],'.')

    def test_resume_rejects_modified_prompts(self):
        runner=mod.Runner(self.cfg)
        runner.save()
        (self.root / 'task.json').write_text('{"task":"changed"}')
        resumed=mod.Runner(self.cfg, resume=True)
        with self.assertRaisesRegex(RuntimeError,'changed'):
            resumed.load()

    def test_write_transport_error_requires_manual_resolution(self):
        runner=mod.Runner(self.cfg)
        runner.schemas={"write_file":{}}
        runner.pending=[{'function':{'name':'write_file','arguments':{'path':'x','content':'a'}}}]
        def boom(*args, **kwargs):
            raise ConnectionResetError('connection lost')
        runner.rpc=boom
        with self.assertRaisesRegex(RuntimeError,'Uncertain outcome'):
            runner.consume_pending()
        self.assertTrue(runner.pending_uncertain)
        restored=mod.Runner(self.cfg,resume=True)
        restored.load()
        self.assertTrue(restored.pending_uncertain)
        with self.assertRaisesRegex(RuntimeError,'uncertain outcome'):
            restored.consume_pending()


if __name__ == '__main__':
    unittest.main()
