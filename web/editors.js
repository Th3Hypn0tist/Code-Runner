export async function mountEditors(target,{read,act,safe,showTab}){
  const $=id=>target.querySelector("#"+id);
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n};
  const button=(label,fn)=>{const b=el("button",label);b.onclick=()=>safe(fn);return b};
  const field=(parent,label,value,rows=0)=>{const l=el("label",label),n=el(rows?"textarea":"input");if(rows)n.rows=rows;n.value=value??"";l.append(n);parent.append(l);return n};
  const select=(parent,label,options,value,empty=false)=>{const l=el("label",label),n=el("select");if(empty){const o=el("option","None");o.value="";n.append(o)}for(const x of options){const o=el("option",x);o.value=x;n.append(o)}n.value=value||"";l.append(n);parent.append(l);return n};
  const json=(x)=>JSON.stringify(x,null,2);
  let cat=await read("#RE:CATALOG"),selected=(await read("#RE:SELECTED_ROUTINE")).symbol,chat=null;
  const panels={TOOLS:"commands",MCP:"mcp",ROLES:"roles",ROUTINES:"routine",CHATTYPES:"chattypes"};
  const current={ROUTINES:selected};
  const defaults={TOOLS:{description:"",implementation:{type:"q",command:"Q:models"},arguments:{type:"object",properties:{},required:[],additionalProperties:false}},MCP:{endpoint:"http://127.0.0.1:9999/mcp",tools:[],timeout:60},ROLES:{text:""},ROUTINES:{master_role:"",steps:[]},CHATTYPES:{routine:selected,output:"text"}};
  const clone=x=>JSON.parse(JSON.stringify(x));
  async function reload(){cat=await read("#RE:CATALOG")}
  function edit(domain,draft=null){
    const box=$(panels[domain]+"-editor");box.replaceChildren();
    const names=Object.keys(cat[domain]);
    let symbol=draft?null:(current[domain]||names[0]),record=clone(draft||cat[domain][symbol]||defaults[domain]);
    const toolbar=el("div",null,"toolbar");box.append(toolbar);
    const picker=el("select");for(const s of names){const o=el("option",s);o.value=s;picker.append(o)}if(symbol)picker.value=symbol;else picker.selectedIndex=-1;
    picker.onchange=()=>safe(async()=>{current[domain]=picker.value;if(domain==="ROUTINES"){selected=picker.value;await act("RE:select_routine",{symbol:selected})}edit(domain)});
    toolbar.append(picker,button("New",()=>edit(domain,defaults[domain])));
    const name=field(box,"Symbol",symbol||"#"+domain+":");
    const body=el("div",null,"card");box.append(body);
    let extract;
    if(domain==="TOOLS"){
      const description=field(body,"Description",record.description,3);
      const implementation=field(body,"Implementation (JSON)",json(record.implementation),5);
      const args=field(body,"Arguments / tool calling schema (JSON)",json(record.arguments),12);
      const returns=field(body,"Return definition (optional JSON)",record.returns===undefined?"":json(record.returns),3);
      extract=()=>({description:description.value,implementation:JSON.parse(implementation.value),arguments:JSON.parse(args.value),...(returns.value.trim()?{returns:JSON.parse(returns.value)}:{})});
    }else if(domain==="ROLES"){
      const text=field(body,"Role instructions",record.text,12);extract=()=>({text:text.value});
    }else if(domain==="MCP"){
      const raw=field(body,"MCP instance (JSON)",json(record),12);extract=()=>JSON.parse(raw.value);
    }else if(domain==="CHATTYPES"){
      const routine=select(body,"Locked chat routine",Object.keys(cat.ROUTINES),record.routine);
      const output=select(body,"Output",["text","routine","tool","role"],record.output);
      body.append(button("Open routine editor",async()=>{if(!routine.value)return;selected=routine.value;current.ROUTINES=selected;await act("RE:select_routine",{symbol:selected});edit("ROUTINES");showTab("routine")}));
      extract=()=>({routine:routine.value,output:output.value});
    }else{
      const master=select(body,"Master role",Object.keys(cat.ROLES),record.master_role,true);
      const list=el("div");body.append(list);
      const steps=record.steps||[];
      const forms=[];
      function harvest(){for(let i=0;i<forms.length;i++){steps[i].role=forms[i].role.value;const args={};for(const [key,input] of forms[i].fields){if(input.value.trim())args[key]=JSON.parse(input.value)}steps[i].arguments=args}record.master_role=master.value}
      function redraw(){
        list.replaceChildren();forms.length=0;
        steps.forEach((s,i)=>{
          const card=el("div",null,"command");list.append(card);
          const title=el("div",(i+1)+". "+s.tool,"command-id");card.append(title);
          for(const [label,fn] of [["↑",()=>{if(i>0)[steps[i-1],steps[i]]=[steps[i],steps[i-1]]}],["↓",()=>{if(i+1<steps.length)[steps[i+1],steps[i]]=[steps[i],steps[i+1]]}],["Remove",()=>steps.splice(i,1)]])title.append(button(label,()=>{harvest();fn();redraw()}));
          const role=select(card,"Step role",Object.keys(cat.ROLES),s.role,true);
          const schema=cat.TOOLS[s.tool]?.arguments||{};
          const keys=new Set([...Object.keys(schema.properties||{}),...Object.keys(s.arguments||{})]);const fields=[];
          for(const key of keys){if(key==="role"||key==="master_role")continue;const val=s.arguments?.[key];const def=schema.properties?.[key];fields.push([key,field(card,key+(schema.required?.includes(key)?" *":"")+(def?.type?" ("+def.type+")":""),val===undefined?"":json(val),2)])}
          forms.push({role,fields});
        });
      }
      const add=select(body,"Tool",Object.keys(cat.TOOLS),Object.keys(cat.TOOLS)[0]);
      body.append(button("Add binding",()=>{harvest();if(add.value){steps.push({tool:add.value,role:"",arguments:{}});redraw()}}));
      redraw();extract=()=>{harvest();return {master_role:master.value,steps}};
    }
    const save=async()=>{const ref=name.value.trim();if(!ref.startsWith("#"+domain+":"))throw Error("Expected #"+domain+": symbol");await act("RE:save_definition",{symbol:ref,definition:extract()});current[domain]=ref;await reload();if(domain==="ROUTINES"){selected=ref;await act("RE:select_routine",{symbol:ref})}edit(domain)};
    toolbar.append(button("Save",save));
    if(domain==="ROUTINES")toolbar.append(button("Run",async()=>{await save();await act("RE:run_routine")}),button("Pause",()=>act("RE:pause_routine")));
  }
  for(const domain of Object.keys(panels))edit(domain);
  const chatbox=$("chat-editor");
  const chatToolbar=el("div",null,"toolbar");chatbox.append(chatToolbar);
  const types=el("select");chatToolbar.append(types);
  const choices=()=>{types.replaceChildren();for(const t of Object.keys(cat.CHATTYPES)){const o=el("option",t);o.value=t;types.append(o)}};
  choices();chatToolbar.append(button("New chat",async()=>{chat=await act("RE:new_chat",{type:types.value});await updateChat()}));
  const history=el("div",null,"toolbar");chatbox.append(history);
  const transcript=el("div",null,"card");chatbox.append(transcript);
  const input=field(chatbox,"Message","",4);
  const send=button("Send",async()=>{if(!chat)throw Error("Create or select a chat");chat=await act("RE:send_chat",{id:chat.id,text:input.value});input.value="";await updateChat()});
  chatbox.append(send,button("Pause",()=>act("RE:pause_routine")));
  async function updateChat(){
    const data=await read("#RE:CHATS");history.replaceChildren();
    for(const c of data.chats)history.append(button(c.title+" · "+c.id.slice(0,6),async()=>{chat=await read("#RE:CHAT",{id:c.id});renderChat()}));
    if(chat)chat=await read("#RE:CHAT",{id:chat.id});
    renderChat();
  }
  function renderChat(){
    transcript.replaceChildren();if(!chat){transcript.append(el("small","Create a chat."));return}
    transcript.append(el("h2",chat.type+" · "+chat.status));
    for(const m of chat.messages){transcript.append(el("strong",m.role),el("pre",m.content));if(m.role==="assistant"&&chat.output!=="text"){
      transcript.append(button("Open as draft",async()=>{await reload();const domain={routine:"ROUTINES",tool:"TOOLS",role:"ROLES"}[chat.output];const draft=domain==="ROLES"?{text:m.content}:JSON.parse(m.content);edit(domain,draft);showTab(panels[domain])}));
    }}
    send.disabled=chat.status==="running";
  }
  await updateChat();
  return {async refresh(tab){if(tab==="chat")await updateChat();if(tab==="routine"){const r=await read("#RE:ROUTINE_STATUS");$("routine-output").textContent=r.status+(r.error?"\n"+r.error:"")+"\n"+(r.results||[]).map(x=>x.id+"\n"+x.result).join("\n\n")}},async open(tab){await reload();if(tab==="chat"){choices();await updateChat()}else{const domain=Object.keys(panels).find(k=>panels[k]===tab);if(domain)edit(domain)}}};
}
