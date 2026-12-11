const STORAGE_KEY = 'infinity-learn-signal-hub-v1';
const LANGUAGES = ['English','Hindi','Telugu','Tamil','Kannada','Malayalam','Marathi','Bengali','Gujarati','Punjabi','Odia','Urdu'];
const sample = [
  {id:'c1',kind:'conversation',name:'Aarav Mehta',identity:'IL-1024',actor:'Parent',language:'Hindi',source:'Voice call',content:'आरव को गणित में थोड़ी मदद चाहिए। क्या शाम की कक्षा उपलब्ध है?',translation:'Aarav needs some help with mathematics. Is an evening class available?',timestamp:'2026-12-08T17:30'},
  {id:'e1',kind:'event',name:'Aarav Mehta',identity:'IL-1024',actor:'Student',language:'Hindi',eventType:'Test attempted',content:'Mathematics diagnostic test · 62% score',timestamp:'2026-12-09T18:20'},
  {id:'e2',kind:'event',name:'Aarav Mehta',identity:'IL-1024',actor:'Parent',language:'Hindi',eventType:'Counselling booked',content:'Booked an evening counselling slot',timestamp:'2026-12-10T11:45'},
  {id:'c2',kind:'conversation',name:'Ananya Reddy',identity:'IL-2087',actor:'Student',language:'Telugu',source:'WhatsApp',content:'నాకు భౌతిక శాస్త్రం రివిజన్ క్లాస్ కావాలి.',translation:'I would like a physics revision class.',timestamp:'2026-12-08T09:10'},
  {id:'e3',kind:'event',name:'Ananya Reddy',identity:'IL-2087',actor:'Student',language:'Telugu',eventType:'Lesson completed',content:'Completed Physics: Motion and Laws',timestamp:'2026-12-09T20:05'},
  {id:'c3',kind:'conversation',name:'Meera Iyer',identity:'IL-3409',actor:'Parent',language:'Tamil',source:'SMS',content:'தமிழில் பாட விளக்கம் கிடைக்குமா?',translation:'Can the lesson explanation be provided in Tamil?',timestamp:'2026-12-10T14:05'},
  {id:'e4',kind:'event',name:'Meera Iyer',identity:'IL-3409',actor:'Parent',language:'Tamil',eventType:'Course enrolled',content:'Enrolled in Class 10 Science Foundation',timestamp:'2026-12-11T10:15'},
  {id:'c4',kind:'conversation',name:'Kabir Singh',identity:'IL-4115',actor:'Student',language:'English',source:'Website chat',content:'I finished the chemistry mock test. Where can I see the explanations?',timestamp:'2026-12-11T08:30'}
];
const $ = (id) => document.getElementById(id);
const state = {records:loadRecords(),analyses:{},selected:null,mode:'conversation',connected:false,health:null};
function loadRecords(){try{const saved=JSON.parse(localStorage.getItem(STORAGE_KEY));return Array.isArray(saved)?saved:sample.map(x=>({...x}));}catch{return sample.map(x=>({...x}));}}
function persist(){localStorage.setItem(STORAGE_KEY,JSON.stringify(state.records));}
function normalizeIdentity(value){return value.trim().toLowerCase().replace(/[^a-z0-9]/g,'');}
function students(){
  const groups=new Map();
  for(const record of state.records){
    const key=normalizeIdentity(record.identity);
    if(!key)continue;
    if(!groups.has(key))groups.set(key,{key,name:record.name,identity:record.identity,records:[],language:record.language});
    const student=groups.get(key);
    student.records.push(record);
    if(new Date(record.timestamp)>new Date(student.lastTimestamp||0)){student.name=record.name;student.language=record.language;student.lastTimestamp=record.timestamp;}
  }
  return [...groups.values()].sort((a,b)=>new Date(b.lastTimestamp)-new Date(a.lastTimestamp));
}
function el(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;}
function formatDate(timestamp){return new Intl.DateTimeFormat('en-IN',{day:'numeric',month:'short',year:'numeric',hour:'numeric',minute:'2-digit'}).format(new Date(timestamp));}
function countLabel(count,word){return count+' '+word+(count===1?'':'s');}
function render(){
  const all=students();
  $('stat-students').textContent=all.length;
  const conv=state.records.filter(x=>x.kind==='conversation').length;
  $('stat-conversations').textContent=conv;
  $('stat-events').textContent=state.records.length-conv;
  $('stat-regional').textContent=state.records.length?Math.round(state.records.filter(x=>x.language!=='English').length/state.records.length*100)+'%':'0%';
  const languageSelect=$('language-filter');
  const previous=languageSelect.value;
  languageSelect.replaceChildren(el('option','', 'All languages'));
  languageSelect.firstChild.value='';
  const used=[...new Set(all.map(x=>x.language))].sort();
  for(const lang of used){const option=el('option','',lang);option.value=lang;languageSelect.append(option);}
  languageSelect.value=used.includes(previous)?previous:'';
  const term=$('search').value.trim().toLowerCase();
  const filtered=all.filter(x=>(!languageSelect.value||x.language===languageSelect.value)&&(!term||[x.name,x.identity,...x.records.map(r=>r.content)].join(' ').toLowerCase().includes(term)));
  if(!filtered.some(x=>x.key===state.selected))state.selected=filtered[0]?.key||null;
  renderList(filtered);renderDetail(filtered.find(x=>x.key===state.selected));
}
function renderList(items){
  const list=$('student-list');list.replaceChildren();
  if(!items.length){list.append(el('div','empty','No students match this search.'));return;}
  for(const student of items){
    const row=el('button','student-row'+(student.key===state.selected?' selected':''));row.type='button';
    row.setAttribute('aria-pressed',student.key===state.selected?'true':'false');
    row.append(el('span','avatar',student.name.split(/\s+/).map(x=>x[0]).slice(0,2).join('').toUpperCase()));
    const body=el('span','student-row-body');body.append(el('strong','',student.name),el('small','',student.identity+' · '+student.language));row.append(body,el('span','row-count',String(student.records.length)));
    row.addEventListener('click',()=>{state.selected=student.key;render();});list.append(row);
  }
}
function renderDetail(student){
  const root=$('student-detail');root.replaceChildren();
  if(!student){const empty=el('div','empty');empty.append(el('strong','','No student selected'),el('span','','Add a conversation or project event to begin.'));root.append(empty);return;}
  const head=el('div','detail-header');head.append(el('span','avatar',student.name.split(/\s+/).map(x=>x[0]).slice(0,2).join('').toUpperCase()));
  const person=el('div');person.append(el('h3','',student.name),el('p','',student.identity));head.append(person,el('span','language-badge',student.language));root.append(head);
  const summary=el('div','detail-summary');summary.append(el('span','',countLabel(student.records.filter(x=>x.kind==='conversation').length,'conversation')),el('span','',countLabel(student.records.filter(x=>x.kind==='event').length,'project event')));root.append(summary,el('div','timeline-title','Combined timeline'));
  if(state.connected){
    const analysis=state.analyses[student.key];
    const panel=el('section','analysis-panel');
    panel.append(el('div','eyebrow','COUNSELLOR BRIEF'));
    if(analysis){
      const header=el('div','analysis-header');
      header.append(el('strong','',analysis.summary||'Analysis ready'));
      const sentiment=el('span','sentiment '+(analysis.sentiment_label||''),(analysis.sentiment_label||'unknown')+' · '+(Number(analysis.sentiment_score)>=0?'+':'')+analysis.sentiment_score);
      header.append(sentiment);panel.append(header);
      panel.append(el('p','',analysis.recommended_next_action||''));
      if(analysis.event_insight)panel.append(el('p','analysis-insight','Activity: '+analysis.event_insight));
      if(analysis.sentiment_evidence?.length)panel.append(el('p','analysis-evidence','Sentiment evidence: '+analysis.sentiment_evidence.join(' · ')));
      panel.append(el('div','analysis-foot','Preferred language: '+(analysis.preferred_language||student.language)+' · CRM: '+(analysis.crm_status||'not configured')));
    }else panel.append(el('p','analysis-empty',state.health?.analysis_configured?'Analysis will appear after a signal is processed.':'Configure SARVAM_API_KEY to generate a counsellor brief and sentiment.'));
    root.append(panel);
  }
  const timeline=el('div','timeline');
  for(const item of [...student.records].sort((a,b)=>new Date(b.timestamp)-new Date(a.timestamp))){
    const card=el('article','timeline-item '+item.kind);
    card.append(el('span','timeline-marker',item.kind==='conversation'?'▤':'◈'));
    const content=el('div');const meta=el('div','timeline-meta');
    meta.append(el('strong','',item.kind==='conversation'?item.source:item.eventType));
    const time=el('time','',formatDate(item.timestamp));time.dateTime=item.timestamp;meta.append(time);
    content.append(meta,el('p','',item.content));
    if(item.translation)content.append(el('p','translation','English: '+item.translation));
    content.append(el('div','timeline-foot',item.actor+' · '+item.language));
    card.append(content);timeline.append(card);
  }
  root.append(timeline);
}
function localDateTime(){const date=new Date();const offset=date.getTimezoneOffset()*60000;return new Date(date.getTime()-offset).toISOString().slice(0,16);}
function openDialog(mode){
  state.mode=mode;
  const conversation=mode==='conversation';
  $('dialog-kicker').textContent=conversation?'CHANNEL 01 · CONVERSATION':'CHANNEL 02 · PROJECT EVENT';
  $('dialog-title').textContent=conversation?'Add a conversation':'Add a project event';
  $('dialog-help').textContent=conversation?'Paste a call transcript or text message. Keep the original language, and add a translation if useful.':'Record an action taken by a student or parent in the project.';
  $('source-field').hidden=!conversation;
  $('event-field').hidden=conversation;
  $('translation-field').hidden=!conversation;
  $('content-title').textContent=conversation?'Transcript or message':'Event details';
  $('entry-form').reset();$('entry-form').elements.timestamp.value=localDateTime();
  $('form-error').textContent='';
  $('entry-dialog').showModal();
  $('entry-form').elements.name.focus();
}
function closeDialog(){$('entry-dialog').close();}
for(const language of LANGUAGES){const option=el('option','',language);option.value=language;$('form-language').append(option);}
for(const language of ['Unknown',...LANGUAGES]){const option=el('option','',language);option.value=language;$('audio-language').append(option);}
$('today').textContent=new Intl.DateTimeFormat('en-IN',{day:'numeric',month:'long',year:'numeric'}).format(new Date());
document.querySelectorAll('[data-open]').forEach(button=>button.addEventListener('click',()=>openDialog(button.dataset.open)));
$('hero-add').addEventListener('click',()=>openDialog('conversation'));
$('close-dialog').addEventListener('click',closeDialog);
$('cancel-dialog').addEventListener('click',closeDialog);
$('entry-dialog').addEventListener('click',event=>{if(event.target===$('entry-dialog'))closeDialog();});
$('entry-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  if(!form.reportValidity())return;
  const data=new FormData(form);
  const identity=String(data.get('identity')||'').trim();
  const name=String(data.get('name')||'').trim();
  const content=String(data.get('content')||'').trim();
  if(!identity||!name||!content){$('form-error').textContent='Please fill in the name, student ID or phone, and content.';return;}
  const record={id:crypto.randomUUID(),kind:state.mode,name,identity,actor:String(data.get('actor')),language:String(data.get('language')),timestamp:String(data.get('timestamp')),content};
  if(state.mode==='conversation'){record.source=String(data.get('source'));record.translation=String(data.get('translation')||'').trim();}
  else record.eventType=String(data.get('eventType'));
  if(state.connected){
    try{
      const endpoint=state.mode==='conversation'?'/api/conversations':'/api/events';
      const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(record)});
      const result=await response.json();
      if(!response.ok)throw new Error(result.detail||'Could not save the signal');
      state.records.push(result.record);
      if(result.analysis?.brief)state.analyses[normalizeIdentity(identity)]=result.analysis.brief;
    }catch(error){$('form-error').textContent=String(error.message||error);return;}
  }else{
    state.records.push(record);
    try{persist();}catch{$('form-error').textContent='Browser storage is full. The record is visible for this session only.';}
  }
  state.selected=normalizeIdentity(identity);
  $('search').value='';$('language-filter').value='';
  closeDialog();render();
  document.getElementById('students').scrollIntoView({behavior:'smooth'});
});
$('search').addEventListener('input',render);
$('language-filter').addEventListener('change',render);
$('reset-data').addEventListener('click',()=>{if(state.connected){refreshRecords();return;}if(!confirm('Restore the fictional sample records? This removes entries added in this browser.'))return;state.records=sample.map(x=>({...x}));persist();state.selected=null;$('search').value='';render();});
async function refreshRecords(){
  const response=await fetch('/api/records');
  if(!response.ok)throw new Error('Could not load records');
  const result=await response.json();
  state.records=result.records||[];
  state.analyses=result.analyses||{};
  render();
}
async function connectBackend(){
  try{
    const response=await fetch('/api/health',{cache:'no-store'});
    if(!response.ok)throw new Error('No backend');
    const health=await response.json();
    if(health.mode!=='connected')throw new Error('No backend');
    state.connected=true;state.health=health;
    $('connection-banner').textContent='Connected pipeline · '+(health.transcription_configured?'Sarvam transcription ready':'Sarvam key needed')+' · '+(health.crm_configured?'CRM webhook ready':'CRM not connected');
    $('connection-banner').classList.add('connected');
    $('open-audio').disabled=!health.transcription_configured;
    if(!health.transcription_configured)$('open-audio').title='Configure SARVAM_API_KEY to upload calls';
    document.querySelector('footer span').textContent='Connected prototype · Server-stored data';
    $('reset-data').title='Refresh records';$('reset-data').setAttribute('aria-label','Refresh records');
    await refreshRecords();
  }catch{
    $('connection-banner').textContent='Demo mode · Connect the backend to process recordings, run AI analysis, and sync a CRM.';
    $('open-audio').disabled=true;
  }
}
$('open-audio').addEventListener('click',()=>{
  if(!state.connected)return;
  $('audio-form').reset();$('audio-form').elements.timestamp.value=localDateTime();$('audio-error').textContent='';
  $('audio-dialog').showModal();
});
$('close-audio').addEventListener('click',()=> $('audio-dialog').close());
$('cancel-audio').addEventListener('click',()=> $('audio-dialog').close());
$('audio-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.currentTarget;if(!form.reportValidity())return;
  $('audio-error').textContent='Uploading recording…';
  try{
    const response=await fetch('/api/calls/recording',{method:'POST',body:new FormData(form)});
    const result=await response.json();
    if(!response.ok)throw new Error(result.detail||'Upload failed');
    $('audio-dialog').close();
    $('connection-banner').textContent='Recording uploaded · Transcription is running. You can keep working.';
    watchJob(result.job_id);
  }catch(error){$('audio-error').textContent=String(error.message||error);}
});
async function watchJob(jobId){
  for(let attempt=0;attempt<360;attempt++){
    await new Promise(resolve=>setTimeout(resolve,5000));
    try{
      const response=await fetch('/api/jobs/'+encodeURIComponent(jobId));
      if(!response.ok)continue;
      const job=await response.json();
      if(job.status==='complete'){
        $('connection-banner').textContent='Transcription and analysis completed · The student timeline has been updated.';
        await refreshRecords();return;
      }
      if(job.status==='failed'){
        $('connection-banner').textContent='Transcription failed: '+(job.error||'Unknown error');
        return;
      }
    }catch{}
  }
  $('connection-banner').textContent='Transcription is still processing. Use refresh to check again.';
}
render();
connectBackend();
