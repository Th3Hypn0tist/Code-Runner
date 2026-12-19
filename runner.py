#!/usr/bin/env python3
import argparse
from ollama_fs_runner import Runner, configuration
from core.engine import Engine

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--config",default="config/runner.json")
    p.add_argument("--resume",action="store_true")
    p.add_argument("--context",type=int)
    p.add_argument("--predict",type=int)
    p.add_argument("--think")
    a=p.parse_args()
    cfg=configuration(a)
    if not cfg.get("memory_symbol") or not cfg.get("memory_mcp"):
        p.error("Configure memory_symbol and memory_mcp")
    r=Runner(cfg)
    for endpoint in (cfg["mcp"],cfg["memory_mcp"]):
        r.rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"CodeRunner","version":"2.0.0"}},endpoint=endpoint)
        r.rpc("notifications/initialized",notify=True,endpoint=endpoint)
        if endpoint==cfg["mcp"]:
            for t in r.rpc("tools/list",endpoint=endpoint)["tools"]:
                if t["name"] in ("list_files","read_file","search_files","edit_file","write_file"):
                    r.tools.append({"type":"function","function":{"name":t["name"],"description":t["description"],"parameters":t["inputSchema"]}})
    print(Engine(r).run(a.resume))
if __name__=="__main__": main()
