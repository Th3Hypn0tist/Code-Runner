#!/usr/bin/env python3
"""Local Ollama + restricted filesystem MCP coding runner. Python >= 3.9, stdlib only.

1.1.0: external prompts/config, sampling profiles, reproducible sessions,
        safe pending-call resume, tool-loop recovery and basic metrics.
"""
import argparse
import copy
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

VERSION = '1.2.2'
ALLOW = frozenset(('list_files', 'read_file', 'write_file', 'edit_file',
                   'search_files', 'create_directory'))
MEMORY = frozenset(('memory_list','memory_read','memory_write','memory_edit','memory_search'))
MUTATING = frozenset(('write_file', 'edit_file', 'create_directory','memory_write','memory_edit'))
OPTION_KEYS = frozenset((
    'num_ctx', 'num_predict', 'temperature', 'top_k', 'top_p', 'min_p',
    'typical_p', 'repeat_penalty', 'repeat_last_n', 'presence_penalty',
    'frequency_penalty', 'seed', 'mirostat', 'mirostat_eta', 'mirostat_tau',
    'stop', 'num_batch', 'num_gpu', 'num_thread', 'use_mmap', 'use_mlock',
    'low_vram', 'f16_kv', 'penalize_newline', 'tfs_z', 'num_keep'))


def json_text(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(path.name + '.tmp')
    fd = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def request_json(url, payload, timeout):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data, {
        'Content-Type': 'application/json', 'Accept': 'application/json'},
        method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
    return json.loads(body) if body else None


def read_prompt(path):
    path = Path(path)
    if path.suffix.lower() not in ('.md', '.json'):
        raise ValueError(f'Prompt must be .md or .json: {path}')
    content = path.read_text(encoding='utf-8')
    if not content.strip():
        raise ValueError(f'Empty prompt: {path}')
    if path.suffix.lower() == '.json':
        json.loads(content)  # Validate; do not transform text passed to model.
    return content


def load_json(path):
    obj = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(obj, dict):
        raise ValueError(f'Expected JSON object: {path}')
    return obj


def configuration(arguments):
    cfg = load_json(arguments.config)
    # CLI settings are intentionally not silently copied into sampling options.
    for key in ('model', 'ollama', 'mcp', 'system', 'task', 'profile',
                'state', 'log', 'rounds', 'timeout', 'max_result',
                'progress_file', 'context_guard_fraction', 'max_repeat',
                'max_errors', 'auto_compact'):
        value = getattr(arguments, key, None)
        if value is not None:
            cfg[key] = value
    if arguments.context is not None:
        cfg.setdefault('options', {})['num_ctx'] = arguments.context
    if arguments.predict is not None:
        cfg.setdefault('options', {})['num_predict'] = arguments.predict
    if arguments.think is not None:
        cfg['think'] = parse_think(arguments.think)
    cfg.setdefault('model', 'gpt-oss:20b')
    cfg.setdefault('ollama', 'http://127.0.0.1:11434')
    cfg.setdefault('mcp', 'http://127.0.0.1:9999/mcp')
    cfg.setdefault('state', 'sessions/runner_state.json')
    cfg.setdefault('log', 'sessions/runner_debug.jsonl')
    cfg.setdefault('rounds', 200)
    cfg.setdefault('timeout', 900)
    cfg.setdefault('max_result', 48000)
    cfg.setdefault('max_repeat', 3)
    cfg.setdefault('max_errors', 8)
    cfg.setdefault('context_guard_fraction', 0.80)
    cfg.setdefault('auto_compact', False)
    if not cfg.get('system') or not cfg.get('task'):
        raise ValueError('Both system and task prompt paths are required')
    if cfg.get('profile'):
        profile = load_json(cfg['profile'])
        if 'options' not in profile and 'sampling' in profile:
            profile['options'] = profile['sampling']
        model = profile.get('model')
        if model and model != cfg['model']:
            raise ValueError(f'Profile model {model!r} does not match {cfg["model"]!r}')
        p_options = profile.get('options', {})
        p_think = profile.get('think', None)
    else:
        p_options, p_think = {}, None
    if not isinstance(p_options, dict):
        raise ValueError('Profile options must be a JSON object')
    explicit = cfg.get('options') or {}
    if not isinstance(explicit, dict):
        raise ValueError('Configuration options must be a JSON object')
    options = dict(p_options)
    options.update(explicit)  # Explicit config/CLI overrides profile; Ollama otherwise defaults.
    unsupported = sorted(set(options) - OPTION_KEYS)
    if unsupported:
        raise ValueError(f'Unknown Ollama option keys: {unsupported}')
    options.setdefault('num_ctx', 32768)
    if type(options['num_ctx']) is not int or options['num_ctx'] < 24576:
        raise ValueError('Minimum context is 24576')
    cfg['resolved_options'] = options
    if 'think' not in cfg and p_think is not None:
        cfg['think'] = p_think
    if 'think' in cfg:
        cfg['think'] = parse_think(cfg['think'])
    if not (0 < float(cfg['context_guard_fraction']) < 1):
        raise ValueError('context_guard_fraction must be between 0 and 1')
    for name in ('rounds', 'timeout', 'max_result', 'max_repeat', 'max_errors'):
        if type(cfg[name]) is not int or cfg[name] < 1:
            raise ValueError(f'{name} must be a positive integer')
    return cfg


def parse_think(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() in ('true', 'false'):
            return value.lower() == 'true'
        if value.lower() in ('low', 'medium', 'high'):
            return value.lower()
    raise ValueError('think must be boolean or low/medium/high')


class Runner:
    def __init__(self, cfg, resume=False, reset_context=False):
        self.cfg = cfg
        if cfg.get('memory_symbol') and not cfg.get('memory_mcp'):
            raise ValueError('memory_symbol requires memory_mcp')
        self.resume = resume
        self.reset_context = reset_context
        self.state_path = Path(cfg['state'])
        self.log_path = Path(cfg['log'])
        self.seq = 0
        self.task = read_prompt(cfg['task'])
        self.system = read_prompt(cfg['system'])
        self.prompts_hash = hashlib.sha256((self.system + '\0' + self.task).encode()).hexdigest()
        self.settings_hash = hashlib.sha256(json_text({
            'model': cfg['model'], 'options': cfg['resolved_options'],
            'think': cfg.get('think'), 'mcp': cfg['mcp'],
            'memory_mcp': cfg.get('memory_mcp'), 'memory_symbol': cfg.get('memory_symbol'),
            'prompts_hash': self.prompts_hash}).encode()).hexdigest()
        self.messages = [{'role': 'system', 'content': self.system},
                         {'role': 'user', 'content': self.task}]
        self.round = 0
        self.errors = 0
        self.idle = 0
        self.last = None
        self.repeat = 0
        self.pending = []
        self.pending_uncertain = False
        self.stats = Counter()
        self.started_at = time.time()
        self.result_counts = Counter()
        self.instruction_roots = ['MCP#:SM:CodeRunner:Instructions','MCP#:SM:CodeRunner:Lessons']
        if cfg.get('project'):
            self.instruction_roots.append('MCP#:SM:'+cfg['project']+':Instructions')
        self.schemas = {}
        self.tools = []

    def trace(self, kind, data):
        self.log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.log_path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'time': time.time(), 'kind': kind,
                                'data': data}, ensure_ascii=False) + '\n')

    def rpc(self, method, params=None, notify=False, endpoint=None):
        self.seq += 1
        req = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if not notify:
            req['id'] = self.seq
        self.trace('mcp_request', req)
        response = request_json(endpoint or self.cfg['mcp'], req, self.cfg['timeout'])
        self.trace('mcp_response', response)
        if notify:
            return None
        if not isinstance(response, dict) or response.get('id') != self.seq or 'error' in response:
            raise RuntimeError(f'MCP RPC failed: {response}')
        return response['result']

    def memory_call(self, name, args):
        result = self.rpc('tools/call', {'name':name,'arguments':args}, endpoint=self.cfg['memory_mcp'])
        if result.get('isError'):
            raise RuntimeError('Memory operation failed: '+str(result.get('content')))
        return json.loads(result['content'][0]['text'])

    def instruction_context(self):
        sections=[]
        for root in self.instruction_roots:
            offset=0
            while True:
                page=self.memory_call('memory_list',{'symbol':root,'recursive':True,'offset':offset,'limit':100})
                for entry in page['entries']:
                    if entry['has_content']:
                        item=self.memory_call('memory_read',{'symbol':entry['symbol']})
                        if item['symbol']!=entry['symbol']:
                            raise RuntimeError('Instruction alias mismatch')
                        sections.append(item['symbol']+'\n'+item['text'])
                        if sum(len(x) for x in sections)>self.cfg['max_result']:
                            raise RuntimeError('Instruction memory exceeds configured limit')
                offset=page.get('next_offset')
                if offset is None:
                    break
        return '\n\n'.join(sections)

    def setup(self):
        self.rpc('initialize', {'protocolVersion': '2025-06-18',
            'capabilities': {}, 'clientInfo': {'name': 'local-fs-runner', 'version': VERSION}})
        self.rpc('notifications/initialized', notify=True)
        self.schemas = {t['name']: t for t in self.rpc('tools/list')['tools']
                        if t['name'] in ALLOW}
        if set(self.schemas) != ALLOW:
            raise RuntimeError('Expected six restricted filesystem tools')
        if self.cfg.get('memory_mcp'):
            endpoint = self.cfg['memory_mcp']
            self.rpc('initialize', {'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'code-runner','version':VERSION}}, endpoint=endpoint)
            self.rpc('notifications/initialized', notify=True, endpoint=endpoint)
            memory = {t['name']:t for t in self.rpc('tools/list', endpoint=endpoint)['tools'] if t['name'] in MEMORY}
            if set(memory)!=MEMORY:
                raise RuntimeError('Expected five memory tools')
            self.schemas.update(memory)
        self.tools = [{'type': 'function', 'function': {
            'name': t['name'], 'description': t['description'],
            'parameters': t['inputSchema']}} for t in self.schemas.values()]
        if self.resume:
            self.load()
        elif self.state_path.exists():
            raise RuntimeError(f'Session exists: {self.state_path}; use --resume or change state path')
        if not self.resume and self.cfg.get('memory_symbol'):
            symbol=self.cfg['memory_symbol']
            instructions=self.instruction_context()
            self.messages[0]['content'] += '\n\nRead-only operator instructions from symbolic memory:\n'+instructions
            self.messages[0]['content'] += '\nUse symbolic memory at '+symbol+'. Store a concise progress checkpoint at '+symbol+':progress after each concrete change, including completed work, verification, blockers and next steps. Never store secrets. Read only relevant symbols.'
            result=self.rpc('tools/call', {'name':'memory_write','arguments':{'symbol':symbol+':task','text':self.task}},endpoint=self.cfg['memory_mcp'])
            if result.get('isError'):
                raise RuntimeError('Cannot initialize symbolic task memory')
        print('MODEL', self.cfg['model'], 'OPTIONS', json_text(self.cfg['resolved_options']), 'THINK', self.cfg.get('think','model default'), flush=True)
        print('MCP FS', self.cfg['mcp'], 'SM', self.cfg.get('memory_mcp','DISABLED'), 'TOOLS', ', '.join(self.schemas), flush=True)
        self.trace('session_start', {
            'version': VERSION, 'resume': self.resume, 'model': self.cfg['model'],
            'profile': self.cfg.get('profile'), 'options_sent': self.cfg['resolved_options'],
            'think_sent': self.cfg.get('think', '<omitted>'),
            'settings_hash': self.settings_hash})

    def load(self):
        state = load_json(self.state_path)
        if state.get('settings_hash') != self.settings_hash:
            raise RuntimeError('Session model, prompts, MCP or sampling settings changed. '
                               'Use a fresh state path; refusing unsafe resume.')
        self.messages = state['messages']
        self.task = state['task']
        self.round = state['round']
        self.errors = state.get('errors', 0)
        self.idle = state.get('idle', 0)
        self.last = state.get('last')
        self.repeat = state.get('repeat', 0)
        self.pending = state.get('pending', [])
        self.pending_uncertain = state.get('pending_uncertain', False)
        self.stats = Counter(state.get('stats', {}))
        self.started_at = state.get('started_at', time.time())

    def save(self):
        atomic_json(self.state_path, {
            'version': VERSION, 'settings_hash': self.settings_hash,
            'messages': self.messages, 'task': self.task, 'round': self.round,
            'errors': self.errors, 'idle': self.idle, 'last': self.last,
            'repeat': self.repeat, 'pending': self.pending,
            'pending_uncertain': self.pending_uncertain,
            'stats': dict(self.stats), 'started_at': self.started_at})

    @staticmethod
    def signature(call):
        fn = call.get('function') or {}
        args = fn.get('arguments', {})
        if isinstance(args, dict):
            args = dict(args)
            if fn.get('name') in ('list_files', 'search_files') and args.get('path') == '':
                args['path'] = '.'
        return json_text({'name': fn.get('name'), 'arguments': args})

    def one_tool(self, call):
        function = call.get('function') or {}
        name, args = function.get('name', ''), function.get('arguments')
        if name not in self.schemas:
            return name, 'ERROR [permission]: tool not allowed', True
        if not isinstance(args, dict):
            return name, 'ERROR [schema]: arguments must be a structured object, not JSON text', True
        args = copy.deepcopy(args)
        if name in ('list_files', 'search_files') and args.get('path') == '':
            args['path'] = '.'
        if name in ('read_file', 'write_file', 'edit_file', 'create_directory') and args.get('path') == '':
            return name, 'ERROR [path]: path must identify a file/directory, not the workspace root', True
        if name in MEMORY and self.cfg.get('memory_symbol'):
            symbol=args.get('symbol','')
            root=self.cfg['memory_symbol']
            roots=[root] if name in MUTATING else [root]+self.instruction_roots
            if not isinstance(symbol,str) or not any(symbol==r or symbol.startswith(r+':') for r in roots):
                return name, 'ERROR [permission]: symbol outside permitted roots', True
            allowed_keys=set(self.schemas[name]['inputSchema']['properties'])
            if set(args)-allowed_keys:
                return name, 'ERROR [schema]: unexpected memory arguments', True
            if name in ('memory_read','memory_edit'):
                try:
                    current=self.memory_call('memory_read',{'symbol':symbol})
                except RuntimeError as ex:
                    return name,str(ex),True
                if current['symbol']!=symbol:
                    return name,'ERROR [permission]: aliases are not allowed',True
        print(f'  TOOL {name} {args.get("path", "")}', flush=True)
        try:
            response = self.rpc('tools/call', {'name': name, 'arguments': args}, endpoint=self.cfg.get('memory_mcp') if name in MEMORY else None)
        except (OSError, TimeoutError, urllib.error.URLError, RuntimeError) as ex:
            # Never auto-retry a write: server may have applied it before disconnect.
            if name in MUTATING:
                raise RuntimeError(f'Uncertain outcome of {name}: {ex}. '
                                   'Inspect workspace before resume; do not replay blindly.') from ex
            return name, f'ERROR [transport]: {ex}. Check MCP connectivity.', True
        content = '\n'.join(part.get('text', '') for part in response.get('content', [])
                            if part.get('type') == 'text')
        if len(content) > self.cfg['max_result']:
            content = content[:self.cfg['max_result']] + '\n[TRUNCATED; narrow range or query]'
        if response.get('isError'):
            lowered = content.lower()
            kind = ('schema' if 'invalid arguments' in lowered else
                    'path' if 'relative path' in lowered or 'no such file' in lowered else
                    'filesystem')
            return name, f'ERROR [{kind}]: {content}', True
        return name, content, False

    def consume_pending(self):
        if self.pending_uncertain:
            raise RuntimeError('A mutating tool call has uncertain outcome. '
                               'Verify workspace and explicitly resolve pending state before resuming.')
        while self.pending:
            call = self.pending[0]
            try:
                name, result, failed = self.one_tool(call)
            except RuntimeError as ex:
                if 'Uncertain outcome' in str(ex):
                    self.pending_uncertain = True
                    self.save()
                raise
            self.stats['tool_failed' if failed else 'tool_ok'] += 1
            self.stats['tool_' + name] += 1
            self.errors = self.errors + 1 if failed else 0
            if not failed and name in ('list_files','read_file','search_files','memory_list','memory_read','memory_search'):
                signature = hashlib.sha256((name+'\0'+result).encode()).hexdigest()
                self.result_counts[signature] += 1
                if self.result_counts[signature] >= 3:
                    result += '\n[Repeated identical result: use existing evidence and change strategy.]'
            elif not failed and name in MUTATING:
                self.result_counts.clear()
            self.messages.append({'role': 'tool', 'tool_name': name, 'content': result})
            print(f'    {"ERROR" if failed else "OK"} {len(result)} chars', flush=True)
            self.pending.pop(0)
            self.save()
            if failed and self.errors >= self.cfg['max_errors']:
                raise RuntimeError('Too many consecutive tool errors; inspect state/debug log')

    def compact(self):
        if self.cfg.get('memory_symbol'):
            self.compact_memory()
            return
        progress_path = self.cfg.get('progress_file')
        if not progress_path:
            raise RuntimeError('Context reset requires configured progress_file checkpoint')
        r = self.rpc('tools/call', {'name': 'read_file',
                                    'arguments': {'path': progress_path}})
        if r.get('isError'):
            raise RuntimeError('Checkpoint missing or unreadable; refusing lossy context reset')
        progress = '\n'.join(part.get('text', '') for part in r.get('content', [])
                             if part.get('type') == 'text')
        if not progress.strip() or len(progress) > self.cfg['max_result']:
            raise RuntimeError('Checkpoint empty or too large; refusing lossy context reset')
        self.trace('context_reset', {'round': self.round, 'progress': progress})
        self.messages = [{'role': 'system', 'content': self.system},
                         {'role': 'user', 'content': self.task +
                          '\n\nResume using this checkpoint. Verify workspace files before edits:\n' + progress}]
        self.pending = []
        self.pending_uncertain = False
        self.last = None
        self.repeat = self.idle = self.errors = 0
        self.stats['context_resets'] += 1
        self.save()

    def compact_memory(self):
        if self.pending or self.pending_uncertain:
            raise RuntimeError('Cannot compact unfinished calls')
        symbol=self.cfg['memory_symbol']+':progress'
        # Ask the model for a fresh checkpoint, without exposing tools or executing calls.
        payload={'model':self.cfg['model'],'messages':self.messages+[{'role':'user','content':'Produce a concise standalone checkpoint of completed changes, exact paths, verification, blockers and next actions. Do not call tools.'}],'stream':False}
        if self.cfg['resolved_options']:
            payload['options']=self.cfg['resolved_options']
        if 'think' in self.cfg:
            payload['think']=self.cfg['think']
        self.trace('checkpoint_request',payload)
        reply=request_json(self.cfg['ollama'].rstrip('/')+'/api/chat',payload,self.cfg['timeout'])
        self.trace('checkpoint_response',reply)
        msg=reply.get('message',{})
        progress=msg.get('content','')
        if msg.get('tool_calls') or not isinstance(progress,str) or not progress.strip() or len(progress)>self.cfg['max_result']:
            raise RuntimeError('Invalid checkpoint; original context retained')
        endpoint=self.cfg['memory_mcp']
        result=self.rpc('tools/call',{'name':'memory_write','arguments':{'symbol':symbol,'text':progress}},endpoint=endpoint)
        if result.get('isError'):
            raise RuntimeError('Checkpoint write failed; original context retained')
        result=self.rpc('tools/call',{'name':'memory_read','arguments':{'symbol':symbol}},endpoint=endpoint)
        if result.get('isError'):
            raise RuntimeError('Checkpoint read failed; original context retained')
        saved=json.loads(result['content'][0]['text'])['text']
        if saved!=progress:
            raise RuntimeError('Checkpoint verification failed')
        self.messages=[{'role':'system','content':self.messages[0]['content']},{'role':'user','content':self.task+'\n\nResume from model-generated checkpoint; verify files before edits:\n'+saved}]
        self.last=None
        self.repeat=self.idle=self.errors=0
        self.stats['context_resets']+=1
        self.save()

    def metrics(self):
        result = dict(self.stats)
        result['rounds'] = self.round
        result['elapsed_seconds'] = round(time.time() - self.started_at, 2)
        self.trace('metrics', result)
        print('METRICS ' + json_text(result), flush=True)

    def run(self):
        self.setup()
        if self.reset_context:
            if self.pending:
                raise RuntimeError('Cannot reset context with unfinished tool calls')
            self.compact()
        self.save()
        self.consume_pending()  # Resume incomplete tool batch before requesting new inference.
        try:
            for _ in range(self.cfg['rounds']):
                context = self.cfg['resolved_options'].get('num_ctx')
                if context and len(json_text(self.messages).encode('utf-8')) > context * 2:
                    if self.cfg['auto_compact']:
                        self.compact()
                    else:
                        raise RuntimeError('Conservative context guard reached; use --resume --reset-context')
                payload = {'model': self.cfg['model'], 'messages': self.messages,
                           'tools': self.tools, 'stream': False}
                if self.cfg['resolved_options']:
                    payload['options'] = self.cfg['resolved_options']
                if 'think' in self.cfg:
                    payload['think'] = self.cfg['think']
                print(f'ROUND {self.round + 1}', flush=True)
                self.trace('ollama_request', payload)
                start = time.monotonic()
                reply = request_json(self.cfg['ollama'].rstrip('/') + '/api/chat',
                                     payload, self.cfg['timeout'])
                self.stats['ollama_wall_seconds'] += time.monotonic() - start
                self.trace('ollama_response', reply)
                self.round += 1
                for target, key in (('prompt_tokens', 'prompt_eval_count'),
                                    ('generated_tokens', 'eval_count'),
                                    ('prompt_eval_ns', 'prompt_eval_duration'),
                                    ('generation_ns', 'eval_duration'),
                                    ('load_ns', 'load_duration')):
                    value = reply.get(key)
                    if isinstance(value, int) and not isinstance(value, bool):
                        self.stats[target] += value
                self.stats['inference_rounds'] += 1
                msg = reply.get('message')
                if not isinstance(msg, dict):
                    raise RuntimeError('Ollama response has no message object')
                calls = msg.get('tool_calls') or []
                content = msg.get('content') or ''
                print(f'  finish={reply.get("done_reason")} '
                      f'prompt={reply.get("prompt_eval_count")} '
                      f'generated={reply.get("eval_count")} calls={len(calls)}', flush=True)
                if content:
                    print(content, flush=True)
                ns=reply.get('eval_duration',0)
                if ns:
                    print(f'  speed={reply.get("eval_count",0)*1e9/ns:.2f} tok/s | context={reply.get("prompt_eval_count","?")}/{context} | elapsed={time.time()-self.started_at:.1f}s | resets={self.stats["context_resets"]}',flush=True)
                if calls and any(not isinstance(c, dict) or not isinstance(c.get('function'),dict) or c['function'].get('name') not in self.schemas or not isinstance(c['function'].get('arguments'),dict) for c in calls):
                    self.stats['invalid_tool_batches'] += 1
                    self.errors += 1
                    self.messages.append({'role':'user','content':'Invalid structured tool call. Use only these tool names with object arguments: '+', '.join(self.schemas)})
                    self.save()
                    if self.errors >= self.cfg['max_errors']:
                        raise RuntimeError('Too many invalid tool batches')
                    continue
                self.messages.append({k: copy.deepcopy(v) for k, v in msg.items()
                                      if k in ('role', 'content', 'thinking', 'tool_calls')})
                if calls:
                    sig = json_text([self.signature(c) for c in calls])
                    self.repeat = self.repeat + 1 if sig == self.last else 0
                    self.last = sig
                    self.idle = 0
                    if self.repeat >= self.cfg['max_repeat']:
                        self.stats['repeated_batches'] += 1
                        self.messages.extend({'role': 'tool',
                                              'tool_name': (c.get('function') or {}).get('name', ''),
                                              'content': 'ERROR [loop]: repeated identical tool call. '
                                                         'Change strategy or inspect the last result.'}
                                             for c in calls)
                        self.last = None
                        self.repeat = 0
                        self.save()
                        continue
                    self.pending = copy.deepcopy(calls)
                    self.save()  # Preserve outstanding calls before executing tools.
                    self.consume_pending()
                else:
                    self.idle += 1
                    if any(line.strip() in ('TASK_COMPLETE', 'TASK_BLOCKED')
                           for line in content.splitlines()):
                        self.save()
                        print('Model reported completion/blocker; human verification required.')
                        return
                    self.messages.append({'role': 'user', 'content':
                        'Continue using filesystem tools. Perform the next concrete change; '
                        'do not merely describe planned work. Report TASK_BLOCKED only '
                        'when genuinely blocked.'})
                    self.save()
                    if self.idle >= 4:
                        raise RuntimeError('Four replies without tool calls; paused')
                actual = reply.get('prompt_eval_count')
                if context and isinstance(actual, int) and actual >= context * self.cfg['context_guard_fraction']:
                    if self.cfg['auto_compact']:
                        self.compact()
                    else:
                        raise RuntimeError('Context threshold reached; --resume --reset-context')
            print('Round budget reached; use --resume to continue.', flush=True)
        finally:
            self.metrics()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default='config/runner.json')
    for key in ('model', 'ollama', 'mcp', 'system', 'task', 'profile',
                'state', 'log', 'progress_file'):
        parser.add_argument('--' + key.replace('_', '-'), dest=key)
    for key in ('rounds', 'timeout', 'max_result', 'max_repeat', 'max_errors'):
        parser.add_argument('--' + key.replace('_', '-'), type=int, dest=key)
    parser.add_argument('--context', type=int)
    parser.add_argument('--predict', type=int)
    parser.add_argument('--think')
    parser.add_argument('--auto-compact', action='store_true', default=None)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--reset-context', action='store_true')
    args = parser.parse_args(argv)
    if args.reset_context and not args.resume:
        parser.error('--reset-context requires --resume')
    try:
        cfg = configuration(args)
        if args.auto_compact:
            cfg['auto_compact'] = True
        runner = Runner(cfg, resume=args.resume, reset_context=args.reset_context)
        runner.run()
    except KeyboardInterrupt:
        print('INTERRUPTED. Inspect session state before resuming.', file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, urllib.error.URLError, KeyError) as ex:
        print(f'PAUSED: {ex}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
