// A file stays in this tab. The local service keeps no upload cache.
const conversionState={file:null,session:null,report:null,error:null,version:0,busy:false};
const conversionExtensions={markdown:'md',txt:'txt','messages-json':'json','messages-jsonl':'jsonl',
  'agentrelay-json':'json','gemini-session':'json','opencode-session':'json'};
const isSingleSession=target=>target==='gemini-session'||target==='opencode-session';
const conversionSources=new Map(Object.entries({...AGENTS,opencode:'OpenCode',agentrelay:'AgentRelay',
  'messages-json':'Messages','chatgpt-export':'ChatGPT','claude-export':'Claude','grok-export':'Grok'}));
const conversionSource=row=>conversionSources.get(row.source)||row.source;

function conversionRequest(){
  const c=conversionState;
  const target=$('#convertTarget').value||'markdown';
  const single=isSingleSession(target);
  const flags=new URLSearchParams({target,lang,redact:single||$('#convertRedact').checked?'1':'0',
    thinking:!single&&$('#convertThinking').checked?'1':'0'});
  const number=$('#convertNumber').value;
  if(number)flags.set('number',number);
  return {url:(c.session?'/api/convert-session?':'/api/convert-file?')+flags,
    options:{method:'POST',headers:{'Content-Type':'application/json'},
      body:c.session?JSON.stringify(c.session):c.file},target};
}

function conversionRange(items){
  const sel=$('#convertNumber');
  const before=sel.value;
  sel.innerHTML='';
  const add=(value,label)=>{
    const option=document.createElement('option');
    option.value=value;option.textContent=label;sel.appendChild(option);
  };
  if(!isSingleSession($('#convertTarget').value))add('',tr('ui.convert_all',{n:items.length}));
  items.forEach((row,i)=>add(String(i+1),(i+1)+'. '+(row.title||tr('ui.convert_untitled'))+' · '+conversionSource(row)));
  sel.value=before;
  $('#convertRange').hidden=items.length<2;
}

function renderConversion(){
  const c=conversionState;
  const target=$('#convertTarget').value||'markdown';
  const panel=$('#convertReport'),report=c.report;
  panel.innerHTML='';
  $('#convertHint').textContent=tr(`ui.convert_hint_${target.replace('-','_')}`);
  const name=c.session?tr('ui.convert_active',{name:AGENTS[c.session.source]||c.session.source}):c.file?.name;
  $('#convertName').textContent=name||'';
  $('#convertRefresh').disabled=!c.file&&!c.session;
  $('#convertClear').disabled=!c.file&&!c.session&&!c.error;
  $('#convertDownload').disabled=!report||c.busy;
  for(const id of ['#convertThinking','#convertRedact'])$(id).disabled=isSingleSession(target);
  if(!report){
    panel.className=c.error?'conversion-error':'conversion-empty';
    panel.textContent=c.error?tm(c.error,'error'):tr(c.busy?'ui.convert_checking':'ui.convert_wait');
    return;
  }
  panel.className='conversion-ready';
  const line=(tag,value)=>{
    const child=document.createElement(tag);
    child.textContent=value;panel.appendChild(child);
  };
  const stats=report.stats;
  const included=report.included.map(number=>report.items[number-1]);
  const item=included[0];
  line('strong',tr(report.count===1?'ui.convert_stats_one':'ui.convert_stats',{n:report.count,turns:stats.turns}));
  const origins=[...new Set(included.map(conversionSource))];
  const input=origins.length>3?tr('ui.convert_sources',{n:origins.length}):origins.join(' / ');
  const output=tr(`ui.convert_format_${target.replace('-','_')}`).split(' · ')[0];
  line('p',input+' → '+output+' · '+tr(report.redacted?'ui.convert_redact_on':'ui.convert_redact_off'));
  if(report.count===1&&item.title)line('p',item.title);
  if(report.skipped)line('p',tr('ui.convert_skipped',{n:report.skipped}));
  line('b',tr('ui.convert_kept'));
  line('p',tr('ui.convert_tools',{calls:stats.tool_call,results:stats.tool_result,thinking:stats.thinking}));
  line('b',tr('ui.convert_dropped'));
  line('p',Object.entries(report.omitted).map(([k,n])=>tr(`ui.convert_${k}`)+' × '+n).join(' · ')||tr('ui.convert_none'));
  conversionRange(report.items);
}

async function inspectConversion(){
  const c=conversionState,version=++c.version;
  c.report=null;c.error=null;c.busy=!!(c.file||c.session);
  renderConversion();
  if(!c.busy)return;
  try{
    if(c.file?.size>32*1024*1024)throw Object.assign(new Error(),{error_message:{code:'err.convert_limit',params:{}}});
    const {url,options}=conversionRequest();
    const result=await api(url,options);
    if(version!==c.version)return;
    c.report=result;
  }catch(error){
    if(version!==c.version)return;
    if(error.items)conversionRange(error.items);
    c.error={error:error.message,error_message:error.error_message};
  }finally{
    if(version===c.version){c.busy=false;renderConversion();}
  }
}

function setConversionInput(file=null,session=null){
  const c=conversionState;
  c.file=file;c.session=session;
  // The File reference is enough. Allow the same path to be selected again.
  $('#convertFile').value='';
  $('#convertDrop').classList.remove('dragging');
  conversionRange([]);
  $('#convertNumber').value='';
  $('#convertThinking').checked=false;
  $('#convertRedact').checked=true;
  return inspectConversion();
}

async function exportConversion(){
  const c=conversionState;
  if(!c.report||c.busy)return;
  const version=c.version;
  const {url,options,target}=conversionRequest();
  options.headers['X-Relay-Preview']=c.report.token;
  c.busy=true;$('#convertDownload').disabled=true;
  try{
    const response=await fetch(url,options);
    if(!response.ok){
      const error=await response.json();
      throw Object.assign(new Error(tm(error,'error')),{error_message:error.error_message});
    }
    const content=await response.text();
    if(version!==c.version)return;
    const ext=conversionExtensions[target];
    const filename=target==='gemini-session'?'session-agentrelay.json':'agentrelay-'+target+'.'+ext;
    download(filename,content,'text/plain;charset=utf-8');
    toast(tr(isSingleSession(target)?'ui.'+target.replace('-','_')+'_downloaded':'ui.convert_done'));
  }catch(error){
    if(version!==c.version)return;
    c.report=null;c.error={error:error.message,error_message:error.error_message};
  }finally{
    if(version===c.version){c.busy=false;renderConversion();}
  }
}

function bindConversion(){
  $('#btnConvert').onclick=$('#homeConvert').onclick=()=>{
    showPage('convert');renderConversion();
  };
  $('#btnConvertSession').onclick=()=>{
    const s=state.current;
    if(!s||s.truncated)return;
    showPage('convert');
    return setConversionInput(null,{source:s.source,id:s.id});
  };
  $('#convertFile').onchange=()=>{
    const file=$('#convertFile').files?.[0];
    if(file)return setConversionInput(file);
  };
  const drop=$('#convertDrop');
  drop.ondragover=e=>{
    if(!e.dataTransfer?.types.includes('Files'))return;
    e.preventDefault();
    e.dataTransfer.dropEffect='copy';
    drop.classList.add('dragging');
  };
  drop.ondragleave=e=>{
    if(!drop.contains(e.relatedTarget))drop.classList.remove('dragging');
  };
  drop.ondrop=e=>{
    e.preventDefault();
    const files=e.dataTransfer?.files;
    if(files?.length===1)return setConversionInput(files[0]);
    // Invalidate even a pending preview before reporting a rejected drop.
    setConversionInput();
    conversionState.error={error_message:{code:'err.convert_drop_one',params:{}}};
    renderConversion();
  };
  $('#convertTarget').onchange=()=>{
    if(isSingleSession($('#convertTarget').value)){
      $('#convertRedact').checked=true;$('#convertThinking').checked=false;
      if(!$('#convertNumber').value&&!$('#convertRange').hidden){
        $('#convertNumber').value=String(conversionState.report?.included[0]||1);
      }
    }
    return inspectConversion();
  };
  for(const id of ['#convertNumber','#convertThinking','#convertRedact'])$(id).onchange=inspectConversion;
  $('#convertDownload').onclick=exportConversion;
  $('#convertRefresh').onclick=inspectConversion;
  $('#convertClear').onclick=()=>setConversionInput();
}
