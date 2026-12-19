#!/usr/bin/env python3
"""Standalone operator TUI; currently F2 memory management."""
import argparse
import curses
from ollama_fs_runner import request_json
from ui.memory import Browser

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--memory",default="http://127.0.0.1:9998/mcp")
    args=parser.parse_args()
    seq=0
    def rpc(method,params,notify=False):
        nonlocal seq
        seq+=1
        req={"jsonrpc":"2.0","method":method,"params":params}
        if not notify: req["id"]=seq
        result=request_json(args.memory,req,10)
        if notify: return
        if result.get("id")!=seq or "error" in result: raise RuntimeError(str(result))
        return result["result"]
    rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"CodeRunner-TUI","version":"2.0.0"}})
    rpc("notifications/initialized",{},True)
    def call(name,arguments):
        import json
        result=rpc("tools/call",{"name":name,"arguments":arguments})
        if result.get("isError"): raise RuntimeError(str(result["content"]))
        return json.loads(result["content"][0]["text"])
    def run(screen):
        screen.keypad(True)
        browser=Browser(call)
        page=1
        while True:
            screen.erase()
            h,w=screen.getmaxyx()
            screen.addnstr(0,0,"Code-Runner 2.0.0 | F1 Overview | F2 Memory | Q Quit",max(0,w-1))
            if page==2: browser.draw(screen)
            elif h>3: screen.addnstr(2,0,"Standalone memory manager. Stop runner before editing session state.",max(0,w-1))
            screen.refresh()
            k=screen.getch()
            if k in (ord("q"),ord("Q")): break
            if k==curses.KEY_F1: page=1
            elif k==curses.KEY_F2: page=2
            elif page==2:
                try: browser.message=""; browser.key(screen,k)
                except Exception as exc: browser.message=str(exc)
    curses.wrapper(run)

if __name__=="__main__": main()
