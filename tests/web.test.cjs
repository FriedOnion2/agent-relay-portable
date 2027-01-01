const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../app/web/index.html'), 'utf8');
const catalogs=Object.fromEntries(['zh','en'].map(lang=>[lang,JSON.parse(fs.readFileSync(path.join(__dirname,'../app/web/locales.'+lang+'.json'),'utf8'))]));
const i18nScript=fs.readFileSync(path.join(__dirname,'../app/web/i18n.js'),'utf8');
// index.html 按顺序加载若干经典脚本；这里同样逐个执行（共享全局作用域），启动入口 app-start.js 留给真实页面。
const scriptFiles=Array.from(html.matchAll(/<script src="\/static\/(app-[\w-]+\.js)"><\/script>/gi),m=>m[1]);
const scriptParts=scriptFiles.filter(name=>name!=='app-start.js').map(name=>[name,fs.readFileSync(path.join(__dirname,'../app/web/'+name),'utf8')]);
const script=scriptParts.map(([,text])=>text).join('\n');

test('three independent export buttons capture modes and agents and expose a durable download',async()=>{
  for(const [button,mode] of [['backupAll','all'],['backupSessions','sessions'],['backupMarkdown','markdown']]){
    const t=setup();t.app.state.sources=[{name:'workbuddy',available:true}];t.app.bind();
    const exporting=t.el('#'+button).onclick();
    await t.el('#'+button).onclick();assert.equal(t.requests.length,1);
    assert.equal(t.requests[0].url,'/api/backup-export');
    const payload=JSON.parse(t.requests[0].options.body);
    assert.equal(payload.mode,mode);assert.deepEqual(payload.agents,['workbuddy']);
    t.response(0,{ok:true,id:'job',status:'running'});
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(t.requests[1].url,'/api/job?id=job');
    t.response(1,{ok:true,id:'job',status:'completed',result:{ok:true,processed:2,path:'/storage/backups/p.zip',download:'/api/backup-download?id=fixture'}});
    await exporting;
    assert.equal(t.el('#backupDownload').children[0].href,'/api/backup-download?id=fixture');
    assert.equal(t.el('#backupDownload').children[0].clicked,true);
    assert.equal(t.app.state.transferring,false);
  }
});

test('backup upload uses the selected file and changed mappings invalidate import confirmation',async()=>{
  const t=setup();t.app.bind();t.el('#backupConflict').value='skip';
  const file={size:100};t.el('#backupFile').files=[file];
  const uploading=t.el('#backupFile').onchange();
  assert.equal(t.requests[0].url,'/api/backup-upload');assert.equal(t.requests[0].options.body,file);
  t.response(0,{ok:true,path:'/storage/backups/import.zip',count:2,projects:['C:/old'],skill_agents:['workbuddy'],errors:[]});
  await uploading;
  assert.equal(t.el('#backupPath').value,'/storage/backups/import.zip');
  t.app.backupState.projects[0].input.value='/new/project';
  const checking=t.app.previewBackup();
  assert.equal(t.requests[1].url,'/api/backup-preview');
  assert.equal(JSON.parse(t.requests[1].options.body).options.projects['C:/old'],'/new/project');
  t.response(1,{ok:true,token:'checked',ready:2,blocked:0,skip:0,rows:[],errors:[]});await checking;
  assert.equal(t.el('#importBackup').disabled,false);
  t.app.backupState.projects[0].input.value='/changed';
  await t.app.importBackup();assert.equal(t.requests.length,2);
  assert.equal(t.el('#importBackup').disabled,true);
});

test('backup health changes language without losing the project mapping',async()=>{
  const t=setup();t.app.bind();
  const action=t.el('#inspectBackup').onclick();
  t.response(0,{ok:true,count:2,projects:['/source'],skills:[],health:{sessions:2,skills:0,files:2,bytes:10,missing:0}});
  await action;
  const project=t.app.backupState.projects[0].input;
  project.value='/mapped';
  assert.match(t.el('#backupReport').textContent,/文件校验通过/);
  t.app.setLang('en');
  assert.match(t.el('#backupReport').textContent,/File checks passed/);
  assert.equal(project.value,'/mapped');
});

test('Claude Desktop handoff requests the selected conversation in the chosen language',async()=>{
  const t=setup();t.app.bind();t.app.setLang('en');
  t.app.state.current={source:'codex',id:'fixture'};
  const action=t.el('#btnClaudeHandoff').onclick();
  assert.equal(t.requests[0].url,'/api/claude-handoff');
  assert.deepEqual(JSON.parse(t.requests[0].options.body),{source:'codex',id:'fixture',lang:'en'});
  t.response(0,{ok:true,text:'synthetic handoff'});
  await action;
});

test('Gemini CLI session download preserves the selected source and bilingual instructions',async()=>{
  const t=setup();t.app.bind();t.app.setLang('en');
  t.app.state.current={source:'antigravity',id:'fixture'};
  const action=t.el('#btnGeminiSession').onclick();
  assert.equal(t.requests[0].url,'/api/gemini-session');
  assert.deepEqual(JSON.parse(t.requests[0].options.body),{source:'antigravity',id:'fixture'});
  t.response(0,{ok:true,session:{messages:[{type:'user',content:[{text:'fixture'}]}]}});await action;
  assert.match(t.el('#toast').children[0].textContent,/gemini --session-file/);
});

test('Gemini Apps imports activity and offers handoff for the selected record',async()=>{
  const t=setup();t.app.bind();t.app.state.source='gemini_apps';t.app.buildTabs();
  assert.equal(t.el('#geminiAppsImport').style.display,'');
  assert.equal(t.el('#yuanbaoImport').style.display,'none');
  assert.equal(t.requests[0].url,'/api/gemini-desktop');
  t.response(0,{ok:true,status:'ready',chats:[{key:'app/abc',title:'Example',active:true}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.el('#geminiDesktopChats').children.length,1);
  assert.equal(t.el('#geminiDesktopChats').children[0].children[0].tagName,'BUTTON');
  const file={name:'MyActivity.json'};t.el('#geminiAppsPath').files=[file];
  const pending=t.el('#importGeminiApps').onclick();
  assert.equal(t.requests[1].url,'/api/import-gemini-apps');
  assert.equal(t.requests[1].options.body,file);
  t.response(1,{ok:true,imported:2,skipped:1,ignored:1});await new Promise(resolve=>setImmediate(resolve));
  t.response(2,{ok:true,sources:[{name:'gemini_apps',available:true,can_write:false}]});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(3,{ok:true,status:'window',chats:[]});
  t.response(4,{ok:true,sessions:[]});await pending;
  t.app.setLang('en');
  assert.match(t.el('#geminiAppsImportResult').textContent,/Imported 2 activities.*ignored 1/);
  t.app.state.current={source:'gemini_apps',id:'activity-fixture'};
  const handoff=t.el('#btnGeminiHandoff').onclick();
  const index=t.requests.length-1;
  assert.equal(t.requests[index].url,'/api/gemini-handoff');
  assert.deepEqual(JSON.parse(t.requests[index].options.body),{source:'gemini_apps',id:'activity-fixture',lang:'en'});
  t.response(index,{ok:true,text:'fixture handoff'});await handoff;
});

test('batch import sends the preview token and reports partial results without claiming success',async()=>{
  const t=setup();t.app.bind();t.el('#backupPath').value='/backup.zip';t.el('#backupConflict').value='skip';
  const checking=t.app.previewBackup();
  t.response(0,{ok:true,token:'checked',ready:2,blocked:0,skip:0,rows:[],errors:[]});await checking;
  const importing=t.app.importBackup();
  assert.equal(JSON.parse(t.requests[1].options.body).preview_token,'checked');
  t.response(1,{ok:true,id:'import',status:'running'});await new Promise(resolve=>setImmediate(resolve));
  t.response(2,{ok:true,id:'import',status:'completed',result:{ok:false,restored:[{agent:'workbuddy',title:'fixture',result:{path:'/new'}}],skipped:[],errors:[{agent:'workbuddy_ai',error:'fixture failure'}]}});
  await new Promise(resolve=>setImmediate(resolve));t.response(3,{ok:true,sources:[]});await importing;
  assert.match(t.el('#backupReport').textContent,/fixture failure/);
  assert.match(t.el('#backupReport').textContent,/未全部成功/);
  assert.equal(t.el('#importBackup').disabled,true);
});

test('returning to search preserves the selected search and index sources',async()=>{
  const t=setup();t.app.bind();
  t.app.state.sources=[{name:'workbuddy'},{name:'codex'}];
  for(const id of ['#indexSource','#corpusSource']){
    const select=t.el(id);select.value='workbuddy';
    // A real select chooses the first option when its options are replaced.
    Object.defineProperty(select,'innerHTML',{
      get(){return this._html;},
      set(value){this._html=value;this.children=[];this.value='';},
    });
  }
  t.app.showPage('home');
  const opening=t.el('#btnCorpus').onclick();
  assert.equal(t.el('#indexSource').value,'workbuddy');
  assert.equal(t.el('#corpusSource').value,'workbuddy');
  t.response(0,{ok:true,exists:false,documents:0});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,status:'idle'});await opening;
});

test('returning to search clears an unavailable source instead of retaining an invalid filter',async()=>{
  const t=setup();t.app.bind();t.app.state.sources=[{name:'workbuddy'}];
  t.el('#indexSource').value='removed-plugin';t.el('#corpusSource').value='removed-plugin';
  const opening=t.el('#btnCorpus').onclick();
  assert.equal(t.el('#indexSource').value,'');assert.equal(t.el('#corpusSource').value,'');
  t.response(0,{ok:true,exists:false,documents:0});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,status:'idle'});await opening;
});

test('late corpus search and document responses cannot replace current results',async()=>{
  const t=setup();t.el('#corpusQuery').value='旧';
  const old=t.app.searchCorpus();t.el('#corpusQuery').value='新';const latest=t.app.searchCorpus();
  t.response(1,{ok:true,indexed:true,results:[{key:'new',title:'new',source:'codex',snippet:'<script>unsafe</script>'}]});await latest;
  t.response(0,{ok:true,indexed:true,results:[{key:'old',title:'old',source:'claude'}]});await old;
  assert.equal(t.el('#corpusResults').children[0].children[0].textContent,'new');
  assert.equal(t.el('#corpusResults').children[0].children[2].textContent,'<script>unsafe</script>');
  const first=t.app.openCorpusDocument('old');const second=t.app.openCorpusDocument('new');
  t.response(3,{ok:true,title:'new',can_open:false,conversation:{turns:[]}});await second;
  t.response(2,{ok:true,title:'old',can_open:true,conversation:{turns:[]}});await first;
  assert.equal(t.el('#corpusDocument').children[0].textContent,'new');
  assert.equal(t.el('#corpusDocument').children.length,2);
});

test('open original loads the right source and locates the session despite unrelated filters',async()=>{
  const t=setup();
  t.app.showPage('corpus');
  t.app.state.unreadableOnly=true;t.el('#unreadableOnly').checked=true;t.el('#q').value='unrelated';
  const preview=t.app.openCorpusDocument('fixture-key');
  t.response(0,{ok:true,source:'claude',sid:'session-42',can_open:true,conversation:{turns:[]}});await preview;
  const jump=t.el('#corpusDocument').children.at(-1).onclick();
  assert.equal(t.app.workflow.page,'sessions');
  assert.equal(t.el('#q').value,'session-42');
  assert.equal(t.el('#unreadableOnly').checked,false);
  assert.equal(t.requests[1].url,'/api/sessions?agent=claude&q=session-42');
  t.response(1,{ok:true,sessions:[{id:'session-42'}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[2].url,'/api/session?agent=claude&id=session-42');
  t.response(2,{ok:true,info:{title:'Original',stats:{}},turns:[]});await jump;
  assert.equal(t.app.state.current.id,'session-42');
  assert.equal(t.el('#list').children[0].dataset.id,'session-42');
});

test('a delayed jump cannot open a session after leaving or editing its filter',async()=>{
  for(const interruption of ['navigate-and-return','filter']){
    const t=setup();t.app.showPage('corpus');
    const preview=t.app.openCorpusDocument('fixture-key');
    t.response(0,{ok:true,source:'claude',sid:'old',can_open:true,conversation:{turns:[]}});await preview;
    const jump=t.el('#corpusDocument').children.at(-1).onclick();
    if(interruption==='navigate-and-return'){
      t.app.showPage('home');t.app.showPage('sessions');
    }else t.el('#q').value='new';
    assert.equal(t.app.workflow.page,'sessions');
    t.response(1,{ok:true,sessions:[{id:'old'}]});
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(t.requests.length,2);
    await jump;
    assert.equal(t.app.state.current,null);
  }
});

test('full-text paging supports back and uses page one after any filter changes',async()=>{
  const t=setup();t.app.bind();t.el('#corpusQuery').value='原始';
  const reply=(i,more=true)=>t.response(i,{ok:true,more,indexed:true,results:[]});
  const params=i=>new URL(t.requests[i].url,'http://fixture').searchParams;
  let pending=t.el('#searchCorpus').onclick();reply(0);await pending;
  assert.equal(t.el('#prevCorpus').disabled,true);
  pending=t.el('#moreCorpus').onclick();assert.equal(params(1).get('offset'),'50');reply(1,false);await pending;
  assert.equal(t.el('#moreCorpus').disabled,true);
  assert.equal(t.el('#prevCorpus').disabled,false);
  pending=t.el('#prevCorpus').onclick();assert.equal(params(2).get('offset'),'0');reply(2);await pending;
  t.el('#corpusProject').value='/different project';
  pending=t.el('#moreCorpus').onclick();
  assert.equal(params(3).get('offset'),'0');assert.equal(params(3).get('project'),'/different project');
  reply(3);await pending;
});

test('failed full-text page keeps results and lets the user retry the same page',async()=>{
  const t=setup();t.app.bind();
  let pending=t.el('#searchCorpus').onclick();
  t.response(0,{ok:true,more:true,indexed:true,results:[{key:'first',title:'First',source:'codex'}]});await pending;
  const prior=t.el('#corpusResults').children[0];
  pending=t.el('#moreCorpus').onclick();
  t.response(1,{ok:false,error:'test error'});await pending;
  assert.equal(t.el('#corpusResults').children[0],prior);
  assert.equal(t.el('#moreCorpus').disabled,false);
  pending=t.el('#moreCorpus').onclick();
  assert.equal(t.requests[2].url,t.requests[1].url);
  t.response(2,{ok:true,more:false,indexed:true,results:[]});await pending;
  assert.equal(t.el('#prevCorpus').disabled,false);
});

test('new full-text results retire pending previews from the previous page',async()=>{
  const t=setup();t.app.bind();
  const first=t.el('#searchCorpus').onclick();
  t.response(0,{ok:true,more:true,indexed:true,results:[{key:'first',title:'First',source:'codex'}]});await first;
  const opening=t.app.openCorpusDocument('first');
  const paging=t.el('#moreCorpus').onclick();
  t.response(2,{ok:true,more:false,indexed:true,results:[]});await paging;
  t.response(1,{ok:true,title:'Old preview',conversation:{turns:[]}});await opening;
  assert.equal(t.el('#corpusDocument').children.length,0);
});

test('turning off thinking clears existing search and invalidates late results and previews',async()=>{
  const t=setup();t.app.bind();
  let pending=t.el('#searchCorpus').onclick();
  t.response(0,{ok:true,indexed:true,more:true,results:[{key:'a',title:'Old',snippet:'thinking text'}]});await pending;
  const opening=t.el('#corpusResults').children[0].children[3].onclick();
  assert.match(t.requests[1].url,/include_thinking=true/);
  const paging=t.el('#moreCorpus').onclick();
  t.el('#searchThinking').checked=false;
  const refreshed=t.el('#searchThinking').onchange();
  assert.equal(t.el('#corpusResults').children.length,0);
  assert.equal(t.el('#corpusDocument').children.length,0);
  assert.match(t.requests[3].url,/include_thinking=false/);
  assert.match(t.requests[3].url,/offset=0$/);
  t.response(3,{ok:true,indexed:true,results:[{key:'a',title:'New'}]});await refreshed;
  t.response(2,{ok:true,indexed:true,results:[{key:'b',title:'Late'}]});await paging;
  t.response(1,{ok:true,title:'Late preview',conversation:{turns:[]}});await opening;
  assert.equal(t.el('#corpusResults').children[0].children[0].textContent,'New');
  assert.equal(t.el('#corpusDocument').children.length,0);
  t.el('#searchThinking').checked=true;
  pending=t.el('#corpusResults').children[0].children[3].onclick();
  assert.match(t.requests[4].url,/include_thinking=false/);
  t.response(4,{ok:true,title:'Filtered',conversation:{turns:[]}});await pending;
});

test('search Enter does not submit while selecting a Chinese IME candidate',async()=>{
  const t=setup();t.app.bind();
  const handler=t.el('#corpusQuery').onkeydown;
  const preventDefault=()=>{throw Error('IME needs its default behavior');};
  handler({key:'Enter',isComposing:true,preventDefault});
  handler({key:'Enter',keyCode:229,preventDefault});
  handler({key:'Enter',repeat:true,preventDefault});
  assert.equal(t.requests.length,0);
  let prevented=false;
  const action=handler({key:'Enter',preventDefault(){prevented=true;}});
  assert.equal(prevented,true);
  assert.equal(t.requests.length,1);
  t.response(0,{ok:true,indexed:true,results:[]});await action;
});

test('full-text results can be reached and traversed by keyboard without submitting another search',async()=>{
  const t=setup();t.app.bind();t.app.showPage('corpus');
  const input=t.el('#corpusQuery');input.value='needle';input.focus();
  const key=(element,name,mods={})=>{
    const event={key:name,target:element,preventDefault(){this.defaultPrevented=true;},
      stopPropagation(){this.propagationStopped=true;},...mods};
    element.onkeydown?.(event);
    return event;
  };
  assert.equal(key(input,'ArrowDown').defaultPrevented,undefined);
  const pending=t.app.searchCorpus();
  t.response(0,{ok:true,indexed:true,results:['a','b','c'].map(key=>({key,title:key,source:'codex'}))});
  await pending;
  const [first,middle,last]=t.el('#corpusResults').querySelectorAll('button');
  for(const mods of [{isComposing:true},{keyCode:229},{altKey:true},{shiftKey:true}]){
    assert.equal(key(input,'ArrowDown',mods).defaultPrevented,undefined);
    assert.equal(t.document.activeElement,input);
  }
  assert.equal(key(input,'ArrowDown').defaultPrevented,true);
  assert.equal(t.document.activeElement,first);
  key(first,'ArrowDown');assert.equal(t.document.activeElement,middle);
  key(middle,'End');assert.equal(t.document.activeElement,last);
  key(last,'ArrowDown');assert.equal(t.document.activeElement,last);
  key(last,'ArrowUp');assert.equal(t.document.activeElement,middle);
  key(middle,'Home');assert.equal(t.document.activeElement,first);
  assert.equal(key(first,'Tab').defaultPrevented,undefined);
  assert.equal(key(first,'Enter').defaultPrevented,undefined);
  assert.equal(key(first,'Escape').propagationStopped,true);
  assert.equal(t.document.activeElement,input);
  assert.equal(input.value,'needle');assert.equal(t.requests.length,1);
});

test('new search pages restore the same result by key or fall back to the search field',async()=>{
  const t=setup();t.app.bind();t.app.showPage('corpus');
  const results=[{key:'a',title:'First',source:'codex'}];
  const reply=(i,rows)=>t.response(i,{ok:true,indexed:true,results:rows});
  let pending=t.app.searchCorpus();reply(0,results);await pending;
  const button=t.el('#corpusResults').querySelectorAll('button')[0];
  button.focus();
  pending=t.app.searchCorpus();reply(1,[{key:'new',title:'Inserted',source:'codex'},...results]);await pending;
  const current=t.el('#corpusResults').querySelectorAll('button')[1];
  assert.equal(t.document.activeElement,current);
  assert.notEqual(current,button);
  t.app.setLang('en');
  assert.equal(current['aria-label'],'View session: First');
  assert.equal(t.document.activeElement,current);
  pending=t.app.searchCorpus();reply(2,[]);await pending;
  assert.equal(t.document.activeElement,t.el('#corpusQuery'));
  const other=t.el('#corpusTool');other.focus();
  pending=t.app.searchCorpus();reply(3,results);await pending;
  assert.equal(t.document.activeElement,other);
});

test('keyboard result activation focuses a current preview and Escape returns to its result',async()=>{
  const t=setup();t.app.bind();t.app.showPage('corpus');
  const waiting=t.app.searchCorpus();
  t.response(0,{ok:true,indexed:true,results:[{key:'a',title:'A',source:'codex'}]});await waiting;
  const item=t.el('#corpusResults').querySelectorAll('button')[0];
  item.focus();
  let opening=item.onclick({detail:0});
  assert.match(t.requests[1].url,/key=a/);
  t.response(1,{ok:true,title:'A',conversation:{turns:[]}});await opening;
  const title=t.el('#corpusDocument').children[0];
  assert.equal(t.document.activeElement,title);
  assert.equal(title.tabIndex,-1);
  title.onkeydown({key:'Escape',preventDefault(){},stopPropagation(){}});
  assert.equal(t.document.activeElement,item);
  opening=item.onclick({detail:0});
  const query=t.el('#corpusQuery');query.focus();
  t.response(2,{ok:true,title:'A',conversation:{turns:[]}});await opening;
  assert.equal(t.document.activeElement,query);
});

test('Skill candidates are unselected and export requires editing review, captures text and prevents duplicate writes',async()=>{
  const t=setup();t.app.bind();
  t.app.renderDraftCandidates([{id:'draft',name:'workflow',markdown:'draft text',evidence_count:3,score:6,evidence:[]}]);
  assert.equal(t.app.corpusState.selected,null);
  await t.app.exportDraft();assert.equal(t.requests.length,0);
  t.el('#draftCandidates').children[0].children[1].onclick();
  assert.equal(t.el('#confirmDraft').checked,false);
  await t.app.exportDraft();assert.equal(t.requests.length,0);
  t.el('#draftDirectory').value='/output';t.el('#confirmDraft').checked=true;
  t.el('#draftMarkdown').oninput();assert.equal(t.el('#confirmDraft').checked,false);
  t.el('#confirmDraft').checked=true;
  const pending=t.app.exportDraft();await t.app.exportDraft();
  assert.equal(t.requests.length,1);const payload=JSON.parse(t.requests[0].options.body);
  assert.equal(payload.markdown,'draft text');assert.equal(payload.directory,'/output');assert.equal(payload.confirmed,true);
  t.response(0,{ok:true,path:'/output/workflow/SKILL.md'});await pending;
  assert.equal(t.el('#confirmDraft').checked,false);
});

test('index jobs capture disabled thought option and cancellation targets the active job',async()=>{
  const t=setup();t.el('#indexThinking').checked=false;t.el('#indexPackages').checked=true;
  const pending=t.app.startCorpusJob('index');await t.app.startCorpusJob('extract');
  assert.equal(t.requests.length,1);
  assert.equal(JSON.parse(t.requests[0].options.body).include_thinking,false);
  t.response(0,{ok:true,id:'job-a',status:'running'});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,id:'job-a',kind:'index',status:'running',progress:{processed:1}});await pending;
  const canceled=t.app.cancelCorpusJob();assert.equal(JSON.parse(t.requests[2].options.body).id,'job-a');
  t.response(2,{ok:true});await canceled;
  const poll=t.app.pollCorpusJob();t.response(3,{ok:true,id:'job-a',kind:'index',status:'canceled',result:{canceled:true}});await poll;
  assert.equal(t.app.corpusState.busy,false);assert.equal(t.el('#cancelCorpus').disabled,true);
});

test('starting a non-thinking index immediately clears private search evidence',async()=>{
  const t=setup();t.app.bind();t.el('#searchThinking').checked=true;
  const search=t.app.searchCorpus();
  t.response(0,{ok:true,indexed:true,results:[{key:'private',title:'Private',snippet:'hiddenreason'}]});await search;
  const opening=t.app.openCorpusDocument('private');
  t.response(1,{ok:true,title:'Private',conversation:{turns:[{role:'assistant',blocks:[{kind:'thinking',text:'hiddenreason'}]}]}});await opening;
  assert.ok(t.el('#corpusResults').children.length);
  assert.ok(t.el('#corpusDocument').children.length);
  t.el('#indexThinking').checked=false;
  const indexing=t.app.startCorpusJob('index');
  assert.equal(t.el('#corpusResults').children.length,0);
  assert.equal(t.el('#corpusDocument').children.length,0);
  assert.equal(t.el('#searchThinking').checked,false);
  t.response(2,{ok:true,id:'job',status:'completed'});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(3,{ok:true,id:'job',kind:'index',status:'completed',result:{}});
  await indexing;
});

test('the search page does not adopt or cancel a backup job',async()=>{
  const t=setup();
  const poll=t.app.pollCorpusJob();
  t.response(0,{ok:true,id:'backup',kind:'backup-export',status:'running'});
  await poll;
  assert.equal(t.app.corpusState.job,null);
  assert.equal(t.el('#cancelCorpus').disabled,true);
  await t.app.cancelCorpusJob();
  assert.equal(t.requests.length,1);
});

test('progress uses Chinese counts and reviewed evidence links follow the actual server port',async()=>{
  const t=setup();const poll=t.app.pollCorpusJob();
  t.response(0,{ok:true,id:'job',kind:'extract',status:'completed',result:{processed:3,segments:3,candidates:[{
    id:'draft',name:'workflow',evidence_count:3,score:6,evidence:[],markdown:'[evidence](http://127.0.0.1:8745/?document=key)'}]}});
  await poll;
  assert.match(t.el('#corpusStatus').textContent,/提炼：已完成/);
  assert.match(t.el('#corpusStatus').textContent,/已扫描 3 条/);
  assert.equal(t.el('#corpusStatus').textContent.includes('"processed"'),false);
  t.el('#draftCandidates').children[0].children[1].onclick();
  assert.equal(t.el('#draftMarkdown').value,'[evidence](http://127.0.0.1:18945/?document=key)');
  assert.equal(t.el('#confirmDraft').checked,false);
});

function setup({automaticPreview=true,confirmed=true,randomUUID,search=''}={}){
  class Element {
    constructor(tag=''){ this.tagName=tag.toUpperCase();this.children=[]; this.value=''; this.checked=true; this.disabled=false;
      this.style={}; this.dataset={}; this.classList={add(){}, remove(){}}; this._html=''; }
    setAttribute(name,value){this[name]=value;}
    set innerHTML(value){this._html=value; for(const child of this.children) child.parentNode=null; this.children=[];}
    get innerHTML(){return this._html;}
    appendChild(child){child.parentNode=this; this.children.push(child); return child;}
    insertBefore(child,ref){
      const index=this.children.indexOf(ref);
      assert.notEqual(index,-1);
      child.parentNode=this; this.children.splice(index,0,child); return child;
    }
    removeChild(child){
      const index=this.children.indexOf(child);
      assert.notEqual(index,-1);
      this.children.splice(index,1); child.parentNode=null; return child;
    }
    querySelectorAll(tag){return this.children.flatMap(child=>[...(child.tagName===tag.toUpperCase()?[child]:[]),...(child.querySelectorAll?.(tag)||[])]);}
    click(){this.clicked=true;}
    focus(){document.activeElement=this;}
  }
  const elements = new Map();
  const requests=[];
  const previews=[];
  const timers=new Map();
  let timerId=0;
  const document={
    body:new Element(),
    querySelector(selector){if(!elements.has(selector)) elements.set(selector,new Element()); return elements.get(selector);},
    querySelectorAll(){return [];},
    createElement(tag){return new Element(tag);},
    createTextNode(text){return {textContent:text};},
  };
  const context = vm.createContext({document, encodeURIComponent, Blob, URL, URLSearchParams, navigator:{}, crypto:randomUUID?{randomUUID}:undefined, location:{origin:'http://127.0.0.1:18945',search}, confirm(){return confirmed;},
    setTimeout(fn){timers.set(++timerId,fn);return timerId;}, clearTimeout(id){timers.delete(id);},
    fetch(url,options){
      if(url==='/api/preview' && automaticPreview){previews.push({url,options});return Promise.resolve({ok:true,status:200,json:async()=>({ok:true,token:'verified-fixture',target:'claude',blockers:[],warnings:[]})});}
      return new Promise((resolve,reject)=>requests.push({url,options,resolve,reject}));
    },
  });
  vm.runInContext(i18nScript,context);
  context.RelayI18n.configure(catalogs.zh,catalogs.en);
  for(const [name,text] of scriptParts)vm.runInContext(text,context,{filename:name});
  vm.runInContext('globalThis.app={init,backupState,backupOptions,buildBackupAgents,exportBackup,inspectBackup,previewBackup,importBackup,importYuanbao,workflow,showPage,renderOperationResult,selectPackage,selections,selectAll,storeBatch,state,loadSessions,openSession,doTransfer,doImportWindows,updateActions,bind,buildTarget,buildTabs,loadSources,storeCurrent,refreshStorage,restoreStored,buildSkillAgents,loadSkills,refreshSkillPackages,storeSelectedSkill,restoreSelectedSkill,corpusState,searchCorpus,openCorpusDocument,renderDraftCandidates,exportDraft,updateDraftAction,startCorpusJob,pollCorpusJob,cancelCorpusJob,setLang,sep,tr,ts,applyStatic,renderChips,renderList,renderDetail,doBatch,openHistory,refreshHistory,renderHistory,undoOperation,getLang:()=>lang};',context);
  const response = (index,body,status=200)=>requests[index].resolve({ok:status<400,status,json:async()=>body});
  return {app:context.app, elements, requests, previews, response, document, timers, navigator:context.navigator, el:document.querySelector};
}

test('home defers session listing until navigation and reuses the list on return', async()=>{
  const t=setup();
  const starting=t.app.init();
  t.response(0,catalogs.zh);
  t.response(1,catalogs.en);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[2].url,'/api/sources');
  assert.equal(t.el('#homePanel').style.display,'');
  assert.match(t.el('#sourceStartupStatus').textContent,/正在扫描/);
  assert.equal(t.el('#homeMigrate').disabled,true);
  t.response(2,{ok:true,sources:[{name:'codex',available:true}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests.length,3);
  await starting;

  const loading=t.el('#homeMigrate').onclick();
  assert.match(t.requests[3].url,/^\/api\/sessions\?agent=codex&/);
  t.el('#btnSessions').onclick();
  assert.equal(t.requests.length,4);
  t.response(3,{ok:true,sessions:[]});
  await loading;
  t.el('#btnHome').onclick();
  t.el('#chooseToStore').onclick();
  assert.equal(t.requests.length,4);
  assert.equal(t.app.workflow.page,'sessions');
});

test('startup leaves history usable and a failed first scan can be retried',async()=>{
  const t=setup({search:'?document=startup-evidence'});
  const starting=t.app.init();
  t.response(0,catalogs.zh);t.response(1,catalogs.en);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.el('#sourceCards').children.length,0);
  const history=t.el('#btnHistory').onclick();
  assert.match(t.requests[3].url,/api\/operations/);
  t.response(3,{ok:true,operations:[]});await history;
  t.response(2,{ok:false,error:'temporary fixture'},503);await starting;
  assert.equal(t.app.workflow.page,'history');
  t.el('#closeHistory').onclick();
  assert.equal(t.app.workflow.page,'home');
  assert.match(t.el('#sourceStartupStatus').textContent,/重试/);
  assert.equal(t.el('#homeMigrate').disabled,true);
  const retry=t.el('#homeRescan').onclick();
  t.response(4,{ok:true,sources:[{name:'codex',available:true,session_count:2}]});
  await retry;
  assert.equal(t.el('#sourceStartupStatus').textContent,'');
  assert.equal(t.el('#homeMigrate').disabled,false);
  assert.equal(t.el('#sourceCards').children.length,1);
  assert.equal(t.requests.length,5); // Opening History canceled the deep link even after returning Home.
});

test('source scan failure leaves directory settings available and saving recovers startup',async()=>{
  const t=setup({search:'?document=startup-evidence'});
  const starting=t.app.init();
  t.response(0,catalogs.zh);t.response(1,catalogs.en);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.el('#homeConfigure').disabled,true);
  t.response(2,{ok:false,error:'source scan failed'},503);await starting;
  assert.equal(t.el('#homeConfigure').disabled,false);
  assert.equal(t.el('#btnEnvironment').disabled,false);
  assert.equal(t.el('#btnSessions').disabled,true);
  const opening=t.el('#homeConfigure').onclick();
  assert.equal(t.app.workflow.page,'environment');
  assert.equal(t.requests[3].url,'/api/environment');
  t.response(3,{ok:true,system:'fixture',data_root:'/fixture'});await opening;
  t.el('#deviceAgent').value='codex';t.el('#deviceHome').value='/fixture/codex';
  const saving=t.el('#saveDeviceHome').onclick();
  assert.equal(t.requests[4].url,'/api/device-home');
  t.response(4,{ok:true,system:'fixture',data_root:'/fixture'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[5].url,'/api/sources');
  t.response(5,{ok:true,sources:[{name:'codex',available:true,session_count:1}]});
  await saving;
  assert.equal(t.app.workflow.page,'environment');
  assert.equal(t.el('#btnSessions').disabled,false);
  assert.equal(t.el('#sourceStartupStatus').textContent,'');
  assert.equal(t.requests.length,6);
});

test('startup still opens an evidence deep link when navigation was not changed',async()=>{
  const t=setup({search:'?document=startup-evidence'});
  const starting=t.app.init();
  t.response(0,catalogs.zh);t.response(1,catalogs.en);
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  await tick();
  t.response(2,{ok:true,sources:[]});await tick();
  assert.equal(t.requests[3].url,'/api/corpus');
  t.response(3,{ok:true});await tick();
  assert.equal(t.requests[4].url,'/api/job');
  t.response(4,{ok:true});await tick();
  assert.match(t.requests[5].url,/^\/api\/document\?key=startup-evidence/);
  t.response(5,{ok:true,conversation:{turns:[]}});
  await starting;
  assert.equal(t.app.workflow.page,'corpus');
});

test('loading another page keeps selections and discards overlapping sessions', async()=>{
  const t=setup();
  const loading=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'}],has_more:true});
  await loading;
  t.app.selectAll('sessions',true);
  const more=t.el('#list').children[1].onclick();
  assert.match(t.requests[1].url,/offset=1$/);
  t.response(1,{ok:true,sessions:[{id:'a'},{id:'b'}],has_more:false});
  await more;
  assert.deepEqual([...t.app.state.sessions].map(row=>row.id),['a','b']);
  assert.deepEqual([...t.app.selections.sessions.selected],['a']);
});

test('loading more preserves existing rows and appends only new IDs', async()=>{
  const t=setup();
  const first=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'},{id:'b'}],has_more:true});
  await first;
  const box=t.el('#list');
  const [a,b,button]=box.children;
  t.app.selectAll('sessions',true);
  box.scrollTop=42;
  const more=button.onclick();
  t.response(1,{ok:true,sessions:[{id:'b'},{id:'c'},{id:'c'}],has_more:true});
  await more;
  assert.equal(box.children[0],a);
  assert.equal(box.children[1],b);
  assert.equal(box.children[3],button);
  assert.deepEqual([...t.app.state.sessions].map(row=>row.id),['a','b','c']);
  assert.deepEqual([...t.app.selections.sessions.selected],['a','b']);
  assert.equal(box.scrollTop,42);
  const last=button.onclick();
  assert.match(t.requests[2].url,/offset=5$/);
  t.response(2,{ok:true,sessions:[{id:'c'},{id:'d'}],has_more:false});
  await last;
  assert.deepEqual(box.children.map(row=>row.dataset.id),['a','b','c','d']);
  assert.equal(box.children[0],a);
});

test('selection refresh avoids unchanged row writes but updates transfer state',async()=>{
  const t=setup();
  const initial=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'},{id:'b'}]});
  await initial;
  const row=t.app.selections.sessions.inputs.get('a');
  const writes=[];
  for (const name of ['checked','disabled']){
    let value=row[name];
    Object.defineProperty(row,name,{get:()=>value,set(next){writes.push([name,next]);value=next;}});
  }
  t.app.updateActions();
  assert.deepEqual(writes,[]);
  t.app.selectAll('sessions',true);
  assert.deepEqual(writes.splice(0),[['checked',true]]);
  t.app.state.transferring=true;
  t.app.updateActions();
  t.app.state.transferring=false;
  t.app.updateActions();
  assert.deepEqual(writes,[['disabled',true],['disabled',false]]);
});

test('a pending load-more completes after a language redraw replaces its button',async()=>{
  const t=setup();
  const first=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'}],has_more:true});
  await first;
  const box=t.el('#list');
  const oldButton=box.children.at(-1);
  const pending=oldButton.onclick();
  t.app.setLang('en');
  assert.notEqual(box.children.at(-1),oldButton);
  const translatedButton=box.children.at(-1);
  assert.equal(translatedButton.disabled,true);
  await translatedButton.onclick();
  assert.equal(t.requests.length,2);
  t.response(1,{ok:true,sessions:[{id:'b'}],has_more:false});
  await pending;
  assert.deepEqual(box.children.map(row=>row.dataset.id),['a','b']);
});
test('a failed page can be retried using the translated button',async()=>{
  const t=setup();
  const first=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'first'}],has_more:true,page_token:'same'});
  await first;
  const box=t.el('#list');
  const pending=box.children.at(-1).onclick();
  t.app.setLang('en');
  const translated=box.children.at(-1);
  assert.equal(translated.disabled,true);
  t.requests[1].reject(new Error('network interrupted'));await pending;
  assert.equal(translated.disabled,false);
  assert.equal(box.children[0].dataset.id,'first');
  const retry=translated.onclick();
  assert.equal(t.requests[2].url,t.requests[1].url);
  t.response(2,{ok:true,sessions:[{id:'retried'}],has_more:true,page_token:'next'});
  await retry;
  assert.equal(translated.disabled,false);
  assert.deepEqual(box.children.slice(0,-1).map(row=>row.dataset.id),['first','retried']);
});
test('a stale pagination failure cannot unlock the current filter page',async()=>{
  const t=setup();
  const initial=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'old'}],has_more:true});await initial;
  const box=t.el('#list');
  const oldPage=box.children.at(-1).onclick();
  t.el('#q').value='new';
  const filtered=t.app.loadSessions();
  t.response(2,{ok:true,sessions:[{id:'new'}],has_more:true});await filtered;
  const current=box.children.at(-1).onclick();
  t.app.setLang('en');
  t.requests[1].reject(new Error('outdated failure'));await oldPage;
  assert.equal(box.children.at(-1).disabled,true);
  assert.equal(t.el('#toast').children.length,0);
  t.response(3,{ok:true,sessions:[{id:'newer'}]});await current;
  assert.deepEqual(box.children.map(row=>row.dataset.id),['new','newer']);
});
test('home opens unreadable sessions, keeps pagination filtered and ignores an old page after clearing',async()=>{
  const t=setup();
  const loading=t.app.loadSources();
  t.response(0,{ok:true,sources:[{name:'codex',available:true,session_count:10,unreadable_count:2}]});
  await loading;
  t.app.bind();
  t.el('#q').value='previous search';
  const button=t.el('#sourceCards').children[0].children.at(-1);
  assert.match(button.textContent,/查看读取受限/);
  const filtered=button.onclick();
  assert.equal(t.el('#unreadableOnly').checked,true);
  assert.equal(t.el('#refreshUnreadable').hidden,false);
  assert.match(t.requests[1].url,/agent=codex&q=&unreadable=1$/);
  t.response(1,{ok:true,sessions:[{id:'broken',readable:false,error:'Unreadable <fixture>'}],has_more:true,page_token:'filtered'});
  await filtered;
  const blocked=t.el('#list').children[0];
  assert.equal(blocked.children[0].disabled,true);
  assert.equal(t.el('#batchMigrate').disabled,true);
  blocked.onclick();
  assert.match(t.el('#content').innerHTML,/Unreadable &lt;fixture&gt;/);
  assert.equal(t.requests.length,2);
  const more=t.el('#list').children.at(-1).onclick();
  assert.match(t.requests[2].url,/offset=1&page_token=filtered&unreadable=1$/);
  const normal=t.el('#unreadableOnly').onchange({target:{checked:false}});
  assert.equal(t.el('#refreshUnreadable').hidden,true);
  assert.doesNotMatch(t.requests[3].url,/unreadable=/);
  t.response(3,{ok:true,sessions:[{id:'healthy',readable:true}],has_more:false});
  await normal;
  t.response(2,{ok:true,sessions:[{id:'old',readable:false}],has_more:false});
  await more;
  assert.deepEqual(t.el('#list').children.map(row=>row.dataset.id),['healthy']);
  const again=t.el('#unreadableOnly').onchange({target:{checked:true}});
  t.response(4,{ok:true,sessions:[{id:'broken',readable:false}],has_more:false});
  await again;
  const refresh=t.el('#refreshUnreadable').onclick();
  assert.match(t.requests[5].url,/unreadable=1$/);
  t.response(5,{ok:true,sessions:[],has_more:false});
  await refresh;
  assert.match(t.el('#list').innerHTML,/没有符合筛选条件的受限会话/);
});
test('clear session filter cancels queued typing, keeps restrictions, and ignores stale pagination',async()=>{
  const t=setup();t.app.state.source='codex';t.app.state.unreadableOnly=true;t.app.bind();
  const query=t.el('#q'), clear=t.el('#clearSessionFilter');
  assert.equal(clear.hidden,true);
  query.value='old';
  const first=t.app.loadSessions();
  assert.equal(clear.hidden,false);
  t.response(0,{ok:true,sessions:[{id:'old'}],has_more:true,page_token:'first'});await first;
  const more=t.el('#list').children.at(-1).onclick();
  query.value='wen';
  query.oninput({isComposing:true});assert.equal(t.timers.size,0);
  query.value='文件';
  query.oninput({isComposing:false});assert.equal(t.timers.size,1);
  const clearing=clear.onclick();
  assert.equal(t.timers.size,0);
  assert.equal(t.document.activeElement,query);
  assert.equal(query.value,'');
  assert.equal(clear.hidden,true);
  assert.equal(t.requests[2].url,'/api/sessions?agent=codex&q=&unreadable=1');
  t.response(2,{ok:true,sessions:[{id:'fresh',readable:false}]});await clearing;
  t.response(1,{ok:true,sessions:[{id:'stale'}],restart_required:true});await more;
  assert.deepEqual(t.el('#list').children.map(row=>row.dataset.id),['fresh']);
  clear.onclick();assert.equal(t.requests.length,3);
});
test('a changed pagination snapshot reloads rather than appending a shifted page',async()=>{
  const t=setup();t.app.state.source='codex';t.el('#q').value='same filter';
  const first=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'},{id:'b'}],has_more:true,page_token:'original'});
  await first;
  const more=t.el('#list').children.at(-1).onclick();
  assert.match(t.requests[1].url,/q=same%20filter&offset=2&page_token=original$/);
  t.response(1,{ok:true,sessions:[],has_more:false,restart_required:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[2].url,'/api/sessions?agent=codex&q=same%20filter');
  t.response(2,{ok:true,sessions:[{id:'b'},{id:'c'}],has_more:false});
  await more;
  assert.deepEqual([...t.app.state.sessions].map(row=>row.id),['b','c']);
  assert.equal(t.app.state.nextPage,null);
});

test('an old load-more response never appends or restarts after switching filters',async()=>{
  for(const restart_required of [false,true]){
    for(const oldFirst of [false,true]){
      const t=setup();t.app.state.source='codex';t.el('#q').value='old';
      const first=t.app.loadSessions();
      t.response(0,{ok:true,sessions:[{id:'a'}],has_more:true,page_token:'old'});
      await first;
      const more=t.el('#list').children.at(-1).onclick();
      t.el('#q').value='new';
      const latest=t.app.loadSessions();
      const completeOld=async()=>{t.response(1,{ok:true,sessions:[{id:'stale'}],restart_required});await more;};
      const completeNew=async()=>{t.response(2,{ok:true,sessions:[{id:'current'}],has_more:true,page_token:'new'});await latest;};
      if(oldFirst){await completeOld();await completeNew();}
      else {await completeNew();await completeOld();}
      assert.deepEqual([...t.app.state.sessions].map(row=>row.id),['current']);
      assert.equal(t.app.state.nextPage.token,'new');
      assert.equal(t.requests.length,3);
    }
  }
});

test('a late session-list response cannot replace the newly selected source',async()=>{
  const t=setup();
  const old=t.app.loadSessions();
  t.app.state.source='codex';
  const latest=t.app.loadSessions();
  t.response(1,{ok:true,sessions:[{id:'new',title:'new',turns:1}]});
  await latest;
  t.response(0,{ok:true,sessions:[{id:'old',title:'old',turns:1}]});
  await old;
  assert.equal(t.app.state.sessions[0].id,'new');
});

test('migration waits for preview, carries token, and cancellation never writes',async()=>{
  const t=setup({automaticPreview:false});
  t.app.state.current={source:'codex',id:'s'};
  t.app.state.target='claude';
  const pending=t.app.doTransfer();
  assert.equal(t.requests[0].url,'/api/preview');
  assert.equal(t.requests.length,1);
  await t.app.doTransfer();assert.equal(t.requests.length,1);
  t.response(0,{ok:true,token:'source-hash',target:'claude',blockers:[],warnings:[],dropped:[{item:'image',count:1}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[1].url,'/api/transfer');
  assert.equal(JSON.parse(t.requests[1].options.body).preview_token,'source-hash');
  t.response(1,{ok:false,error:'source changed'},400);await pending;
  assert.equal(t.app.state.transferring,false);
  const canceled=setup({confirmed:false});
  canceled.app.state.current={source:'codex',id:'s'};
  await canceled.app.doTransfer();
  assert.equal(canceled.previews.length,1);
  assert.equal(canceled.requests.length,0);
  assert.equal(canceled.app.state.transferring,false);
});

test('a preview blocker prevents the write and community sources cannot be stored natively',async()=>{
  const t=setup({automaticPreview:false});t.app.state.current={source:'sample',id:'s'};
  t.app.state.source='sample';
  t.app.state.sources=[{name:'sample',community:true,can_write:false}];
  t.app.updateActions();assert.equal(t.el('#btnStore').disabled,true);
  const pending=t.app.doTransfer();
  t.response(0,{ok:true,target:'claude',blockers:['truncated source'],token:'blocked'});
  await pending;
  assert.equal(t.requests.length,1);
  assert.match(t.el('#toast').children[0].textContent,/truncated source/);
});

test('a late detail response cannot enable migration after changing sources',async()=>{
  const t=setup();
  const old=t.app.openSession({id:'old'});
  t.app.state.source='codex';
  const list=t.app.loadSessions();
  t.response(1,{ok:true,sessions:[]});
  await list;
  t.response(0,{ok:true,info:{title:'old',stats:{}},turns:[]});
  await old;
  assert.equal(t.app.state.current,null);
  assert.equal(t.el('#btnGo').disabled,true);
  assert.equal(t.el('#btnMd').disabled,true);
});

test('rapid detail selections keep the newest conversation',async()=>{
  const t=setup();
  const old=t.app.openSession({id:'old'});
  const latest=t.app.openSession({id:'new'});
  t.response(1,{ok:true,info:{title:'new',stats:{}},turns:[]});
  await latest;
  t.response(0,{ok:true,info:{title:'old',stats:{}},turns:[]});
  await old;
  assert.equal(t.app.state.current.id,'new');
  assert.equal(t.app.state.current.source,'workbuddy');
});

test('transfer captures the selected source and cannot be submitted twice',async()=>{
  const t=setup();
  t.app.state.current={id:'selected',source:'codex'};
  const first=t.app.doTransfer();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(JSON.parse(t.requests[0].options.body).source,'codex');
  const detail=t.app.openSession({id:'other'});
  t.response(1,{ok:true,info:{title:'other',stats:{}},turns:[]});
  await detail;
  assert.equal(t.el('#btnGo').disabled,true);
  await t.app.doTransfer();
  assert.equal(t.requests.length,2);
  t.response(0,{ok:false,error:'simulated failure'},409);
  await first;
  assert.equal(t.app.state.transferring,false);
  assert.equal(t.el('#btnGo').disabled,false);
});

test('export failure is shown to the user and does not reject the event handler',async()=>{
  const t=setup();
  t.app.bind();
  t.app.state.current={id:'selected',source:'codex',title:'selected'};
  const exporting=t.el('#btnMd').onclick();
  assert.equal(JSON.parse(t.requests[0].options.body).source,'codex');
  t.requests[0].reject(new Error('offline'));
  await exporting;
  assert.match(t.el('#toast').children[0].textContent,/offline/);
});

test('source tabs and only supported writable targets are offered',()=>{
  const t=setup();
  t.app.buildTabs();
  assert.deepEqual(t.el('#tabs').children.map(x=>x.textContent),
    ['WorkBuddy','WorkBuddy AI (International)','DeepSeek Harness','CodeBuddy','Claude Code','Claude Agent SDK','OpenAI Codex','Tencent Yuanbao','Gemini CLI','Google Antigravity','Gemini Apps','Grok Build','DeepSeek Harness · SQLite']);
  t.app.state.source='dsh';
  t.app.buildTarget();
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','claude','codex']);
  t.app.state.sources=[{name:'codex',can_write:false}];
  t.app.buildTarget();
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','claude']);
  t.app.state.source='codex';
  t.app.state.sources=[];
  t.app.buildTarget();
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','dsh','claude']);
});

test('international WorkBuddy stays separate and selects its cross-system counterpart',()=>{
  const t=setup();
  t.app.state.sources=[{name:'workbuddy_ai',label:'WorkBuddy AI (International)',can_write:true,
    home:'/fixture/.workbuddy-ai/user-example-personal/projects',read_note:'international file support'},
    {name:'windows_workbuddy_ai',label:'Windows · WorkBuddy AI (International)',can_write:false}];
  t.app.state.source='windows_workbuddy_ai';
  t.app.buildTabs();t.app.buildTarget();
  assert.equal(t.app.state.target,'workbuddy_ai');
  assert.ok(t.el('#target').children.some(x=>x.value==='workbuddy'));
  assert.ok(!t.el('#target').children.some(x=>x.value==='windows_workbuddy_ai'));
  t.app.state.source='workbuddy_ai';t.app.buildTabs();t.app.buildTarget();
  assert.match(t.el('#sourceNote').textContent,/international file support/);
  assert.match(t.el('#sourceNote').textContent,/user-example-personal/);
  assert.ok(!t.el('#target').children.some(x=>x.value==='workbuddy_ai'));
});

test('SDK selection shows shared-storage attribution and offers only writable targets',()=>{
  const t=setup();
  t.app.state.source='claude_sdk';
  t.app.buildTabs();
  t.app.buildTarget();
  assert.match(t.el('#sourceNote').textContent,/共用会话存储/);
  assert.equal(t.el('#sourceNote').style.display,'');
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','dsh','claude','codex']);
  t.app.state.source='claude';
  t.app.buildTabs();
  assert.equal(t.el('#sourceNote').style.display,'none');
});

test('Windows sources appear separately with paths and never become writable targets',()=>{
  const t=setup();
  t.app.state.sources=[{name:'windows_codex',label:'Windows · OpenAI Codex',can_write:false,
    home:'/media/Win/Users/A/.codex/sessions',read_note:'Windows 只读来源'}];
  t.app.state.source='windows_codex';
  t.app.buildTabs();
  t.app.buildTarget();
  assert.equal(t.el('#tabs').children.length,14);
  assert.equal(t.el('#tabs').children.at(-1).textContent,'Windows · OpenAI Codex');
  assert.match(t.el('#sourceNote').textContent,/\/media\/Win/);
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','dsh','claude','codex']);
  assert.equal(t.app.state.target,'codex');
});

test('same-app Windows import needs a project and captures selection without duplicate submission',async()=>{
  const t=setup();
  t.app.state.source='windows_claude_sdk';
  t.app.state.current={source:'windows_claude_sdk',id:'sdk-session'};
  t.app.updateActions();
  assert.equal(t.el('#btnImport').style.display,'');
  assert.equal(t.el('#btnImport').disabled,true);
  t.el('#cwd').value='/home/alice/project';
  t.el('#importId').value='new-sdk';
  t.app.updateActions();
  assert.equal(t.el('#btnImport').disabled,false);
  const importing=t.app.doImportWindows();
  await new Promise(resolve=>setImmediate(resolve));
  const payload=JSON.parse(t.requests[0].options.body);
  assert.equal(t.requests[0].url,'/api/import-windows');
  assert.equal(payload.source,'windows_claude_sdk');
  assert.equal(payload.cwd,'/home/alice/project');
  assert.equal(payload.session_id,'new-sdk');
  assert.equal('target' in payload,false);
  await t.app.doImportWindows();
  assert.equal(t.requests.length,1);
  t.response(0,{ok:true,to:{source:'claude_sdk',id:'new-sdk',native_id:'new-sdk',path:'/tmp/native.jsonl'},
                  notes:['共享存储'],resume_command:''});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,sources:[]});
  await importing;
  assert.equal(t.app.state.transferring,false);
  assert.match(t.el('#importResult').children[0].textContent,/Claude Agent SDK/);
  assert.equal(t.el('#importResult').children[1].textContent,'查看 Ubuntu 会话');
  assert.equal(t.el('#importResult').style.display,'');
});

test('Windows import failure releases buttons and displays the backend reason',async()=>{
  const t=setup();
  t.app.state.source='windows_codebuddy';
  t.app.state.current={source:'windows_codebuddy',id:'ide:0:session'};
  t.el('#cwd').value='/home/alice/project';
  t.app.updateActions();
  const importing=t.app.doImportWindows();
  await new Promise(resolve=>setImmediate(resolve));
  t.response(0,{ok:false,error:'先创建原生工作区'},400);
  await importing;
  assert.equal(t.app.state.transferring,false);
  assert.equal(t.el('#btnImport').disabled,false);
  assert.match(t.el('#toast').children[0].textContent,/原生工作区/);
});

test('Ubuntu export requires both Windows cwd and accessible mount path and captures the request',async()=>{
  const t=setup();
  t.app.state.sources=[{name:'codex',native_export:true}];
  t.app.state.source='codex';
  t.app.state.current={source:'codex',id:'local'};
  t.el('#cwd').value='D:\\project';
  t.app.updateActions();
  assert.equal(t.el('#projectPath').style.display,'');
  assert.equal(t.el('#btnImport').disabled,true);
  t.el('#projectPath').value='/mnt/data/project';
  t.app.updateActions();
  const pending=t.app.doImportWindows();
  await new Promise(resolve=>setImmediate(resolve));
  await t.app.doImportWindows();
  assert.equal(t.requests.length,1);
  assert.equal(t.requests[0].url,'/api/export-windows');
  const body=JSON.parse(t.requests[0].options.body);
  assert.equal(body.cwd,'D:\\project');
  assert.equal(body.project_path,'/mnt/data/project');
  t.app.state.source='claude';
  t.response(0,{ok:true,target_os:'Windows',to:{source:'windows_codex',id:'new',native_id:'new',path:'/mnt/windows/session'},notes:[]});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,sources:[]});
  await pending;
  assert.equal(t.el('#importResult').children[1].textContent,'查看 Windows 会话');
  assert.match(t.el('#importResult').children[0].textContent,/OpenAI Codex/);
});

test('Windows imports Ubuntu sources into local counterpart without a mount-path field',async()=>{
  const t=setup();
  t.app.state.source='ubuntu_codex';
  t.app.state.sources=[{name:'ubuntu_codex',label:'Ubuntu · OpenAI Codex',can_write:false}];
  t.app.state.current={source:'ubuntu_codex',id:'backup'};
  t.el('#cwd').value='D:\\project';
  t.app.buildTarget();
  assert.equal(t.app.state.target,'codex');
  assert.equal(t.el('#projectPath').style.display,'none');
  const pending=t.app.doImportWindows();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.requests[0].url,'/api/import-ubuntu');
  assert.equal('project_path' in JSON.parse(t.requests[0].options.body),false);
  t.response(0,{ok:false,error:'目标会话 ID 已存在'},409);
  await pending;
  assert.equal(t.app.state.transferring,false);
  assert.match(t.el('#toast').children[0].textContent,/ID 已存在/);
});

test('generic conversion on Ubuntu uses the accessible project path rather than the Windows cwd',async()=>{
  const t=setup();
  t.app.state.source='codex';
  t.app.state.target='claude';
  t.app.state.sources=[{name:'codex',native_export:true}];
  t.app.state.current={source:'codex',id:'s'};
  t.el('#cwd').value='D:\\project';
  t.el('#projectPath').value='/mnt/data/project';
  t.app.updateActions();
  const pending=t.app.doTransfer();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(JSON.parse(t.requests[0].options.body).cwd,'/mnt/data/project');
  t.response(0,{ok:false,error:'fixture error'},400);
  await pending;
});

test('storing captures the selected source and package restore captures local cwd with duplicate protection',async()=>{
  const t=setup();
  t.app.state.current={source:'codex',id:'s'};
  t.app.updateActions();
  const storing=t.app.storeCurrent();
  await t.app.storeCurrent();
  assert.equal(t.requests.length,1);
  assert.equal(t.requests[0].url,'/api/store-session');
  assert.equal(JSON.parse(t.requests[0].options.body).source,'codex');
  t.response(0,{ok:true,path:'/storage/codex/p.zip',manifest:{agent:'codex'}});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,packages:[],root:'/storage'});
  await storing;
  assert.equal(t.el('#storagePanel').style.display,'');
  assert.match(t.el('#storageResult').textContent,/p.zip/);
  t.el('#packagePath').value='/storage/codex/p.zip';
  t.el('#restoreCwd').value='/home/a/project';
  const restoring=t.app.restoreStored();
  await new Promise(resolve=>setImmediate(resolve));
  await t.app.restoreStored();
  assert.equal(t.requests.length,3);
  assert.equal(t.requests[2].url,'/api/restore-session');
  assert.equal(JSON.parse(t.requests[2].options.body).cwd,'/home/a/project');
  t.response(2,{ok:false,error:'checksum failure'},400);
  await restoring;
  assert.equal(t.el('#restorePackage').disabled,false);
  assert.match(t.el('#toast').children[0].textContent,/checksum failure/);
});

test('skill storage captures agent, full directory and restore destination without duplicate submission',async()=>{
  const t=setup();
  t.app.buildSkillAgents();
  t.el('#skillAgent').value='codex';
  t.el('#skillPath').value='/source/skill';
  t.el('#skillStorageRoot').value='/usb/storage';
  const storing=t.app.storeSelectedSkill();
  await t.app.storeSelectedSkill();
  assert.equal(t.requests.length,1);
  assert.equal(t.requests[0].url,'/api/store-skill');
  assert.equal(JSON.parse(t.requests[0].options.body).path,'/source/skill');
  t.response(0,{ok:true,path:'/usb/storage/skill.zip',manifest:{skill:{name:'sample'},excluded:['.env']}});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,packages:[],root:'/usb/storage'});
  await storing;
  assert.match(t.el('#skillResult').textContent,/\.env/);
  t.el('#skillPackage').value='/usb/storage/skill.zip';
  t.el('#skillTargetAgent').value='claude';
  t.el('#targetSkillsDir').value='/target/skills';
  t.el('#skillName').value='copy';
  const restoring=t.app.restoreSelectedSkill();
  await t.app.restoreSelectedSkill();
  assert.equal(t.requests.length,3);
  const payload=JSON.parse(t.requests[2].options.body);
  assert.equal(payload.agent,'claude');
  assert.equal(payload.skills_dir,'/target/skills');
  assert.equal(payload.name,'copy');
  t.response(2,{ok:false,error:'已有同名 Skill'},409);
  await restoring;
  assert.equal(t.el('#restoreSkill').disabled,false);
  assert.match(t.el('#toast').children[0].textContent,/同名/);
});

test('unreadable source rows show the error and disable export and migration',async()=>{
  const t=setup();
  t.app.state.current={id:'old',source:'workbuddy'};
  await t.app.openSession({id:'compressed',readable:false,error:'install zstandard'});
  assert.equal(t.requests.length,0);
  assert.equal(t.app.state.current,null);
  assert.equal(t.el('#btnGo').disabled,true);
  assert.equal(t.el('#btnMd').disabled,true);
  assert.match(t.el('#content').innerHTML,/install zstandard/);
});

test('a truncated conversation can be exported but cannot be migrated',async()=>{
  const t=setup();
  const opening=t.app.openSession({id:'large'});
  t.response(0,{ok:true,info:{title:'large',truncated:true,stats:{}},turns:[]});
  await opening;
  assert.equal(t.el('#btnGo').disabled,true);
  assert.equal(t.el('#btnMd').disabled,false);
  await t.app.doTransfer();
  assert.equal(t.requests.length,1);
});


test('exit waits for active transfers, suppresses duplicate requests and reports failures',async()=>{
  const t=setup();
  t.app.bind();
  t.app.state.transferring=true;
  await t.el('#btnExit').onclick();
  assert.equal(t.requests.length,0);
  t.app.state.transferring=false;
  const failing=t.el('#btnExit').onclick();
  await t.el('#btnExit').onclick();
  assert.equal(t.requests.length,1);
  assert.equal(t.requests[0].url,'/api/shutdown');
  assert.equal(t.requests[0].options.method,'POST');
  t.requests[0].reject(new Error('offline'));
  await failing;
  assert.equal(t.el('#btnExit').disabled,false);
  assert.match(t.el('#toast').children[0].textContent,/退出失败/);
  const exiting=t.el('#btnExit').onclick();
  await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true});
  await exiting;
  assert.equal(t.el('#btnExit').disabled,true);
});


test('session checkboxes select only readable rows, support partial selection and reset on filtering',async()=>{
  const t=setup();
  const loading=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a',title:'A'},{id:'b',title:'B'},{id:'bad',readable:false}]});
  await loading;
  t.app.selectAll('sessions',true);
  assert.deepEqual([...t.app.selections.sessions.selected],['a','b']);
  assert.equal(t.el('#selectAllSessions').checked,true);
  const input=t.app.selections.sessions.inputs.get('a');
  input.checked=false;input.onchange();
  assert.equal(t.el('#selectAllSessions').indeterminate,true);
  assert.equal(t.app.selections.sessions.inputs.get('bad').disabled,true);
  const filtering=t.app.loadSessions();
  assert.equal(t.app.selections.sessions.selected.size,0);
  assert.equal(t.el('#storeSessions').disabled,true);
  t.response(1,{ok:true,sessions:[]});await filtering;
});

test('batch conversation storage captures source and destination, continues failures and prevents duplicates',async()=>{
  const t=setup();
  const loading=t.app.loadSessions();
  t.response(0,{ok:true,sessions:[{id:'a'},{id:'b'}]});await loading;
  t.app.selectAll('sessions',true);
  t.el('#storageRoot').value='/usb/storage';
  const storing=t.app.storeBatch('sessions');
  await t.app.storeBatch('sessions');
  assert.equal(t.requests.length,2);
  t.app.state.source='codex';t.el('#storageRoot').value='/other';
  t.response(1,{ok:false,error:'exists'},409);
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(t.requests[2].options.body),{source:'workbuddy',id:'b',storage:'/usb/storage'});
  t.response(2,{ok:true,path:'/usb/b.zip'});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(3,{ok:true,packages:[],root:'/other'});await storing;
  assert.equal(t.app.state.transferring,false);
  assert.deepEqual([...t.app.selections.sessions.selected],['a']);
  assert.match(t.el('#storageResult').textContent,/成功 1 项，失败 1 项/);
  assert.match(t.el('#storageResult').textContent,/exists/);
});

test('Skill select all saves each readable directory and clears successful selections',async()=>{
  const t=setup();t.el('#skillAgent').value='codex';
  const loading=t.app.loadSkills();
  t.response(0,{ok:true,skills:[{name:'A',path:'/a'},{name:'B',path:'/b'},{name:'bad',path:'/bad',readable:false}]});
  await loading;t.app.selectAll('skills',true);
  assert.equal(t.app.selections.skills.selected.size,2);
  const storing=t.app.storeBatch('skills');
  t.response(1,{ok:true,path:'/a.zip'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(t.requests[2].options.body),{agent:'codex',path:'/b',storage:null});
  t.response(2,{ok:true,path:'/b.zip'});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(3,{ok:true,packages:[],root:'/storage'});await storing;
  assert.equal(t.app.selections.skills.selected.size,0);
  assert.equal(t.el('#storeSkills').disabled,true);
});

test('late Skill scans cannot overwrite the latest directory and its selections',async()=>{
  const t=setup();t.el('#skillAgent').value='codex';
  const old=t.app.loadSkills();t.el('#skillsDir').value='/new';
  const latest=t.app.loadSkills();
  t.response(1,{ok:true,skills:[{path:'/new/skill',name:'new'}]});await latest;
  t.app.selectAll('skills',true);
  t.response(0,{ok:true,skills:[{path:'/old/skill',name:'old'}]});await old;
  assert.deepEqual([...t.app.selections.skills.selected],['/new/skill']);
});

// ---------- 界面语言 ----------
function translationStrings(source){
  const strings=[];
  for(const m of source.matchAll(/\btr\(\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")/g)){
    strings.push(vm.runInNewContext(m[1]));
  }
  return strings;
}

test('translation coverage recognizes both quote styles and escaped literals',()=>{
  assert.deepEqual(translationStrings(`tr('中文'); tr("英文"); tr('换行\\n正文'); tr('单\\'引号');`),
    ['中文','英文','换行\n正文',"单'引号"]);
});

test('locale keys and placeholders match and every explicit UI key exists', () => {
  assert.deepEqual(Object.keys(catalogs.zh).sort(),Object.keys(catalogs.en).sort());
  for(const key of Object.keys(catalogs.zh)){
    assert.match(key,/^(ui|msg|err)\.[a-z][a-z0-9_]*$/);
    assert.doesNotMatch(key,/\.message(?:_\d+)?$/);
    const slots=text=>(text.match(/\{\w+\}/g)||[]).sort();
    assert.deepEqual(slots(catalogs.zh[key]),slots(catalogs.en[key]),key);
  }
  const keys=[...translationStrings(script),...Array.from(html.matchAll(/data-i18n(?:-(?:title|placeholder|aria-label))?="([^"]+)"/g),m=>m[1])];
  for(const key of keys)assert.ok(Object.hasOwn(catalogs.en,key),key);
  assert.doesNotMatch(script,/EN_PATTERNS|EN_SERVER|const EN\b/);
});

test('same-native-ID rollouts remain separate selections and open the chosen selector',async()=>{
  const t=setup();t.app.state.source='codex';t.app.state.listRequest=1;
  const rows=['first','second'].map((name,index)=>({id:'native@'+name,native_id:'native',variant_count:2,
    title:'same title',turns:index+1,path:'/sessions/'+name+'.jsonl',updated:'today',size_str:'1 KB'}));
  t.app.state.sessions=rows;t.app.selections.sessions.rows=rows;
  t.app.renderList();
  for(const [index,element] of t.el('#list').children.entries()){
    assert.match(element.innerHTML,/同 ID 的 2 份记录/);
    assert.ok(element.innerHTML.includes(rows[index].path));
  }
  t.app.selectAll('sessions',true);
  assert.deepEqual([...t.app.selections.sessions.selected],['native@first','native@second']);
  const opened=t.app.openSession(rows[1]);
  assert.match(t.requests[0].url,/id=native%40second/);
  t.response(0,{ok:true,info:{title:'same title',stats:{}},turns:[]});
  await opened;
  assert.equal(t.app.state.current.id,'native@second');
});

test('English mode translates client strings and known server messages, and zh restores them', () => {
  const t = setup();
  assert.equal(t.app.getLang(), 'zh');
  t.app.state.sources = [{name: 'codex', label: 'OpenAI Codex', can_write: true, available: true}, {name: 'claude', label: 'Claude Code', can_write: true, available: true}];
  t.app.state.source = 'claude';
  t.app.buildTarget();
  assert.equal(t.el('#target').children[0].textContent.startsWith('迁移到 '), true);
  t.app.setLang('en');
  assert.equal(t.app.getLang(), 'en');
  assert.match(t.el('#target').children[0].textContent, /^Migrate to /);
  assert.equal(t.el('#btnLang').textContent, '中文');
  assert.equal(t.app.tr('ui.n_selected', {n: 3}), '3 selected');
  assert.equal(t.app.ts({code:'msg.request_body_too_large',params:{},fallback:'请求体过大'}), 'Request body too large');
  assert.equal(t.app.ts({code:'msg.unknown_block_kind',params:{kind:'foo'},fallback:'未知块 foo'}), 'Unknown block foo');
  assert.match(t.app.ts({code:'ui.the_sdk_and_claude_code_share_one_session_store_this_tab_shows_the_shared_record',params:{},fallback:'SDK 与 Claude Code 共用会话存储；此入口显示共享记录，无法仅凭日志确认创建者。'}), /^The SDK and Claude Code share/);
  assert.equal(t.app.ts('没收录的服务端消息'), '没收录的服务端消息');
  t.app.setLang('zh');
  assert.equal(t.el('#btnLang').textContent, 'English');
  assert.equal(t.app.tr('ui.n_selected', {n: 3}), '已选 3 项');
  assert.equal(t.app.ts({code:'msg.request_body_too_large',params:{},fallback:'请求体过大'}), '请求体过大');
});

test('switching language re-renders the session list and the open conversation without refetching', async () => {
  const t = setup();
  const loading = t.app.loadSessions();
  t.response(0, {ok: true, sessions: [{id: 'a', title: '', turns: 2, updated: 'now', size_str: '1 KB'}]});
  await loading;
  assert.match(t.el('#list').children[0].innerHTML, /未命名会话/);
  assert.match(t.el('#list').children[0].innerHTML, /2 轮/);
  const opening = t.app.openSession({id: 'a'});
  t.response(1, {ok: true, info: {title: '', source: 'codex', stats: {turns: 1, tool_call: 0, thinking: 0}, notes: ['预览描述文件转换效果，不会安装工具或执行历史调用。'], notes_messages:[{code:'msg.the_preview_describes_the_file_conversion_it_installs_no_tools_and_runs_no_histo',params:{},fallback:'预览描述文件转换效果，不会安装工具或执行历史调用。'}]},
    turns: [{role: 'user', blocks: []}]});
  await opening;
  const before = t.requests.length;
  t.app.setLang('en');
  assert.equal(t.requests.length, before);
  assert.match(t.el('#list').children[0].innerHTML, /Untitled session/);
  assert.match(t.el('#list').children[0].innerHTML, /2 turns/);
  const hero = t.el('#content').children[0].innerHTML;
  assert.match(hero, /Untitled session/);
  assert.match(hero, /Turns 1 · Tool calls 0 · Thinking 0/);
  assert.match(hero, /The preview describes the file conversion/);
  assert.equal(t.el('#content').children[1].children[0].children[1].children[0].innerHTML.includes('User'), true);
});

test('placeholder titles written by the backend follow the UI language', async () => {
  const t = setup();
  const loading = t.app.loadSessions();
  t.response(0, {ok: true, sessions: [
    {id: 'a', title: '未命名会话', title_message: {code: 'ui.untitled_session', params: {}}, turns: 1, updated: 'now', size_str: '1 KB'},
    {id: 'b', title: 'DSH 会话', title_message: {code: 'ui.dsh_session_title', params: {}}, turns: 1, updated: 'now', size_str: '1 KB'},
    {id: 'c', title: '我自己起的标题', turns: 1, updated: 'now', size_str: '1 KB'}]});
  await loading;
  t.app.setLang('en');
  const html = [0, 1, 2].map(i => t.el('#list').children[i].innerHTML).join('\n');
  assert.match(html, /Untitled session/);
  assert.match(html, /DSH session/);
  assert.match(html, /我自己起的标题/);
  assert.doesNotMatch(html, /未命名会话|DSH 会话/);
  assert.equal(t.app.sep(), ': ');
  t.app.setLang('zh');
  assert.equal(t.app.sep(), '：');
});

test('static bindings keep their keys when Chinese copy changes and do not touch user text',()=>{
  const t=setup();
  const label={dataset:{i18n:'ui.cross_device_conversation_storage'},textContent:'修改过的中文',getAttribute(){return null;}};
  const input={dataset:{},attrs:{'data-i18n-placeholder':'ui.search_title_directory_id',placeholder:'修改过的提示'},
    getAttribute(name){return this.attrs[name]??null;},setAttribute(name,value){this.attrs[name]=value;}};
  t.document.querySelectorAll=()=>[label,input];
  t.app.setLang('en');assert.equal(label.textContent,'Cross-device conversation storage');
  assert.equal(input.attrs.placeholder,'Search title / directory / id…');
  t.app.setLang('zh');assert.equal(label.textContent,'跨设备对话存储');
  assert.equal(t.app.ts('对话存储'),'对话存储');
});

test('user titles matching placeholders and object properties remain literal', async () => {
  const t = setup();
  const titles = ['未命名会话', 'DSH 会话', 'Claude 读取受限', 'CodeBuddy 会话', 'constructor', 'toString', '__proto__'];
  const loading = t.app.loadSessions();
  t.response(0, {ok: true, sessions: titles.map((title, i) =>
    ({id: String(i), title, turns: 1, updated: 'now', size_str: '1 KB'}))});
  await loading;
  t.app.setLang('en');
  titles.forEach((title, i) => assert.ok(t.el('#list').children[i].innerHTML.includes(title), title));
});

// ---------- 批量迁移 / 操作记录 / 脱敏 ----------
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('batch migration previews first, executes only after confirmation and sends the chosen options', async () => {
  const t = setup({confirmed: true});
  t.app.state.source = 'claude'; t.app.state.target = 'codex';
  t.app.selections.sessions.selected.add('a'); t.app.selections.sessions.selected.add('b');
  t.el('#redact').checked = true; t.el('#think').checked = false; t.el('#cwd').value = ' /work ';
  const run = t.app.doBatch();
  const dry = JSON.parse(t.requests[0].options.body);
  assert.equal(t.requests[0].url, '/api/batch');
  assert.deepEqual([dry.dry_run, dry.ids, dry.redact_secrets, dry.include_thinking, dry.cwd, dry.on_conflict], [true, ['a', 'b'], true, false, '/work', 'skip']);
  t.response(0, {ok: true, items: [{id: 'a', title: 'A', status: 'would-migrate'}, {id: 'b', title: 'B', status: 'skipped'}]});
  await flush();
  const live = JSON.parse(t.requests[1].options.body);
  assert.equal(live.dry_run, false);
  t.response(1, {ok: true, migrated: 1, skipped: 1, failed: 1, items: [{id: 'a', status: 'migrated'}, {id: 'c', title: 'C', status: 'failed', error: 'boom'}]});
  await flush();
  assert.equal(t.requests[2].url, '/api/sources');       // the source list is refreshed after writing
  t.response(2, {ok: true, sources: []});
  await run;
  assert.match(t.el('#importResult').textContent, /成功 1 项，跳过 1 项，失败 1 项/);
  assert.match(t.el('#importResult').textContent, /失败 C：boom/);
  assert.equal(t.app.selections.sessions.selected.size, 0);
  assert.equal(t.app.state.transferring, false);
});

test('declining the batch preview never writes, and nothing-to-do stops after the preview', async () => {
  let t = setup({confirmed: false});
  t.app.state.source = 'claude'; t.app.state.target = 'codex';
  t.app.selections.sessions.selected.add('a');
  let run = t.app.doBatch();
  t.response(0, {ok: true, items: [{id: 'a', title: 'A', status: 'would-migrate'}]});
  await run;
  assert.equal(t.requests.length, 1);
  assert.equal(t.app.state.transferring, false);
  t = setup({confirmed: true});
  t.app.state.source = 'claude'; t.app.state.target = 'codex';
  t.app.selections.sessions.selected.add('a');
  run = t.app.doBatch();
  t.response(0, {ok: true, items: [{id: 'a', status: 'skipped'}]});
  await run;
  assert.equal(t.requests.length, 1);
});

test('single transfer carries the redact option', async () => {
  const t = setup();
  t.app.state.current = {source: 'codex', id: 's'}; t.app.state.target = 'claude';
  t.el('#redact').checked = true;
  const pending = t.app.doTransfer();
  await flush();
  const body = JSON.parse(t.requests[0].options.body);
  assert.equal(body.redact_secrets, true);
  t.response(0, {ok: true, to: {source: 'claude', path: '/p'}});
  await pending;
});

test('history lists operations and undo asks for confirmation, then offers force only for kept files', async () => {
  const t = setup({confirmed: true});
  const refresh = t.app.refreshHistory();
  t.response(0, {ok: true, operations: [
    {id: 'op-1', time: '2026-10-09T01:02:03Z', kind: 'transfer', source: 'claude', target: 'codex', title: 'T', created: ['/a'], appended: [], undoable: true},
    {id: 'op-0', time: '2026-10-08T01:02:03Z', kind: 'transfer', source: 'claude', target: 'codex', title: 'old', created: ['/b'], appended: [], undoable: false, undone: {time: '2026-10-08T02:00:00Z'}}]});
  await refresh;
  const rows = t.el('#historyList').children;
  assert.equal(rows.length, 2);
  assert.equal(rows[0].children.length, 2);              // text + undo button
  assert.match(rows[1].children[0].textContent, /已于 .* 撤销/);
  assert.equal(rows[1].children.length, 1);              // already undone: no button
  const undo = rows[0].children[1].onclick();
  await flush();
  assert.equal(t.requests[1].url, '/api/undo');
  assert.deepEqual(JSON.parse(t.requests[1].options.body), {id: 'op-1'});
  t.response(1, {ok: true, removed: [], truncated: [], kept: [{path: '/a', reason: 'changed'}]});
  await flush();
  assert.deepEqual(JSON.parse(t.requests[2].options.body), {id: 'op-1', force: true});
  t.response(2, {ok: true, removed: ['/a'], truncated: [], kept: []});
  await flush();
  t.response(3, {ok: true, operations: []});
  await flush();
  t.response(4, {ok: true, sources: []});
  await undo;
  assert.match(t.el('#historyResult').textContent, /删除 1 个文件/);
});

test('history text uses textContent so session titles cannot inject markup', () => {
  const t = setup();
  t.app.renderHistory([{id: 'x', time: '2026-10-09T00:00:00Z', kind: 'transfer', source: 'claude', target: 'codex', title: '<img src=x onerror=alert(1)>', created: [], appended: []}]);
  const row = t.el('#historyList').children[0];
  assert.equal(row.children[0].textContent.includes('<img'), true);
  assert.equal(row.innerHTML, '');
});

test('secret-scan warnings from the server are translated', () => {
  const t = setup();
  t.app.setLang('en');
  const descriptor=(code)=>({code,params:{value:2,value2:'private key'},fallback:'changed Chinese copy'});
  assert.match(t.app.ts(descriptor('msg.detected_value_suspected_secrets_value2_migration_copies_them_into_the_target_app_unchange')),/Detected 2 suspected secrets/);
  assert.match(t.app.ts(descriptor('msg.detected_value_suspected_secrets_value2_writes_will_replace_them_with_redacted_type')),/replace them with \[REDACTED:type\]/);
  assert.match(t.app.ts(descriptor('msg.detected_value_suspected_secrets_value2_native_migration_copies_session_files_unchanged_an')),/native migration copies/);
});

test('structured nested warnings and unknown errors render without inspecting Chinese content',()=>{
  const t=setup();t.app.setLang('en');
  const nested={code:'msg.secret_count',params:{count:2,label:{code:'msg.secret_private_key',params:{},fallback:'改过的原文'}},fallback:'旧原文'};
  assert.equal(t.app.ts(nested),'Private key 2 occurrences');
  assert.equal(t.app.ts({code:'vendor.unknown',params:{},fallback:'vendor detail'}),'vendor detail');
  assert.equal(t.app.ts({code:'msg.secret_count',params:{},fallback:'incomplete descriptor'}),'incomplete descriptor');
  assert.throws(()=>t.app.tr('ui.missing_key'),/Unknown message code/);
});

test('locale loading uses local resources and rejects missing translations and parameter drift',async()=>{
  const t=setup();const runtime=vm.createContext({fetch:async url=>({ok:true,json:async()=>url.includes('.zh.')?catalogs.zh:catalogs.en})});
  vm.runInContext(i18nScript,runtime);await runtime.RelayI18n.load();
  assert.equal(runtime.RelayI18n.translate('en','msg.session_unreadable'),'Session cannot be read');
  assert.throws(()=>runtime.RelayI18n.configure(catalogs.zh,{}),/Locale keys differ/);
  assert.throws(()=>runtime.RelayI18n.configure(catalogs.zh,{...catalogs.en,'msg.secret_count':'{missing}'}),/Invalid locale entry/);
  runtime.fetch=async()=>({ok:false});await assert.rejects(runtime.RelayI18n.load(),/Cannot load locale/);
  assert.equal(t.app.ts('user supplied 中文'),'user supplied 中文');
});

test('task navigation shows one workspace, preserves selection and distinguishes saving from conversion', () => {
  const t=setup();t.app.bind();t.app.state.current={id:'selected',source:'codex'};
  t.app.showPage('home');
  assert.equal(t.el('#homePanel').style.display,'');assert.equal(t.el('#sessionsPanel').style.display,'none');
  t.el('#chooseToStore').onclick();
  assert.equal(t.app.workflow.page,'sessions');assert.equal(t.app.state.current.id,'selected');
  assert.equal(t.el('#migrationSetup').style.display,'none');assert.equal(t.el('#btnGo').style.display,'none');
  t.el('#btnSessions').onclick();
  assert.equal(t.el('#migrationSetup').style.display,'');assert.equal(t.el('#btnSessions')['aria-current'],'page');
  assert.equal(t.app.workflow.carrying,false);
  t.app.showPage('skills');
  assert.equal(t.el('#sessionsPanel').style.display,'none');assert.equal(t.el('#skillPanel').style.display,'');
});

test('a slow package listing cannot overwrite a newer storage root or select an unverified package', async () => {
  const t=setup();t.el('#storageRoot').value='/old';const old=t.app.refreshStorage();
  t.el('#storageRoot').value='/new';const latest=t.app.refreshStorage();
  t.response(1,{ok:true,packages:[{agent:'codex',path:'/new/p.zip',session:{title:'latest'}}]});await latest;
  t.response(0,{ok:true,packages:[{agent:'claude',path:'/old/p.zip'}]});await old;
  const row=t.el('#storageList').children[0];assert.match(row.children[0].textContent,/latest/);
  row.children[1].onclick();assert.equal(t.el('#packagePath').value,'/new/p.zip');
  assert.equal(t.el('#restoreCwd').value,''); // source cwd never becomes the default destination
});

test('restoring an independent copy previews the same new ID before writing, and cancellation never writes', async () => {
  const t=setup({automaticPreview:false,randomUUID:()=> 'new-id'});
  t.el('#restoreConflict').value='new';t.el('#packagePath').value='/p.zip';t.el('#restoreCwd').value='/local';
  const restoring=t.app.restoreStored();const plan=JSON.parse(t.requests[0].options.body);
  assert.equal(t.requests[0].url,'/api/preview');assert.equal(plan.session_id,'new-id');
  t.response(0,{ok:true,token:'copy-preview',blockers:[],target:'codex'});await flush();
  const write=JSON.parse(t.requests[1].options.body);
  assert.equal(write.session_id,'new-id');assert.equal(write.preview_token,'copy-preview');
  t.response(1,{ok:false,error:'目标会话 ID 已存在'},409);await restoring;
  assert.match(t.el('#restoreError').textContent,/创建独立副本/);
  const canceled=setup({confirmed:false,randomUUID:()=> 'copy'});
  canceled.el('#restoreConflict').value='new';canceled.el('#packagePath').value='/p.zip';canceled.el('#restoreCwd').value='/local';
  await canceled.app.restoreStored();assert.equal(canceled.requests.length,0);assert.equal(canceled.previews.length,1);
});

test('generic migration retains the sent ID and keeps a safe, translated result after navigation', async () => {
  const t=setup({randomUUID:()=> 'native-id'});t.app.state.current={id:'s',source:'codex'};
  t.app.state.target='claude';const migrating=t.app.doTransfer();await flush();
  const body=JSON.parse(t.requests[0].options.body);assert.equal(body.session_id,'native-id');
  assert.equal(JSON.parse(t.previews[0].options.body).session_id,'native-id');
  t.response(0,{ok:true,to:{source:'claude',path:'/new/<img>.jsonl',cwd:'/work'}});await migrating;
  assert.equal(t.app.workflow.result.result.to.native_id,'native-id');
  t.app.showPage('home');assert.equal(t.el('#operationResult').style.display,'');
  assert.match(t.el('#operationResult').children[1].children[1].textContent,/<img>/);
  t.app.setLang('en');assert.equal(t.el('#operationResult').children[0].textContent,'Session migrated');
  assert.equal(t.el('#operationResult').children[1].children[1].innerHTML,'');
});

test('export-to-package handoff uses the successfully exported directory without an implicit write', async () => {
  const t=setup();t.app.bind();t.app.corpusState.selected='draft';
  t.el('#confirmDraft').checked=true;t.el('#draftDirectory').value='C:\\reviewed';t.el('#draftMarkdown').value='reviewed text';
  const exporting=t.app.exportDraft();t.response(0,{ok:true,path:'C:\\reviewed\\release-check\\SKILL.md'});await exporting;
  assert.equal(t.el('#storeExportedDraft').style.display,'');t.el('#storeExportedDraft').onclick();
  assert.equal(t.app.workflow.page,'skills');assert.equal(t.el('#skillPath').value,'C:\\reviewed\\release-check');
  assert.equal(t.requests.length,2);assert.match(t.requests[1].url,/^\/api\/stored-skills/);
  assert.equal(t.requests.some(r=>r.url==='/api/store-skill'),false);
  t.response(1,{ok:true,packages:[],root:'/storage'});await flush();
});

test('Yuanbao offers export import and migration out without native or Skill targets',()=>{
  const t=setup();t.app.state.source='yuanbao';t.app.buildTabs();t.app.buildTarget();t.app.buildSkillAgents();
  assert.equal(t.el('#yuanbaoImport').style.display,'');
  assert.deepEqual(t.el('#target').children.map(x=>x.value),['workbuddy','workbuddy_ai','dsh','claude','codex']);
  assert.equal(t.el('#skillAgent').children.some(x=>x.value==='yuanbao'),false);
  assert.equal(t.el('#skillTargetAgent').children.some(x=>x.value==='yuanbao'),false);
  assert.equal(t.el('#skillAgent').value,'codex');
  t.app.state.source='codex';t.app.buildTabs();
  assert.equal(t.el('#yuanbaoImport').style.display,'none');
  t.app.selectPackage({agent:'yuanbao',path:'/export.zip',session:{id:'one'}});
  assert.match(t.el('#selectedPackage').textContent,/不会写回元宝客户端/);
  t.app.setLang('en');
  assert.match(t.el('#selectedPackage').textContent,/does not write to the Yuanbao client/);
});

test('Yuanbao import captures the local path, prevents repeat writes and refreshes the source',async()=>{
  const t=setup();t.app.bind();t.app.state.source='yuanbao';t.el('#yuanbaoPath').value='/local/export.json';
  const pending=t.app.importYuanbao();t.el('#yuanbaoPath').value='/changed.json';await t.app.importYuanbao();
  assert.equal(t.requests.length,1);assert.equal(t.el('#importYuanbao').disabled,true);
  assert.equal(t.requests[0].url,'/api/import-yuanbao');
  assert.equal(JSON.parse(t.requests[0].options.body).path,'/local/export.json');
  t.response(0,{ok:true,imported:2,skipped:1});await new Promise(resolve=>setImmediate(resolve));
  t.response(1,{ok:true,sources:[{name:'yuanbao',available:true,can_write:false,session_count:2}]});
  await new Promise(resolve=>setImmediate(resolve));
  t.response(2,{ok:true,sessions:[]});await pending;
  assert.equal(t.app.state.source,'yuanbao');
  assert.equal(t.el('#importYuanbao').disabled,false);
  assert.match(t.el('#yuanbaoImportResult').textContent,/已导入 2.*跳过 1/);
  t.app.setLang('en');
  assert.equal(t.el('#yuanbaoImportResult').textContent,'Imported 2 conversations; skipped 1 identical exports.');
});

test('Yuanbao import failure shows the backend reason and never enables native restore',async()=>{
  const t=setup();t.app.state.source='yuanbao';t.el('#yuanbaoPath').value='/bad.json';
  const pending=t.app.importYuanbao();t.response(0,{ok:false,error:'invalid export'},400);await pending;
  assert.match(t.el('#yuanbaoImportResult').textContent,/invalid export/);
  assert.equal(t.el('#importYuanbao').disabled,false);
  assert.equal(t.el('#btnImport').style.display,'none');
  assert.equal(t.app.state.transferring,false);
});

test('Yuanbao structured import errors translate when the UI language changes',async()=>{
  const t=setup();t.el('#yuanbaoPath').value='/bad.json';
  const pending=t.app.importYuanbao();
  t.response(0,{ok:false,error:'原始错误',error_message:{code:'err.yuanbao_input_path'}},400);await pending;
  t.app.setLang('en');
  assert.equal(t.el('#yuanbaoImportResult').textContent,'Yuanbao import failed: Enter the absolute path to a local JSON export file.');
});

test('index.html loads its scripts in a safe order and every referenced file exists',()=>{
  assert.equal(scriptFiles[0],'app-core.js');
  assert.equal(scriptFiles.at(-1),'app-start.js');
  assert.equal(new Set(scriptFiles).size,scriptFiles.length);
  assert.ok(html.indexOf('/static/i18n.js')<html.indexOf('/static/app-core.js'));
  const lowered=html.toLowerCase();
  for(const chunk of lowered.split('<script').slice(1))assert.match(chunk.slice(0,chunk.indexOf('>')),/\ssrc=/,'inline script');   // 不再有内联脚本
  assert.ok(!lowered.includes('<style'),'inline style');                                  // 不再有内联样式
  for(const name of [...scriptFiles,...Array.from(html.matchAll(/href="\/static\/([^"]+)"/g),m=>m[1])]){
    assert.ok(fs.existsSync(path.join(__dirname,'../app/web/'+name)),name);
  }
  // 只有 app-start.js 在加载时就会调用 init()；其余文件加载时不应执行业务流程。
  assert.match(fs.readFileSync(path.join(__dirname,'../app/web/app-start.js'),'utf8'),/^init\(\)\.catch/m);
  assert.doesNotMatch(script,/^init\(\)/m);
});

test('copy handoff button copies generated text and skill preview renders diff summary',async()=>{
  const t=setup();t.app.bind();t.app.setLang('en');
  let copied='';t.navigator.clipboard={writeText:async v=>{copied=v;}};
  t.app.state.current={source:'codex',id:'s1'};
  const copying=t.el('#btnCopyHandoff').onclick();
  assert.equal(t.requests[0].url,'/api/chat-handoff');
  t.response(0,{ok:true,text:'handoff body'});await copying;
  assert.equal(copied,'handoff body');
  assert.match(t.el('#toast').children[0].textContent,/copied to clipboard/);
  t.el('#skillPackage').value='/usb/skill.zip';t.el('#skillTargetAgent').value='claude';
  const previewing=t.el('#previewSkill').onclick();
  assert.equal(t.requests[1].url,'/api/preview-skill');
  t.response(1,{ok:true,exists:true,destination:'/skills/s',added:['a.md'],modified:['SKILL.md'],unchanged:[],local_only:[],notes:[],diffs:[{path:'SKILL.md',diff:'-old\n+new'}]});
  await previewing;
  assert.match(t.el('#skillDiffResult').textContent,/Added 1 · Modified 1/);
  assert.match(t.el('#skillDiffResult').textContent,/\+new/);
  t.el('#skillName').value='new-name';
  t.el('#skillName').oninput();
  assert.equal(t.el('#skillDiffResult').textContent,'');
  const stale=t.el('#previewSkill').onclick();
  t.el('#skillTargetAgent').value='codex';
  t.el('#skillTargetAgent').oninput();
  t.response(2,{ok:true,destination:'/old-target'});
  await stale;
  assert.equal(t.el('#skillDiffResult').textContent,'');
  t.navigator.clipboard=undefined;
  const copyFail=t.el('#btnCopyHandoff').onclick();
  t.response(3,{ok:true,text:'handoff'});await copyFail;
  assert.match(t.el('#toast').children[0].textContent,/Copy failed/);
  const previewErr=t.el('#previewSkill').onclick();
  t.response(4,{ok:false,error:'bad skill zip'},400);await previewErr;
  assert.equal(t.el('#previewSkill').disabled,false);
  assert.match(t.el('#toast').children[0].textContent,/bad skill zip/);
});
test('search marks original Unicode text, follows the submitted query and returns to the result',async()=>{
  const t=setup();t.app.bind();t.app.showPage('corpus');
  let scrolls=0;
  t.el('#corpusFilters').scrollIntoView=()=>scrolls++;
  t.el('#corpusQuery').value='tree';
  const waiting=t.app.searchCorpus();
  t.response(0,{ok:true,indexed:true,results:[{key:'r',title:'Tree',snippet:'🙂Tree <tag>',highlights:[[1,5]]}]});
  await waiting;
  assert.equal(t.el('#corpusResults').querySelectorAll('mark')[0].textContent,'Tree');
  t.el('#corpusQuery').value='edited';
  const button=t.el('#corpusResults').querySelectorAll('button')[0];
  const pending=button.onclick();
  assert.match(t.requests[1].url,/q=tree/);
  t.response(1,{ok:true,title:'Tree',matches:[{field:'title',start:0,end:4},
    {turn:0,block:0,field:'text',start:1,end:5}],conversation:{turns:[{
    role:'user',blocks:[{kind:'text',text:'🙂tree <script>x</script>'}]}]}});
  await pending;
  const panel=t.el('#corpusDocument');
  assert.equal(scrolls,1);
  assert.equal(button['aria-current'],'true');
  const [back,prev,next]=panel.querySelectorAll('button');
  const marks=panel.querySelectorAll('mark');
  assert.deepEqual(marks.map(m=>m.textContent),['Tree','tree']);
  assert.equal(marks[0]['aria-current'],'true');
  next.onclick();assert.equal(marks[1]['aria-current'],'true');
  prev.onclick();assert.equal(marks[0]['aria-current'],'true');
  t.app.setLang('en');assert.match(back.textContent,/results/i);
  back.onclick();
  assert.equal(button['aria-current'],'false');
  assert.equal(t.document.activeElement,button);
  assert.equal(panel.children.length,0);
});

test('search result cards show title and path once without displacing Unicode highlights',async()=>{
  const t=setup();t.app.bind();
  const pending=t.app.searchCorpus();
  t.response(0,{ok:true,indexed:true,results:[{key:'unicode',source:'grok',title:'🙂ABC',cwd:'/🙂ABC',
    snippet:'🙂ABC\n/🙂ABC\n🙂ABC',highlights:[[1,4],[7,10],[12,15]]}]});
  await pending;
  const [title,path,body,button]=t.el('#corpusResults').children[0].children;
  for(const node of [title,path,body])assert.deepEqual(node.querySelectorAll('mark').map(m=>m.textContent),['ABC']);
  assert.equal(body.children[0].textContent,'🙂');
  assert.equal(button.dataset.title,'🙂ABC');
});

test('only the displayed search result stays current, including after stale requests',async()=>{
  const t=setup();t.app.bind();t.app.showPage('corpus');
  const pending=t.app.searchCorpus();
  const rows=[{key:'old',title:'Old'},{key:'new',title:'New'}];
  t.response(0,{ok:true,indexed:true,results:rows});await pending;
  const buttons=t.el('#corpusResults').querySelectorAll('button');
  const first=buttons[0].onclick(),second=buttons[1].onclick();
  t.response(2,{ok:true,title:'New',conversation:{turns:[]}});await second;
  t.response(1,{ok:true,title:'Old',conversation:{turns:[]}});await first;
  assert.deepEqual(buttons.map(b=>b['aria-current']),['false','true']);
  const fresh=t.app.searchCorpus();
  t.response(3,{ok:true,indexed:true,results:rows});await fresh;
  assert.equal(buttons[1]['aria-current'],'false');
  assert.equal(t.el('#corpusDocument').children.length,0);
});

function conversionFixture(fields={}){
  return {ok:true,token:'original',count:1,skipped:1,included:[2],redacted:true,
    items:[{title:'Empty',source:'chatgpt-export',turns:0},{title:'Atlas',source:'opencode',turns:2}],
    stats:{turns:2,tool_call:1,tool_result:1,thinking:0},omitted:{thinking:1,image:2},...fields};
}

test('a single dropped file replaces the session and a rejected drop clears pending and ready previews',async()=>{
  const t=setup();t.app.bind();
  t.app.state.current={source:'grok',id:'synthetic'};
  const prev=t.el('#btnConvertSession').onclick();t.response(0,conversionFixture());await prev;
  const area=t.el('#convertDrop'),file={name:'history.jsonl',size:72};
  let prevented=0;
  const event={preventDefault:()=>prevented++,dataTransfer:{types:['Files'],files:[file]}};
  area.ondragover(event);
  assert.equal(event.dataTransfer.dropEffect,'copy');
  t.el('#convertThinking').checked=true;t.el('#convertRedact').checked=false;
  const dropped=area.ondrop(event);
  assert.equal(prevented,2);
  assert.match(t.requests[1].url,/convert-file.*redact=1&thinking=0/);
  assert.equal(t.requests[1].options.body,file);
  assert.equal(t.el('#convertName').textContent,file.name);
  t.response(1,conversionFixture());await dropped;
  assert.equal(t.el('#convertDownload').disabled,false);
  const stale=t.el('#convertRefresh').onclick();
  event.dataTransfer.files=[file,file];
  await area.ondrop(event);
  t.response(2,conversionFixture());await stale;
  assert.equal(t.el('#convertDownload').disabled,true);
  assert.equal(t.el('#convertRefresh').disabled,true);
  assert.equal(t.el('#convertName').textContent,'');
  assert.match(t.el('#convertReport').textContent,/一个文件/);
  t.app.setLang('en');
  assert.match(t.el('#convertReport').textContent,/one file/);
  await t.el('#convertDownload').onclick();
  assert.equal(t.requests.length,3);
  await t.el('#convertClear').onclick();
  assert.match(t.el('#convertReport').textContent,/Select JSON/);
});

test('conversion previews the exported conversation, preserves selection and binds the download to the preview',async()=>{
  const t=setup();t.app.bind();t.el('#homeConvert').onclick();
  assert.equal(t.app.workflow.page,'convert');
  const file={name:'export.json',size:124};t.el('#convertFile').files=[file];
  const opening=t.el('#convertFile').onchange();
  assert.equal(t.requests[0].options.body,file);
  assert.match(t.requests[0].url,/^\/api\/convert-file\?target=markdown&lang=zh&redact=1&thinking=0$/);
  assert.equal(t.el('#convertDownload').disabled,true);
  t.response(0,conversionFixture());await opening;
  assert.equal(t.el('#convertReport').children[1].textContent,'OpenCode → Markdown · 已启用密钥脱敏');
  assert.equal(t.el('#convertReport').children[2].textContent,'Atlas');
  assert.match(t.el('#convertReport').children[3].textContent,/跳过 1/);
  const translating=t.app.setLang('en');
  assert.equal(t.el('#convertDownload').disabled,true);
  assert.match(t.requests[1].url,/lang=en/);
  t.response(1,conversionFixture({token:'english'}));await translating;
  assert.match(t.el('#convertReport').children[3].textContent,/Skipped 1/);
  assert.equal(t.el('#convertRange').hidden,false);
  t.el('#convertTarget').value='gemini-session';
  const changing=t.el('#convertTarget').onchange();
  assert.match(t.requests[2].url,/target=gemini-session&lang=en&redact=1&thinking=0&number=2$/);
  assert.equal(t.el('#convertThinking').disabled,true);
  assert.equal(t.el('#convertRedact').disabled,true);
  t.response(2,conversionFixture({token:'gemini',skipped:0}));await changing;
  assert.equal(t.el('#convertReport').children[1].textContent,'OpenCode → Gemini CLI · Secret redaction on');
  assert.equal(t.el('#convertNumber').children.length,2);
  assert.equal(t.el('#convertNumber').value,'2');
  t.el('#convertTarget').value='messages-jsonl';
  const changingBack=t.el('#convertTarget').onchange();
  t.response(3,conversionFixture({skipped:0}));await changingBack;
  assert.equal(t.el('#convertNumber').children.length,3);
  assert.equal(t.el('#convertRedact').disabled,false);
  t.el('#convertThinking').checked=true;t.el('#convertRedact').checked=false;
  const updated=t.el('#convertThinking').onchange();
  assert.match(t.requests[4].url,/redact=0&thinking=1&number=2$/);
  t.response(4,conversionFixture({token:'checked',skipped:0,redacted:false}));await updated;
  assert.equal(t.el('#convertReport').children[1].textContent,'OpenCode → Messages JSONL · Secret redaction off');
  const download=t.el('#convertDownload').onclick();
  assert.equal(t.requests[5].options.headers['X-Relay-Preview'],'checked');
  assert.equal(t.requests[5].options.body,file);
  assert.equal(t.requests[5].url,t.requests[4].url);
  await t.el('#convertDownload').onclick();assert.equal(t.requests.length,6);
  t.requests[5].resolve({ok:true,text:async()=>'{"content":"fixture"}'});await download;
  assert.match(t.el('#toast').children.at(-1).textContent,/Download requested/);
  await t.el('#convertClear').onclick();
  assert.equal(t.el('#convertRedact').checked,true);
  assert.equal(t.el('#convertThinking').checked,false);
  assert.equal(t.el('#convertDownload').disabled,true);
  assert.equal(t.el('#convertName').textContent,'');
  assert.equal(t.el('#convertRange').hidden,true);
});

test('leaving conversion clears the local session and ignores stale previews and completed downloads',async()=>{
  const t=setup();t.app.bind();
  t.app.state.current={source:'grok',id:'synthetic'};
  const opening=t.el('#btnConvertSession').onclick();
  assert.match(t.requests[0].url,/^\/api\/convert-session\?/);
  assert.deepEqual(JSON.parse(t.requests[0].options.body),{source:'grok',id:'synthetic'});
  t.app.showPage('home');
  t.response(0,conversionFixture());await opening;
  assert.equal(t.el('#convertName').textContent,'');
  assert.equal(t.el('#convertDownload').disabled,true);
  const next=t.el('#btnConvertSession').onclick();
  t.response(1,conversionFixture());await next;
  const download=t.el('#convertDownload').onclick();
  t.app.showPage('sessions');
  t.requests[2].resolve({ok:true,text:async()=>'stale data'});await download;
  assert.equal(t.el('#toast').children.length,0);
  t.app.state.current.truncated=true;
  await t.el('#btnConvertSession').onclick();
  assert.equal(t.requests.length,3);
});

test('old conversion checks cannot enable download after an error or rejected file',async()=>{
  const t=setup();t.app.bind();t.el('#btnConvert').onclick();
  t.el('#convertFile').files=[{name:'first.json',size:100}];
  const stale=t.el('#convertFile').onchange();
  t.el('#convertFile').files=[{name:'second.json',size:100}];
  const latest=t.el('#convertFile').onchange();
  t.response(1,{ok:false,error:'Invalid export'},400);await latest;
  t.response(0,conversionFixture());await stale;
  assert.equal(t.el('#convertName').textContent,'second.json');
  assert.equal(t.el('#convertReport').textContent,'Invalid export');
  assert.equal(t.el('#convertDownload').disabled,true);
  t.el('#convertFile').files=[{name:'large.json',size:32*1024*1024+1}];
  await t.el('#convertFile').onchange();
  assert.equal(t.requests.length,2);
  assert.match(t.el('#convertReport').textContent,/32/);
});

test('a failed batch preview still offers individual sessions after a quick format switch',async()=>{
  const t=setup();t.app.bind();t.el('#homeConvert').onclick();
  t.el('#convertFile').files=[{name:'multi.json',size:230}];
  const first=t.el('#convertFile').onchange();
  t.el('#convertTarget').value='gemini-session';
  const switched=t.el('#convertTarget').onchange();
  t.response(1,{ok:false,items:conversionFixture().items,error:'Select one'},400);await switched;
  assert.equal(t.el('#convertDownload').disabled,true);
  assert.equal(t.el('#convertRange').hidden,false);
  assert.equal(t.el('#convertNumber').children.length,2);
  t.response(0,conversionFixture());await first;
  assert.equal(t.el('#convertDownload').disabled,true);
  t.el('#convertNumber').value='2';
  const selected=t.el('#convertNumber').onchange();
  assert.match(t.requests[2].url,/number=2/);
  t.response(2,conversionFixture({token:'ok',skipped:0}));await selected;
  assert.equal(t.el('#convertDownload').disabled,false);
});
test('OpenCode 2 exports a single redacted session with import instructions',async()=>{
  const t=setup();t.app.bind();t.el('#homeConvert').onclick();
  t.el('#convertFile').files=[{name:'export.json',size:28}];
  const loading=t.el('#convertFile').onchange();
  t.response(0,conversionFixture());await loading;
  t.el('#convertTarget').value='opencode-session';
  const choosing=t.el('#convertTarget').onchange();
  assert.match(t.requests[1].url,/target=opencode-session&lang=zh&redact=1&thinking=0&number=2$/);
  t.response(1,conversionFixture({skipped:0}));await choosing;
  assert.equal(t.el('#convertRedact').disabled,true);
  assert.equal(t.el('#convertThinking').disabled,true);
  const saving=t.el('#convertDownload').onclick();
  t.requests[2].resolve({ok:true,text:async()=>'{"content":"fixture"}'});await saving;
  assert.match(t.el('#toast').children.at(-1).textContent,/opencode session import agentrelay-opencode-session.json/);
});
test('choosing a file keeps the requested single-session export and its privacy settings',async()=>{
  const t=setup();t.app.bind();t.el('#homeConvert').onclick();
  t.el('#convertTarget').value='opencode-session';
  await t.el('#convertTarget').onchange();
  t.el('#convertFile').files=[{name:'history.json',size:28}];
  const loading=t.el('#convertFile').onchange();
  assert.match(t.requests[0].url,/target=opencode-session&lang=zh&redact=1&thinking=0$/);
  t.response(0,conversionFixture({skipped:0}));await loading;
  assert.equal(t.el('#convertTarget').value,'opencode-session');
  assert.equal(t.el('#convertThinking').disabled,true);
});
