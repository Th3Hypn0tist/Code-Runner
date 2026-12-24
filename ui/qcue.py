"""Q-Cue: operator shell panel for the running WebEngine service."""
import curses


def panel(server,address,password):
    expose=server.expose

    def dispatch(ref):
        return expose.registry.dispatch(ref,{},authorize=lambda ref,args:True)

    def draw(screen):
        screen.timeout(250)
        try: curses.curs_set(0)
        except curses.error: pass
        notice=""
        closing=False
        while True:
            # The panel and HTTP handlers share one Expose instance.
            with server.state_lock:
                try:
                    design=expose.design()
                    status=expose.routine.status.copy()
                    status["results"]=list(status.get("results",[]))
                    active=expose.routine.active()
                    task_active=expose.sessions.active()
                    task_status=expose.sessions.status
                except (OSError,ValueError,RuntimeError,KeyError) as exc:
                    design={"commands":{},"routine":[]}
                    active=expose.routine.active()
                    task_active=expose.sessions.active()
                    status={}
                    task_status=""
                    notice=str(exc)
            if closing and not active and not task_active: return
            screen.erase()
            h,w=screen.getmaxyx()
            def line(row,value,attr=0):
                if 0<=row<h-1 and w>1:
                    try: screen.addnstr(row,0,str(value).replace("\n"," ").replace("\r"," "),w-1,attr)
                    except curses.error: pass
            line(0,"Q-CUE  |  WebEngine Expose",curses.A_BOLD)
            line(1,address)
            if password:
                line(2,"LAN login: operator / "+password)
                line(3,"Trusted LAN only - unencrypted HTTP")
            else:
                line(2,"Loopback only")
            line(5,"Code-Runner: "+(task_status or "idle"))
            line(6,"Routine: "+status.get("status","idle"))
            line(7,"  #  COMMAND                 STATUS",curses.A_BOLD)
            # During and after a run, show the frozen cue list, not edited bindings.
            steps=status.get("steps")
            if steps is None:
                steps=[{"id":ref,"command":design["commands"].get(ref,{}).get("command","?")} for ref in design["routine"]]
            done=len(status.get("results",[]))
            for i,step in enumerate(steps[:max(0,h-12)]):
                state="WAITING"
                if i<done: state="DONE"
                elif i==done and status.get("status")=="running": state="RUNNING"
                elif i==done and status.get("status")=="error": state="ERROR"
                elif i==done and status.get("status")=="paused": state="PAUSED"
                line(8+i,f"{i+1:3}  {step['command']:<23} {state:<9} {step['id']}")
            line(h-4,status.get("error",""))
            line(h-3,"Waiting for active operation to stop..." if closing else notice)
            line(h-2,"R Run routine  P Pause routine  T Pause task  Q Quit",curses.A_BOLD)
            screen.refresh()
            key=screen.getch()
            if key<0 or closing: continue
            try:
                with server.state_lock:
                    if key in (ord("r"),ord("R")): dispatch("RE:run_routine")
                    elif key in (ord("p"),ord("P")): dispatch("RE:pause_routine")
                    elif key in (ord("t"),ord("T")): dispatch("RE:pause")
                    elif key in (ord("q"),ord("Q")):
                        dispatch("RE:pause_routine")
                        dispatch("RE:pause")
                        closing=True
                    notice=""
            except (ValueError,RuntimeError,OSError) as exc: notice=str(exc)

    curses.wrapper(draw)
