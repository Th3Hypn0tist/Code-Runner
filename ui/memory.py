"""Operator memory browser, independent of inference."""
import curses
import curses.textpad
import json

class Browser:
    def __init__(self, call):
        self.call=call
        self.root="MCP#:SM:"
        self.offset=0
        self.index=0
        self.entries=[]
        self.next_offset=None
        self.message=""
        self.content=""
        self.refresh()
    def refresh(self):
        page=self.call("memory_list",{"symbol":self.root,"offset":self.offset,"limit":100})
        self.entries=page["entries"]
        self.next_offset=page["next_offset"]
        self.index=min(self.index,max(0,len(self.entries)-1))
    def selected(self):
        return self.entries[self.index] if self.entries else None
    def prompt(self,screen,label):
        h,w=screen.getmaxyx()
        screen.move(h-2,0); screen.clrtoeol()
        screen.addnstr(h-2,0,label,w-1)
        curses.echo()
        try: return screen.getstr(h-1,0,w-2).decode("utf-8")
        finally: curses.noecho()
    def edit(self,screen,symbol,text):
        h,w=screen.getmaxyx()
        if h<10 or w<40: raise ValueError("Terminal too small")
        if len(text.splitlines())>h-5 or any(len(line)>=w-3 for line in text.splitlines()):
            raise ValueError("Content exceeds current editor viewport; use import")
        screen.clear()
        screen.addnstr(0,0,"Ctrl-G finish; confirm before saving",w-1)
        win=curses.newwin(h-4,w-2,2,1)
        for i,line in enumerate(text.splitlines()): win.addstr(i,0,line)
        value=curses.textpad.Textbox(win,insert_mode=True).edit().rstrip()
        if text.lstrip().startswith(("{","[")) or symbol.lower().endswith(":handover"):
            parsed=json.loads(value)
            if symbol.lower().endswith(":handover"):
                from core.handover import validate
                validate(parsed,symbol.rsplit(":",1)[0]+":task")
        if self.prompt(screen,"Save changes? [y/N]")=="y":
            self.save(symbol,value)
    def save(self,symbol,value):
        if symbol.lower().endswith(":handover"):
            from core.handover import validate
            validate(json.loads(value),symbol.rsplit(":",1)[0]+":task")
        self.call("memory_write",{"symbol":symbol,"text":value})
        if self.call("memory_read",{"symbol":symbol})["text"]!=value:
            raise RuntimeError("Readback mismatch")
        self.refresh()
    def key(self,screen,k):
        item=self.selected()
        if k==curses.KEY_UP: self.index=max(0,self.index-1)
        elif k==curses.KEY_DOWN: self.index=min(max(0,len(self.entries)-1),self.index+1)
        elif k==curses.KEY_LEFT:
            if self.root!="MCP#:SM:":
                self.root=self.root.rsplit(":",1)[0]
                if self.root=="MCP#:SM": self.root+=":"
                self.offset=self.index=0; self.refresh()
        elif k==curses.KEY_RIGHT and item and item["has_children"]:
            self.root=item["symbol"]; self.offset=self.index=0; self.refresh()
        elif k==curses.KEY_NPAGE and self.next_offset is not None:
            self.offset=self.next_offset; self.index=0; self.refresh()
        elif k==curses.KEY_PPAGE:
            self.offset=max(0,self.offset-100); self.index=0; self.refresh()
        elif k in (10,13) and item and item["has_content"]:
            self.content=self.call("memory_read",{"symbol":item["symbol"]})["text"]
        elif k==ord("1"):
            name=self.prompt(screen,"New child symbol:")
            if name and ":" not in name:
                self.edit(screen,self.root.rstrip(":")+":"+name,"")
        elif k==ord("2") and item and item["has_content"]:
            self.edit(screen,item["symbol"],self.call("memory_read",{"symbol":item["symbol"]})["text"])
        elif k==ord("3"):
            query=self.prompt(screen,"Search:")
            if query:
                result=self.call("memory_search",{"symbol":self.root,"query":query,"limit":100})
                self.content="\n".join(result["entries"])
        elif k==ord("4"):
            from pathlib import Path
            name=self.prompt(screen,"Child symbol:")
            if name and ":" not in name:
                path=Path(self.prompt(screen,"Import file:"))
                value=path.read_text(encoding="utf-8")
                if path.suffix==".json": json.loads(value)
                if self.prompt(screen,"Import/overwrite? [y/N]")=="y": self.save(self.root.rstrip(":")+":"+name,value)
        elif k==ord("5") and item and item["has_content"]:
            from pathlib import Path
            path=Path(self.prompt(screen,"Export new file:"))
            with path.open("x",encoding="utf-8") as f: f.write(self.call("memory_read",{"symbol":item["symbol"]})["text"])
        elif k==ord("6"): self.refresh()
        elif k==ord("7") and item and item["has_content"]:
            data=self.call("memory_read",{"symbol":item["symbol"]})
            self.content=json.dumps({"symbol":data["symbol"],"hash":data["hash"],"bytes":len(data["text"].encode())},indent=2)
    def draw(self,screen):
        h,w=screen.getmaxyx(); split=w//2
        if h<8 or w<40: return
        screen.addnstr(2,0,self.root,w-1)
        start=max(0,self.index-(h-6)+1)
        for row,item in enumerate(self.entries[start:start+h-6],3):
            screen.addnstr(row,0,("+" if item["has_children"] else " ")+item["name"],split-1,curses.A_REVERSE if row-3+start==self.index else 0)
        for row,line in enumerate(self.content.splitlines()[:h-6],3):
            screen.addnstr(row,split,line,w-split-1)
        screen.addnstr(h-2,0,"1 New 2 Edit 3 Search 4 Import 5 Export 6 Refresh 7 Info",w-1)
        screen.addnstr(h-1,0,"Arrows browse | Enter read | PgUp/PgDn pages | "+self.message,w-1)
