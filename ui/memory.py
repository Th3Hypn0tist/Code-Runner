"""Operator memory browser, independent of inference."""
import curses
import curses.textpad
import hashlib
import json

def edit_text(screen,text):
    """Scrollable line editor; preserve content and trailing newlines."""
    lines=text.split("\n")
    row=col=top=left=0
    screen.timeout(-1)
    try:
        while True:
            h,w=screen.getmaxyx()
            if h<6 or w<20: raise ValueError("Terminal too small")
            row=max(0,min(row,len(lines)-1))
            col=max(0,min(col,len(lines[row])))
            top=min(top,row)
            if row>=top+h-3: top=row-h+4
            left=min(left,col)
            if col>=left+w-2: left=col-w+3
            screen.erase()
            screen.addnstr(0,0,"Ctrl-G finish | Ctrl-X cancel | arrows / PgUp / PgDn",w-1)
            for y,line in enumerate(lines[top:top+h-3],1):
                try: screen.addnstr(y,0,line[left:],w-1)
                except curses.error: pass
            screen.addnstr(h-1,0,f"Line {row+1}/{len(lines)}  Column {col+1}",w-1)
            try: screen.move(row-top+1,col-left)
            except curses.error: pass
            screen.refresh()
            k=screen.get_wch()
            if k=="\x07": return "\n".join(lines)
            if k=="\x18": return None
            if k==curses.KEY_UP: row-=1
            elif k==curses.KEY_DOWN: row+=1
            elif k==curses.KEY_PPAGE: row-=h-3
            elif k==curses.KEY_NPAGE: row+=h-3
            elif k==curses.KEY_LEFT:
                if col: col-=1
                elif row: row-=1; col=len(lines[row])
            elif k==curses.KEY_RIGHT:
                if col<len(lines[row]): col+=1
                elif row<len(lines)-1: row+=1; col=0
            elif k==curses.KEY_HOME: col=0
            elif k==curses.KEY_END: col=len(lines[row])
            elif k in ("\n","\r",curses.KEY_ENTER):
                lines[row:row+1]=[lines[row][:col],lines[row][col:]]
                row+=1; col=0
            elif k in ("\b","\x7f",curses.KEY_BACKSPACE):
                if col:
                    lines[row]=lines[row][:col-1]+lines[row][col:]; col-=1
                elif row:
                    col=len(lines[row-1]); lines[row-1:row+1]=[lines[row-1]+lines[row]]; row-=1
            elif k==curses.KEY_DC:
                if col<len(lines[row]): lines[row]=lines[row][:col]+lines[row][col+1:]
                elif row<len(lines)-1: lines[row:row+2]=[lines[row]+lines[row+1]]
            elif isinstance(k,str) and (k.isprintable() or k=="\t"):
                lines[row]=lines[row][:col]+k+lines[row][col:]; col+=len(k)
    finally:
        screen.timeout(200)


class Browser:
    def __init__(self, call, can_write=None):
        self.call=call
        self.can_write=can_write or (lambda symbol: True)
        self.content_offset=0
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
        curses.echo(); screen.timeout(-1)
        try: return screen.getstr(h-1,0,w-2).decode("utf-8")
        finally: curses.noecho(); screen.timeout(200)
    def edit(self,screen,symbol,text):
        if not self.can_write(symbol): raise RuntimeError("Memory locked while runner is active or session-owned")
        value=edit_text(screen,text)
        if value is None: return
        if text.lstrip().startswith(("{","[")) or symbol.lower().endswith(":handover"):
            parsed=json.loads(value)
            if symbol.lower().endswith(":handover"):
                from core.handover import validate
                validate(parsed,symbol.rsplit(":",1)[0]+":task")
        if self.prompt(screen,"Save changes? [y/N]")=="y":
            self.save(symbol,value,expected=text)
    def save(self,symbol,value,expected=None):
        if symbol.lower().endswith(":handover"):
            from core.handover import validate
            validate(json.loads(value),symbol.rsplit(":",1)[0]+":task")
        if not self.can_write(symbol): raise RuntimeError("Memory locked while runner is active or session-owned")
        try:
            existing=self.call("memory_read",{"symbol":symbol})
        except RuntimeError as exc:
            if "NOT_FOUND" not in str(exc): raise
            if expected not in (None,""): raise RuntimeError("Memory disappeared during editing")
            self.call("memory_create",{"symbol":symbol,"text":value})
        else:
            if existing["symbol"]!=symbol: raise RuntimeError("Alias writes forbidden")
            if expected is not None and existing["text"]!=expected: raise RuntimeError("Memory changed during editing")
            digest=hashlib.sha256(existing["text"].encode()).hexdigest()
            self.call("memory_replace",{"symbol":symbol,"text":value,"expected_hash":digest})
        if self.call("memory_read",{"symbol":symbol})["text"]!=value:
            raise RuntimeError("Readback mismatch")
        self.refresh()
    def key(self,screen,k):
        item=self.selected()
        if k==ord("["): self.content_offset=max(0,self.content_offset-10)
        elif k==ord("]"): self.content_offset=min(max(0,len(self.content.splitlines())-1),self.content_offset+10)
        elif k==curses.KEY_UP: self.index=max(0,self.index-1)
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
            self.content_offset=0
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
        for row,line in enumerate(self.content.splitlines()[self.content_offset:self.content_offset+h-6],3):
            screen.addnstr(row,split,line,w-split-1)
        screen.addnstr(h-2,0,"1 New 2 Edit 3 Search 4 Import 5 Export 6 Refresh 7 Info",w-1)
        screen.addnstr(h-1,0,"Arrows browse | Enter read | [ ] scroll text | "+self.message,w-1)
