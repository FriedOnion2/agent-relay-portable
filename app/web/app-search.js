// 全文搜索、索引任务与 Skill 草稿
// 经典脚本，由 index.html 按顺序加载并共享全局作用域。
const corpusState={request:0,documentRequest:0,page:null,searching:false,searchingThinking:false,job:null,busy:false,timer:null,rendered:null,selected:null,exporting:false,indexStatus:null,resultCount:null};
async function openCorpus(){
  showPage('corpus');
  for(const id of ['#indexSource','#corpusSource']){
    const selector=$(id),selected=selector.value;
    selector.innerHTML='<option value="">'+esc(tr('ui.all_sources'))+'</option>';
    for(const row of state.sources){const option=document.createElement('option');option.value=row.name;option.textContent=AGENTS[row.name]||row.name;selector.appendChild(option);}
    selector.value=state.sources.some(row=>row.name===selected)?selected:'';
  }
  try{
    const r=await api('/api/corpus');
    renderIndexSummary(r);
    await pollCorpusJob();
  }catch(e){toast(e.message,true);}
}
function corpusBusy(value){
  corpusState.busy=value;
  $('#updateCorpus').disabled=value;$('#updateCorpusQuick').disabled=value;$('#extractDrafts').disabled=value;
  $('#cancelCorpus').disabled=!value;
}
function renderIndexSummary(r){
  corpusState.indexStatus=r;
  $('#indexSummary').textContent=r.exists?tr('ui.the_index_holds_docs_records_thinking_thinking_records',{docs:r.documents,thinking:r.thinking_documents})+
    (r.file_updated_at?' '+tr('ui.index_file_updated_time',{time:r.file_updated_at}):''):tr('ui.no_index_yet_click_update_index');
}
function renderSearchSummary(count){
  corpusState.resultCount=count;
  $('#searchSummary').textContent=tr('ui.n_results_on_this_page_offline_caches_can_be_viewed_writing_requires_an_availabl',{n:count});
}
async function startCorpusJob(kind){
  if(corpusState.busy)return;
  if(kind==='index'&&!$('#indexThinking').checked){
    // A non-thinking rebuild invalidates the sensitive view immediately.
    // Invalidate pending requests so a late response cannot restore it.
    ++corpusState.request;
    corpusState.searching=false;
    corpusState.page=null;
    updateCorpusPager();
    corpusState.resultCount=null;
    corpusState.searchingThinking=false;
    $('#searchThinking').checked=false;
    clearCorpusDocument();
    restoreCorpusResultFocus(clearCorpusResults());
    $('#searchSummary').textContent='';
  }
  corpusBusy(true);
  if(kind==='extract'){
    corpusState.selected=null;$('#draftEditor').style.display='none';$('#draftCandidates').innerHTML='';
  }
  const payload=kind==='index'?{include_thinking:$('#indexThinking').checked,packages:$('#indexPackages').checked,
    sources:$('#indexSource').value?[$('#indexSource').value]:null}:{lang};
  try{
    const r=await api('/api/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    corpusState.job=r.id;
    await pollCorpusJob();
  }catch(e){corpusBusy(false);toast(e.message,true);}
}
async function pollCorpusJob(){
  clearTimeout(corpusState.timer);
  const endpoint=corpusState.job ? '/api/job?id='+encodeURIComponent(corpusState.job) : '/api/job';
  const r=await api(endpoint);
  if(!['index','extract'].includes(r.kind)){
    corpusState.job=null;
    corpusBusy(false);
    return;
  }
  corpusState.job=r.id;
  corpusBusy(r.status==='running');
  const p=r.result||r.progress||{};
  const labels={running:tr('ui.running'),completed:tr('ui.completed'),canceled:tr('ui.canceled'),failed:tr('ui.failed')};
  const lines=[tr('ui.kind_status',{kind:r.kind==='index'?tr('ui.index'):tr('ui.distill'),status:labels[r.status]||r.status})];
  if(p.processed!=null)lines.push(tr('ui.scanned_n',{n:p.processed})+(r.kind==='index'?tr('ui.indexed_added_updated_unchanged_unchanged',{indexed:p.indexed||0,unchanged:p.unchanged||0}):tr('ui.n_task_segments_found',{n:p.segments||0})));
  if(p.source)lines.push(tr('ui.current_source_v',{v:p.source==='packages'?tr('ui.stored_conversation_packages'):AGENTS[p.source]||p.source}));
  if(p.limited)lines.push(tr('ui.the_limit_for_this_run_was_reached_finished_results_are_kept_narrow_the_sources_'));
  if(r.kind==='extract' && r.status==='completed')lines.push(tr('ui.found_n_drafts_to_review_the_ranking_score_is_not_a_success_probability',{n:p.candidates?.length||0}));
  for(const warning of tms(p,'warnings'))lines.push(warning);
  for(const error of (p.errors||[]).slice(0,5))lines.push(tr('ui.source_id_error',{source:error.source||'',id:error.id||'',error:tm(error,'error')}));
  if((p.errors||[]).length>5)lines.push(tr('ui.n_more_read_errors_narrow_the_sources_to_see_them',{n:p.errors.length-5}));
  if(r.error)lines.push(tm(r,'error'));
  $('#corpusStatus').textContent=lines.join('\n');
  if(r.kind==='extract' && r.status==='completed' && corpusState.rendered!==r.id){
    renderDraftCandidates(p.candidates||[]);corpusState.rendered=r.id;
  }
  if(r.kind==='index'&&r.status!=='running'&&workflow.indexJob!==r.id){
    workflow.indexJob=r.id;
    api('/api/corpus').then(renderIndexSummary).catch(e=>toast(e.message,true));
  }
  if(r.status==='running')corpusState.timer=setTimeout(()=>pollCorpusJob().catch(e=>{corpusBusy(false);toast(e.message,true);}),650);
}
async function cancelCorpusJob(){
  if(!corpusState.job||!corpusState.busy)return;
  try{
    await api('/api/job-cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:corpusState.job})});
    $('#cancelCorpus').disabled=true;$('#corpusStatus').textContent+=tr('ui.canceling_completed_index_transactions_are_kept');
  }catch(e){toast(e.message,true);}
}
// Match the explicit limit in the request; the server's more flag is authoritative.
const CORPUS_PAGE_SIZE=50;
function updateCorpusPager(){
  const {searching,page}=corpusState;
  $('#prevCorpus').disabled=searching||!page||page.offset===0;
  $('#moreCorpus').disabled=searching||!page?.more;
}
function corpusResultButtons(){
  return Array.from($('#corpusResults').querySelectorAll('button'));
}
function isPlainCorpusKey(e){
  return !e.defaultPrevented&&!e.isComposing&&e.keyCode!==229&&!e.altKey&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey;
}
function navigateCorpusResults(e){
  if(!isPlainCorpusKey(e))return;
  const buttons=corpusResultButtons();
  const index=buttons.indexOf(e.target);
  if(index<0)return;
  const last=buttons.length-1;
  let target;
  if(e.key==='ArrowDown')target=buttons[Math.min(last,index+1)];
  else if(e.key==='ArrowUp')target=buttons[Math.max(0,index-1)];
  else if(e.key==='Home')target=buttons[0];
  else if(e.key==='End')target=buttons[last];
  else if(e.key==='Escape')target=$('#corpusQuery');
  else return;
  e.preventDefault();
  e.stopPropagation();
  target.focus();
}
function clearCorpusResults(){
  const focused=corpusResultButtons().find(button=>button===document.activeElement);
  $('#corpusResults').innerHTML='';
  return focused?.dataset.key;
}
function restoreCorpusResultFocus(key){
  if(key===undefined)return;
  const result=corpusResultButtons().find(button=>button.dataset.key===key);
  (result||$('#corpusQuery')).focus();
}
function translateCorpusResultButton(button){
  button.textContent=tr('ui.view_session');
  button.setAttribute('aria-label',tr('ui.view_search_result',{title:button.dataset.title}));
}
function markCorpusResult(key){
  for(const button of corpusResultButtons()){
    button.setAttribute('aria-current',button.dataset.key===key?'true':'false');
  }
}
function clearCorpusDocument(){
  ++corpusState.documentRequest;
  corpusState.translateReader=null;
  markCorpusResult(null);
  $('#corpusReader').classList.remove('reading');
  $('#corpusDocument').innerHTML='';
}
function searchThinkingChanged(){
  if($('#searchThinking').checked)return;
  clearCorpusDocument();
  if(!corpusState.searchingThinking&&!corpusState.page?.includeThinking)return;
  corpusState.page=null;
  corpusState.resultCount=null;
  restoreCorpusResultFocus(clearCorpusResults());
  $('#searchSummary').textContent='';
  // The new request also invalidates any pending search with thinking enabled.
  return searchCorpus();
}
async function searchCorpus(direction=0){
  if(direction && (corpusState.searching||!corpusState.page))return;
  const filters={q:$('#corpusQuery').value,source:$('#corpusSource').value,project:$('#corpusProject').value,
    tool:$('#corpusTool').value,after:$('#corpusAfter').value,before:$('#corpusBefore').value,
    include_thinking:$('#searchThinking').checked};
  const scope=Object.entries(filters).map(([k,v])=>k+'='+encodeURIComponent(v)).join('&');
  const page=corpusState.page;
  // An edited filter starts a fresh result set, never in the middle of one.
  const offset=direction && page.scope===scope ? Math.max(0,page.offset+direction*CORPUS_PAGE_SIZE) : 0;
  const request=++corpusState.request;
  corpusState.searching=true;
  corpusState.searchingThinking=filters.include_thinking;
  updateCorpusPager();
  try{
    const r=await api('/api/search?'+scope+'&limit='+CORPUS_PAGE_SIZE+'&offset='+offset);
    if(request!==corpusState.request)return;
    corpusState.page={scope,offset,more:r.more,includeThinking:filters.include_thinking};
    clearCorpusDocument();
    const focusedKey=clearCorpusResults();
    renderSearchSummary(r.results.length);
    if(!r.results.length)$('#corpusResults').textContent=r.indexed?tr('ui.no_matching_sessions'):tr('ui.no_index_yet');
    for(const row of r.results){
      const box=document.createElement('div');box.className='session';
      const displayTitle=tm(row,'title')||row.sid;
      renderCorpusSnippet(box,row,displayTitle);
      const button=document.createElement('button');button.className='btn';
      button.dataset.key=row.key;button.dataset.title=displayTitle;
      translateCorpusResultButton(button);button.onkeydown=navigateCorpusResults;
      button.onclick=e=>openCorpusDocument(row.key,filters.include_thinking,e?.detail===0?button:null,filters.q);
      box.appendChild(button);
      $('#corpusResults').appendChild(box);
    }
    restoreCorpusResultFocus(focusedKey);
  }catch(e){if(request===corpusState.request)toast(e.message,true);}finally{
    if(request===corpusState.request){
      corpusState.searching=false;
      corpusState.searchingThinking=false;
      updateCorpusPager();
    }
  }
}
function renderCorpusSnippet(box,row,displayTitle){
  // A window starting at the start of the record already contains its
  // title and path. Display them once and preserve Unicode match offsets.
  const cwd=row.cwd||'',snippet=row.snippet||'',ranges=row.highlights||[];
  const prefix=(row.title||'')+'\n'+cwd+'\n';
  const split=snippet.startsWith(prefix)&&displayTitle===row.title;
  const pathStart=Array.from(row.title||'').length+1;
  const textStart=split?Array.from(prefix).length:0;
  const part=(from,to)=>ranges.filter(([a,b])=>a>=from&&b<=to).map(([a,b])=>[a-from,b-from]);
  const title=document.createElement('b');
  renderMarkedText(title,displayTitle,split?part(0,pathStart-1):[]);
  box.appendChild(title);
  const meta=document.createElement('p');meta.className='muted';
  const info=[AGENTS[row.source]||row.source,tr(row.origin==='package'?'ui.stored_package':'ui.local_record')].join(' · ')+
    (row.offline?tr('ui.offline_cache'):'')+(row.partial?tr('ui.partial'):'');
  meta.textContent=info+(cwd?' · ':'');
  if(cwd){
    const path=document.createElement('span');
    renderMarkedText(path,cwd,split?part(pathStart,textStart-1):[]);
    meta.appendChild(path);
  }
  box.appendChild(meta);
  const body=document.createElement('p');
  renderMarkedText(body,split?snippet.slice(prefix.length):snippet,part(textStart,Infinity));
  box.appendChild(body);
}
function renderMarkedText(node,text,ranges,marks=[]){
  if(!ranges?.length){node.textContent=text||'';return;}
  const chars=Array.from(text||'');
  let offset=0;
  for(const [start,end] of ranges){
    if(start<offset||end<=start||end>chars.length)continue;
    if(start>offset)node.appendChild(document.createTextNode(chars.slice(offset,start).join('')));
    const mark=document.createElement('mark');
    mark.textContent=chars.slice(start,end).join('');
    node.appendChild(mark);marks.push(mark);offset=end;
  }
  if(offset<chars.length)node.appendChild(document.createTextNode(chars.slice(offset).join('')));
}

function renderCorpusReader(panel,r,key,focusOrigin){
  const groups=new Map(),marks=[],labels=[];
  for(const match of r.matches||[]){
    const id=[match.turn,match.block,match.field].join('/');
    if(!groups.has(id))groups.set(id,[]);
    groups.get(id).push([match.start,match.end]);
  }
  const child=(parent,tag,cls='')=>{
    const node=document.createElement(tag);node.className=cls;parent.appendChild(node);return node;
  };
  const label=(node,id)=>{labels.push([node,id]);return node;};
  const title=child(panel,'h3');
  renderMarkedText(title,tm(r,'title')||r.sid,groups.get('//title'),marks);
  const reader=child(panel,'div','transcript');
  const actions=child(reader,'div','reader-actions');
  const close=()=>{
    clearCorpusDocument();
    restoreCorpusResultFocus(key);
  };
  const escape=e=>{
    if(e.key!=='Escape'||!isPlainCorpusKey(e))return;
    e.preventDefault();e.stopPropagation();close();
  };
  title.onkeydown=panel.onkeydown=escape;
  label(child(actions,'button','btn'),'ui.back_to_results').onclick=close;
  if(r.cwd)renderMarkedText(child(reader,'p','muted'),r.cwd,groups.get('//cwd'),marks);
  const body=child(reader,'div','reader-scroll');
  body.tabIndex=0;
  r.conversation.turns.forEach((turn,ti)=>{
    if(!turn.blocks.length)return;
    const section=child(body,'section','reader-turn');
    label(child(section,'strong'),turn.role==='user'?'ui.user':turn.role==='assistant'?'ui.assistant':'ui.system_role');
    turn.blocks.forEach((block,bi)=>{
      const fields=['name','text','arguments','output'].filter(field=>block[field]);
      const tag={thinking:'ui.thinking',tool_call:'ui.call_label',tool_result:'ui.tool_result'}[block.kind];
      if(tag)label(child(section,'small'),tag);
      for(const field of fields){
        const line=child(section,field==='name'?'b':'div','reader-line');
        renderMarkedText(line,block[field],groups.get([ti,bi,field].join('/')),marks);
      }
    });
  });
  let index=0, count;
  function refresh(){
    for(const [node,id] of labels)node.textContent=tr(id);
    if(count)count.textContent=(index+1)+' / '+marks.length+(r.more_matches?'+':'');
  }
  function pick(step,scroll=true){
    marks[index].setAttribute('aria-current','false');
    index=(index+step+marks.length)%marks.length;
    marks[index].setAttribute('aria-current','true');
    refresh();
    if(scroll)revealInList(body,marks[index]);
  }
  if(marks.length){
    count=child(actions,'span','match-count');count.setAttribute('aria-live','polite');
    label(child(actions,'button','btn'),'ui.prev_match').onclick=()=>pick(-1);
    label(child(actions,'button','btn'),'ui.next_match').onclick=()=>pick(1);
  }
  corpusState.translateReader=refresh;
  $('#corpusReader').classList.add('reading');
  markCorpusResult(key);
  refresh();
  const show=workflow.page==='corpus'&&(!focusOrigin||document.activeElement===focusOrigin);
  if(show){
    $('#corpusFilters').scrollIntoView?.({block:'start'});
    const current=corpusResultButtons().find(button=>button.dataset.key===key);
    if(current)revealInList($('#corpusResults'),current.parentNode);
    if(focusOrigin){title.tabIndex=-1;title.focus({preventScroll:true});}
  }
  if(marks.length)pick(0,show);
  return label;
}

// Scroll the matching pane only, leaving the search controls and the other pane in place.
function revealInList(list,item){
  if(!list.contains?.(item))return;
  const outer=list.getBoundingClientRect(),inner=item.getBoundingClientRect();
  if(inner.top<outer.top||inner.bottom>outer.bottom){
    list.scrollTop+=inner.top-outer.top-Math.max(0,(outer.height-inner.height)/2);
  }
}

async function openCorpusDocument(key, allowThinking=true, focusOrigin=null, query=''){
  const request=++corpusState.documentRequest;
  const includeThinking=allowThinking&&$('#searchThinking').checked;
  try{
    const r=await api('/api/document?key='+encodeURIComponent(key)+'&include_thinking='+includeThinking+(query?'&q='+encodeURIComponent(query):''));
    if(request!==corpusState.documentRequest || (includeThinking&&!$('#searchThinking').checked))return;
    const panel=$('#corpusDocument');panel.innerHTML='';
    const label=renderCorpusReader(panel,r,key,focusOrigin);
    if(r.can_open){const button=document.createElement('button');button.className='btn';label(button,'ui.open_the_local_original_session');corpusState.translateReader();button.onclick=async()=>{
      workflow.carrying=false;
      state.source=r.source;
      setUnreadableSessionsOnly(false);
      const query=$('#q');
      query.value=r.sid;
      buildTabs();
      showPage('sessions');
      const navigation=workflow.pageVersion;
      const loading=loadSessions();
      const listing=state.listRequest;
      await loading;
      if(navigation!==workflow.pageVersion || listing!==state.listRequest || query.value!==r.sid)return;
      await openSession({id:r.sid});
    };panel.appendChild(button);}
  }catch(e){if(request===corpusState.documentRequest)toast(e.message,true);}
}
function renderDraftCandidates(candidates){
  corpusState.selected=null;$('#draftEditor').style.display='none';$('#draftCandidates').innerHTML='';
  if(!candidates.length){$('#draftCandidates').textContent=tr('ui.no_repeated_workflow_backed_by_at_least_three_independent_sessions_was_found');return;}
  for(const c of candidates){
    const box=document.createElement('div');box.className='session';
    const text=document.createElement('p');text.textContent=tr('ui.name_count_independent_evidence_ranking_score_score',{name:c.name,count:c.evidence_count,score:c.score});box.appendChild(text);
    const button=document.createElement('button');button.className='btn';button.textContent=tr('ui.select_and_edit_this_draft');button.onclick=()=>{
      corpusState.selected=c.id;
      const origin=globalThis.location?.origin||'http://127.0.0.1:8745';
      $('#draftMarkdown').value=c.markdown.split('http://127.0.0.1:8745/').join(origin+'/');$('#confirmDraft').checked=false;
      $('#draftResult').textContent='';$('#draftEditor').style.display='';workflow.draftPath=null;$('#storeExportedDraft').style.display='none';updateDraftAction();
      $('#draftEditor').scrollIntoView?.({block:'start',behavior:'smooth'});
    };box.appendChild(button);
    for(const key of c.evidence){const evidence=document.createElement('button');evidence.className='btn';evidence.textContent=tr('ui.view_evidence_key',{key:key.slice(0,8)});evidence.onclick=()=>openCorpusDocument(key);box.appendChild(evidence);}
    $('#draftCandidates').appendChild(box);
  }
}
function updateDraftAction(){
  $('#exportDraft').disabled=!corpusState.selected||!$('#confirmDraft').checked||!$('#draftDirectory').value.trim()||corpusState.exporting;
}
async function exportDraft(){
  if(!corpusState.selected||!$('#confirmDraft').checked||corpusState.exporting)return;
  corpusState.exporting=true;updateDraftAction();
  try{
    const r=await api('/api/export-draft',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      markdown:$('#draftMarkdown').value,directory:$('#draftDirectory').value.trim(),confirmed:true})});
    $('#draftResult').textContent=tr('ui.draft_exported_path',{path:r.path});$('#confirmDraft').checked=false;
    workflow.draftPath=r.path;workflow.draftAgent=state.source.replace(/^(windows_|ubuntu_)/,'');$('#storeExportedDraft').style.display='';
  }catch(e){toast(e.message,true);}finally{corpusState.exporting=false;updateDraftAction();}
}
