#!/usr/bin/env python3
"""Linux-only, Streamable HTTP MCP. No dependencies. Run under a restricted OS account."""
import os, sys, json, stat, fnmatch
from contextlib import contextmanager

ROOT = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
LIMIT = 2 * 1024 * 1024
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def parts(path):
    if path == '.': return []
    p = path.split('/')
    if any(x in ('', '.', '..', '.git') or '\x00' in x for x in p):
        raise ValueError('Invalid or protected relative path')
    return p

@contextmanager
def directory(p):
    fd = os.dup(ROOT)
    try:
        for name in p:
            new = os.open(name, DIR, dir_fd=fd)
            os.close(fd); fd = new
        yield fd
    finally: os.close(fd)

@contextmanager
def file_fd(path, flags):
    p = parts(path)
    if not p: raise ValueError('File required')
    with directory(p[:-1]) as d:
        fd = os.open(p[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=d)
        try:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
                raise ValueError('Only regular, non-hardlinked files allowed')
            yield fd
        finally: os.close(fd)

def _read_text(path):
    with file_fd(path, os.O_RDONLY) as fd:
        with os.fdopen(os.dup(fd), 'rb') as f: data = f.read(LIMIT+1)
    if len(data)>LIMIT: raise ValueError('File too large')
    return data.decode('utf-8')

def read_file(path, line_start=1, line_end=None):
    text = _read_text(path)
    lines = text.splitlines(keepends=True)
    total = len(lines)
    if line_start < 1 or (line_end is not None and line_end < line_start):
        raise ValueError('Invalid line range: use 1-based inclusive line numbers')
    if line_start > max(1, total):
        raise ValueError(f'line_start exceeds total lines ({total})')
    end = min(total, line_end if line_end is not None else total)
    return f'Path: {path}\nTotal lines: {total}\nReturned lines: {line_start if total else 0}-{end}\n\n' + ''.join(lines[line_start-1:end])

def write_file(path, content):
    data = content.encode('utf-8')
    if len(data)>LIMIT: raise ValueError('Content too large')
    with file_fd(path, os.O_WRONLY | os.O_CREAT) as fd:
        os.ftruncate(fd, 0)
        with os.fdopen(os.dup(fd), 'wb') as f: f.write(data)
    print(json.dumps({'operation':'write','path':path,'bytes':len(data)}), file=sys.stderr, flush=True)
    return {'bytes':len(data)}

def edit_file(path, old_text, new_text):
    text = _read_text(path)
    if not old_text or text.count(old_text)!=1: raise ValueError('old_text must occur exactly once')
    return write_file(path, text.replace(old_text,new_text,1))

def list_files(path='.'):
    with directory(parts(path)) as fd:
        out=[]
        for name in sorted(os.listdir(fd)):
            if name=='.git': continue
            s=os.stat(name,dir_fd=fd,follow_symlinks=False)
            if stat.S_ISDIR(s.st_mode): out.append({'name':name,'type':'directory'})
            elif stat.S_ISREG(s.st_mode) and s.st_nlink==1: out.append({'name':name,'type':'file','bytes':s.st_size})
            if len(out)>=2000: raise ValueError('Too many entries')
        return out

def create_directory(path):
    p=parts(path)
    if not p: raise ValueError('Directory required')
    with directory(p[:-1]) as fd: os.mkdir(p[-1],0o700,dir_fd=fd)
    print(json.dumps({'operation':'mkdir','path':path}),file=sys.stderr,flush=True)
    return 'Created'

def search_files(query, path='.', pattern='*'):
    if not query: raise ValueError('Empty query')
    stack=[path]; hits=[]; scanned=0
    while stack:
        base=stack.pop()
        for item in list_files(base):
            name=item['name']; p=name if base=='.' else base+'/'+name
            if item['type']=='directory': stack.append(p); continue
            if not fnmatch.fnmatch(name,pattern): continue
            scanned+=1
            if scanned>5000: return {'matches':hits,'truncated':True}
            try: content=_read_text(p)
            except (UnicodeError, ValueError, OSError): continue
            for n,line in enumerate(content.splitlines(),1):
                if query in line: hits.append({'path':p,'line':n,'text':line[:500]})
                if len(hits)>=200: return {'matches':hits,'truncated':True}
    return {'matches':hits,'truncated':False}

SPECS={
 'list_files':(list_files,'List immediate directory entries; path is relative to workspace root, use . for root',[],{'path':'.'}),
 'read_file':(read_file,'Read UTF-8 file using a relative workspace path. Optional line_start and line_end are 1-based inclusive integers. Omit both to read entire file.',['path'],{'line_start':1,'line_end':None}),
 'write_file':(write_file,'Create or overwrite UTF-8 file',['path','content'],{}),
 'edit_file':(edit_file,'Replace exactly one literal occurrence',['path','old_text','new_text'],{}),
 'search_files':(search_files,'Search literal text recursively',['query'],{'path':'.','pattern':'*'}),
 'create_directory':(create_directory,'Create one directory',['path'],{})}

def schema(name, spec):
    _,desc,required,optional=spec
    return {'name':name,'description':desc,'inputSchema':{'type':'object','properties':{**{k:{'type':'string'} for k in required},**{k:({'type':'integer','minimum':1,**({'default':v} if v is not None else {})} if k in ('line_start','line_end') else {'type':'string','default':v}) for k,v in optional.items()}},'required':required,'additionalProperties':False}}

def handle(m):
    method=m.get('method'); p=m.get('params',{})
    if method=='initialize':
        version=p.get('protocolVersion')
        return {'protocolVersion':version if version in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'restricted-filesystem','version':'1.2.0'}}
    if method=='ping': return {}
    if method=='tools/list': return {'tools':[schema(k,v) for k,v in SPECS.items()]}
    if method=='tools/call':
        try:
            fn,_,required,optional=SPECS[p['name']]; args=p.get('arguments',{})
            if not isinstance(args,dict) or not set(required)<=args.keys() or not args.keys()<=set(required)|optional.keys() or any((type(v) is not int or v < 1) if k in ('line_start','line_end') else not isinstance(v,str) for k,v in args.items()): raise ValueError(f'Invalid arguments for {p["name"]}; expected schema: {json.dumps(schema(p["name"], SPECS[p["name"]])["inputSchema"])}')
            print(json.dumps({'tool':p['name'],'argument_keys':list(args),'path':args.get('path')}),file=sys.stderr,flush=True)
            result=fn(**args)
            return {'content':[{'type':'text','text':result if isinstance(result,str) else json.dumps(result,ensure_ascii=False)}]}
        except Exception as e: return {'isError':True,'content':[{'type':'text','text':str(e)}]}
    raise NotImplementedError(method)

from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = int(sys.argv[2]) if len(sys.argv)>2 else 8765
HOST = f'127.0.0.1:{PORT}'

class MCPHandler(BaseHTTPRequestHandler):
    def reply(self, status, data=None):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8') if data is not None else b''
        self.send_response(status)
        if data is not None: self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        if body: self.wfile.write(body)

    def check(self):
        if self.headers.get('Host') not in (HOST, f'localhost:{PORT}') or self.headers.get('Origin') not in (None, f'http://{HOST}', f'http://localhost:{PORT}'):
            self.reply(403); return False
        if self.path != '/mcp': self.reply(404); return False
        return True

    def do_GET(self):
        if self.check(): self.reply(405)

    def do_DELETE(self):
        if self.check(): self.reply(405)

    def do_POST(self):
        if not self.check(): return
        if self.headers.get_content_type() != 'application/json': self.reply(415); return
        try:
            n = int(self.headers.get('Content-Length','0'))
            if not 0 < n <= 16*1024*1024: self.reply(413); return
            m = json.loads(self.rfile.read(n))
        except (ValueError, UnicodeError):
            self.reply(400, {'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}); return
        if not isinstance(m,dict) or m.get('jsonrpc')!='2.0' or not isinstance(m.get('method'),str):
            self.reply(400, {'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}); return
        if 'id' not in m: self.reply(202); return
        response={'jsonrpc':'2.0','id':m['id']}
        try: response['result']=handle(m)
        except NotImplementedError: response['error']={'code':-32601,'message':'Method not found'}
        except Exception: response['error']={'code':-32602,'message':'Invalid request parameters'}
        self.reply(200,response)

if __name__ == '__main__':
    print(f'MCP listening on http://{HOST}/mcp',file=sys.stderr,flush=True)
    HTTPServer(('127.0.0.1',PORT),MCPHandler).serve_forever()
