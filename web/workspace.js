import {projectDwhSymbol,loadActionDeclaration,executeAction} from "/lib/webengine/webengine.js";
const esc=(v)=>String(v??"");
export async function mount(target,projection,{dwh,execute}){
  target.innerHTML=`
    <div class="workbench">
      <aside class="sidebar"><div class="brand"><span class="mark">Q</span><div><strong>AI Workspace</strong><small>Local runtime</small></div></div>
        <div class="nav"><button data-tab="code" class="selected">Code runner</button><button data-tab="routine">Routines</button><button data-tab="commands">Commands</button><button data-tab="settings">Models & settings</button></div>
        <div class="section-title">Tasks <button id="new" title="New task">+</button></div><div id="tasks"></div>
        <div class="side-footer">WebEngine · Expose</div></aside>
      <main class="center">
        <header class="topbar"><div><strong id="heading">Code runner</strong><small id="status">Connecting</small></div><span class="pill" id="active">Idle</span></header>
        <div id="error" role="alert"></div>
        <section id="code" class="panel"><div class="toolbar"><button id="start" class="primary">Start</button><button id="resume">Resume</button><button id="pause">Pause</button></div>
          <div class="card"><h2>Task</h2><pre id="task">Select or create a task.</pre><div id="required" class="muted"></div></div>
          <div class="card"><h2>Live inference</h2><pre id="thinking">No inference yet.</pre></div>
          <div class="card"><h2>Runner output</h2><pre id="logs"></pre></div></section>
        <section id="routine" class="panel" hidden><div class="toolbar"><button id="routine-run" class="primary">Run list</button><button id="routine-pause">Pause</button><button id="routine-save">Save</button></div>
          <div class="card"><h2>Routine bindings</h2><p class="muted">Commands run in order via qc → Q. Add an existing command; reorder or remove bindings.</p><div id="bindings"></div><div class="row"><select id="binding-select"></select><button id="binding-add">Add binding</button></div></div>
          <div class="card"><h2>Routine output</h2><pre id="routine-output">Idle</pre></div></section>
        <section id="commands" class="panel" hidden><div class="toolbar"><button id="command-add" class="primary">Add command</button><button id="command-save">Save</button></div>
          <div class="card"><h2>Command definitions</h2><p class="muted">Set the command reference and JSON parameters independently from routines. Only registered Q commands can execute.</p><div id="command-list"></div></div></section>
        <section id="settings" class="panel" hidden><div class="card"><h2>Model</h2><div class="row"><input id="model" placeholder="Ollama model tag" list="models"><datalist id="models"></datalist><button id="models-refresh">Refresh</button></div><label>Think<select id="think"><option value="">Model default</option><option>true</option><option>false</option><option>low</option><option>medium</option><option>high</option></select></label><label>Options (JSON)<textarea id="options" rows="12"></textarea></label><div class="muted" id="option-help"></div><button id="settings-save" class="primary">Save settings</button></div></section>
      </main>
      <aside class="inspector"><h2>Monitor</h2><div class="metricgrid"><div><small>Cycle</small><strong id="cycle">—</strong></div><div><small>Tokens/s</small><strong id="speed">—</strong></div><div><small>Context</small><strong id="ctx">—</strong></div><div><small>Runtime</small><strong id="runtime">—</strong></div></div>
        <div class="card"><h2>Tools <span id="tool-count" class="muted"></span></h2><div id="tools" class="list"></div></div>
        <div class="card"><h2>Verified files</h2><div id="files" class="list"></div></div>
        <div class="card"><h2>Pending / blockers</h2><div id="pending" class="list"></div></div>
      </aside>
    </div>
    <dialog id="new-dialog"><form id="new-form"><h2>New task</h2><label>Title<input id="title" required maxlength="200"></label><label>Task<textarea id="task-input" rows="8" required></textarea></label><label>Required files (comma-separated)<input id="required-input"></label><label>Related symbols (comma-separated)<input id="related-input"></label><div class="toolbar"><button type="button" id="cancel">Cancel</button><button class="primary" type="submit">Create</button></div></form></dialog>`;
  const $=id=>target.querySelector("#"+id);
  const text=(id,value)=>{$(id).textContent=esc(value)};
  const read=async symbol=>(await projectDwhSymbol(dwh,symbol)).data;
  const actions=new Map();
  async function act(ref,parameters={}){
    if(!actions.has(ref)){const [domain,id]=ref.split(":");actions.set(ref,await loadActionDeclaration({dwh,domain,id}));}
    return executeAction(actions.get(ref),execute,{context:parameters});
  }
  let stopped=false, busy=false, state={}, selected=null, design=await read(projection.design), tab="code", dirty=false;
  const error=e=>text("error",e?String(e.message||e):"");
  async function safe(fn){if(busy)return;busy=true;error("");try{await fn();await refresh()}catch(e){error(e)}finally{busy=false}}
  const click=(id,fn)=>$(id).addEventListener("click",()=>safe(fn));
  const split=value=>value.split(",").map(x=>x.trim()).filter(Boolean);
  function node(tag,content,cls){const n=document.createElement(tag);if(content!=null)n.textContent=content;if(cls)n.className=cls;return n}
  function items(id,values){const parent=$(id);parent.replaceChildren();for(const x of values)parent.append(node("div",x,"item"));if(!values.length)parent.append(node("div","None","muted"))}
  function showTab(next){tab=next;for(const x of ["code","routine","commands","settings"]){$(x).hidden=x!==next;target.querySelector('[data-tab="'+x+'"]').classList.toggle("selected",x===next)}text("heading",{code:"Code runner",routine:"Routine editor",commands:"Command catalog",settings:"Models & settings"}[next])}
  for(const button of target.querySelectorAll("[data-tab]"))button.onclick=()=>showTab(button.dataset.tab);
  function renderBindings(){
    const parent=$("bindings");parent.replaceChildren();
    design.routine.forEach((id,index)=>{const row=node("div",null,"binding");row.append(node("span",id),node("code",design.commands[id]?.command||"Unbound"));
      for(const [label,fn] of [["↑",()=>{if(index>0)[design.routine[index-1],design.routine[index]]=[id,design.routine[index-1]]}],["↓",()=>{if(index<design.routine.length-1)[design.routine[index+1],design.routine[index]]=[id,design.routine[index+1]]}],["×",()=>design.routine.splice(index,1)]]){
        const b=node("button",label);b.onclick=()=>{fn();dirty=true;renderBindings()};row.append(b);
      }parent.append(row);
    });
    const picker=$("binding-select");picker.replaceChildren();for(const id of Object.keys(design.commands)){const option=node("option",id+" · "+design.commands[id].command);option.value=id;picker.append(option)}
  }
  function renderCommands(){
    const parent=$("command-list");parent.replaceChildren();
    for(const [id,record] of Object.entries(design.commands)){
      const row=node("div",null,"command");const title=node("div",id,"command-id");const remove=node("button","Remove");remove.onclick=()=>{if(design.routine.includes(id)){error("Remove routine bindings first");return}delete design.commands[id];dirty=true;renderCommands();renderBindings()};title.append(remove);row.append(title);
      const ref=node("input");ref.value=record.command;ref.setAttribute("aria-label","Command reference");
      const params=node("textarea");params.rows=4;params.value=record.raw??JSON.stringify(record.parameters,null,2);params.setAttribute("aria-label","JSON parameters");
      ref.oninput=()=>{record.command=ref.value;dirty=true;renderBindings()};
      params.oninput=()=>{record.raw=params.value;dirty=true};row.append(ref,params);parent.append(row)
    }
  }
  async function saveDesign(){const commands={};for(const [id,r] of Object.entries(design.commands)){const params=r.raw===undefined?r.parameters:JSON.parse(r.raw);commands[id]={command:r.command,parameters:params}}design=await act("RE:save_design",{commands,routine:design.routine});dirty=false;renderCommands();renderBindings()}
  $("binding-add").onclick=()=>{if($("binding-select").value){design.routine.push($("binding-select").value);dirty=true;renderBindings()}};
  $("command-add").onclick=()=>{let id="command-"+Date.now();design.commands[id]={command:"Q:infer",parameters:{messages:[{role:"user",content:""}]}};dirty=true;renderCommands();renderBindings()};
  click("command-save",saveDesign);click("routine-save",saveDesign);click("routine-run",async()=>{if(dirty)await saveDesign();await act("RE:run_routine")});click("routine-pause",()=>act("RE:pause_routine"));
  $("new").onclick=()=>$("new-dialog").showModal();$("cancel").onclick=()=>$("new-dialog").close();
  $("new-form").onsubmit=e=>{e.preventDefault();safe(async()=>{await act("RE:create",{title:$("title").value,task:$("task-input").value,required_files:split($("required-input").value),related_symbols:split($("related-input").value)});$("new-dialog").close();e.target.reset();showTab("code")})};
  click("start",()=>act("RE:start"));click("resume",()=>act("RE:resume"));click("pause",()=>act("RE:pause"));
  click("models-refresh",async()=>{const r=await act("Q:models");$("models").replaceChildren();for(const m of r.models){const o=node("option");o.value=m;$("models").append(o)}});
  click("settings-save",()=>act("Q:configure",{model:$("model").value,options:JSON.parse($("options").value),think:$("think").value}));
  renderCommands();renderBindings();
  const cap=await read("#Q:CAPABILITIES");text("option-help","Supported option keys: "+cap.options.join(", "));
  async function refresh(){
    if(stopped)return;
    const s=await read(projection.state);if(stopped)return;state=s;
    const m=s.metrics||{};
    text("status",s.status||m.task_status||"Select a task");text("active",s.active?"Running":m.task_status||"Idle");$("active").classList.toggle("live",s.active);
    const taskbox=$("tasks");taskbox.replaceChildren();for(const t of s.tasks){const b=node("button",t.title,t.id===s.selected?"task selected":"task");b.disabled=s.active;b.onclick=()=>safe(async()=>{await act("RE:select",{id:t.id});showTab("code")});taskbox.append(b)}
    text("task",s.task||"Select or create a task.");text("required",s.required_files.length?"Required: "+s.required_files.join(", "):"");
    text("thinking",m.reasoning||m.current_action||"No inference yet.");text("logs",(s.logs||[]).join("\n"));
    text("cycle",m.cycle??"—");text("speed",m.generation_tok_s??"—");text("ctx",m.context_usage==null?"—":Math.round(m.context_usage*100)+"%");text("runtime",m.runtime==null?"—":m.runtime+"s");
    text("tool-count",m.tool_calls??"");items("tools",[...(m.tools||[])].reverse().map(t=>t.status+" · "+t.name+" "+(t.path||"")));items("files",m.modified_files||[]);items("pending",[...(m.pending||[]),...(m.blockers||[])]);
    $("start").disabled=!s.selected||s.active;$("resume").disabled=!s.selected||s.active;$("pause").disabled=!s.active;
    if(selected!==s.selected||selected===null){$("model").value=s.model;$("options").value=JSON.stringify(s.options,null,2);$("think").value=String(s.think??"");selected=s.selected}
    if(tab==="routine"){const r=await read("#RE:ROUTINE_STATUS");text("routine-output",r.status+(r.current?" · "+r.current:"")+(r.error?"\n"+r.error:"")+"\n"+(r.results||[]).map(x=>x.id+"\n"+x.result).join("\n\n"))}
  }
  await refresh();
  let polling=false;const timer=setInterval(async()=>{if(polling||busy||stopped)return;polling=true;try{await refresh()}catch(e){error(e)}finally{polling=false}},1200);
  return {state:"ready",destroy(){stopped=true;clearInterval(timer)}};
}
