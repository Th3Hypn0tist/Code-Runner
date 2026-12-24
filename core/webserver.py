"""HTTP transport for the WebEngine Expose adapter."""
import argparse
import base64
import ipaddress
import json
import re
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from ollama_fs_runner import load_json
from core.expose import Expose, ROOT

class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args):
        if not self.server.panel:
            super().log_message(fmt,*args)

    def reply(self,status,data,mime="application/json; charset=utf-8"):
        if isinstance(data,dict): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        address=self.connection.getsockname()[0]
        hosts={f"{address}:{self.server.server_port}"}
        if ipaddress.ip_address(address).is_loopback:
            hosts.add(f"localhost:{self.server.server_port}")
        return self.headers.get("Host") in hosts

    def authorized(self):
        if not self.valid_host():
            self.reply(403,{"error":"Access via the server IP address"})
            return False
        expected=self.server.operator_auth
        if expected and not secrets.compare_digest(
                self.headers.get("Authorization","").encode(),expected):
            self.send_response(401)
            self.send_header("WWW-Authenticate",'Basic realm="Code-Runner"')
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length","0")
            self.end_headers()
            return False
        return True

    def do_GET(self):
        if not self.authorized(): return
        static={"/":("index.html","text/html"),"/web/boot.js":("boot.js","text/javascript"),
                "/web/style.css":("style.css","text/css"),"/web/editors.js":("editors.js","text/javascript"),"/app/re/renderers/workspace.js":("workspace.js","text/javascript")}
        if self.path in static:
            name,mime=static[self.path]
            data=(ROOT/"web"/name).read_bytes()
            if self.path=="/": data=data.replace(b"__TOKEN__",self.server.token.encode())
            return self.reply(200,data,mime+"; charset=utf-8")
        prefix="/lib/webengine/"
        if self.path.startswith(prefix):
            rel=self.path[len(prefix):]
            if rel=="webengine.js" or re.fullmatch(r"core/[A-Za-z0-9_-]+\.js",rel):
                root=self.server.webengine
                path=(root/rel).resolve()
                if path.is_relative_to(root) and path.is_file():
                    return self.reply(200,path.read_bytes(),"text/javascript; charset=utf-8")
        self.reply(404,{"error":"Not found"})

    def do_POST(self):
        if not self.authorized(): return
        if self.headers.get("Origin") not in (None,"http://"+self.headers.get("Host","")) or not secrets.compare_digest(self.headers.get("X-Expose-Token",""),self.server.token):
            return self.reply(403,{"error":"Local operator boundary"})
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            return self.reply(415,{"error":"JSON required"})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=524288: raise ValueError("Invalid body length")
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict): raise ValueError("Object required")
            if self.path=="/api/project":
                with self.server.state_lock:
                    result=self.server.expose.project(body["symbol"],body.get("context",{}))
            elif self.path=="/api/action":
                # Standalone local operator boundary, not a substitute for AccessCore.
                with self.server.state_lock:
                    result=self.server.expose.registry.dispatch(body["action"],body.get("parameters",{}),authorize=lambda ref,args:True)
            else: return self.reply(404,{"error":"Not found"})
            self.reply(200,{"result":result} if self.path=="/api/action" else result)
        except (ValueError,TypeError,KeyError,RuntimeError,OSError) as exc:
            self.reply(400,{"error":str(exc)})


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default="config/runner.json")
    parser.add_argument("--webengine",type=Path,default=ROOT.parent/"WebEngine")
    parser.add_argument("--host",type=ipaddress.IPv4Address,default=ipaddress.IPv4Address("127.0.0.1"))
    parser.add_argument("--port",type=int,default=8885)
    parser.add_argument("--headless",action="store_true",help="Disable Q-Cue terminal panel")
    args=parser.parse_args()
    base=load_json(Path(args.config))
    webengine=args.webengine.resolve()
    if not (webengine/"webengine.js").is_file(): parser.error("Provide local WebEngine checkout with --webengine")
    expose=Expose(base,base.get("memory_mcp") or "http://127.0.0.1:9998/mcp")
    with HTTPServer((str(args.host),args.port),Handler) as server:
        server.expose=expose
        server.webengine=webengine
        server.token=secrets.token_urlsafe(32)
        server.state_lock=threading.RLock()
        server.panel=not args.headless and sys.stdin.isatty() and sys.stdout.isatty()
        server.operator_auth=None
        password=None
        if not args.host.is_loopback:
            password=secrets.token_urlsafe(24)
            server.operator_auth=b"Basic "+base64.b64encode(("operator:"+password).encode())
        address=f"http://{args.host}:{server.server_port}"
        try:
            if server.panel:
                from ui.qcue import panel
                worker=threading.Thread(target=server.serve_forever,daemon=True)
                worker.start()
                try:
                    panel(server,address,password)
                finally:
                    server.shutdown()
                    worker.join()
            else:
                print(f"WebEngine Expose: {address}",flush=True)
                if password:
                    print("LAN login: operator / "+password,flush=True)
                    print("Trusted LAN only: HTTP is not encrypted. No AccessCore.",flush=True)
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            expose.pause()
            expose.pause_routine()
