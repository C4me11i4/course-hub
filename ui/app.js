'use strict';
const $ = sel => document.querySelector(sel);
const panel = $('#panel'), body = $('#panel-body');
const store = {tasks: [], files: [], exams: [], settings: {rules:[],folders:[]}, health:{}, monitor:{}};
const ui = {view:'tasks', course:'', tab:'open', category:'', query:'', sort:'deadline', page:1};
const rowsPerPage = 60;
let courses = [], modal = null, fetched = false, requestVersion = 0, alertTimer;
const iconPaths = {
  bell:'M5 10a7 7 0 0 1 14 0c0 5 2 5 2 7H3c0-2 2-2 2-7 M10 20a2.5 2.5 0 0 0 4 0 M12 2V1',
  exam:'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2 M7 3v4 M17 3v4 M3 10h18 M8 15l3 3 5-5',
  monitor:'M7 4h13a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-7l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2 M7 10h2l2-3 2 6 2-3h3',
  checklist:'M4 5h3v3H4z M4 16h3v3H4z M12 6h9 M12 17h9',
  folder:'M3 18V5q0-1 1-1h6l3 3h7q1 0 1 1v10q0 2-2 2H5q-2 0-2-2z M4 10h16',
  settings:'M3 7h3 m4 0h11 M3 17h10 m4 0h4 M6 7a2 2 0 1 0 4 0a2 2 0 1 0-4 0 M13 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0',
  search:'M17 10a7 7 0 1 1-14 0a7 7 0 1 1 14 0 M15 15l6 6',
  plus:'M12 4v16 M4 12h16', close:'M5 5l14 14M5 19 19 5', arrow:'M9 5l7 7-7 7',
  open:'M10 5H4v15h15v-6 M13 4h7v7 M20 4 10 14'
};
const icon = name => `<svg class="ico" aria-hidden="true" viewBox="0 0 24 24"><path d="${iconPaths[name]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML=icon(el.dataset.icon); });
const e = val => String(val??'').replace(/[&<>"']/g, a => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[a]));
const arr = a => Array.isArray(a) ? a : (a ? [a] : []);
const item = (type,id) => store[type].find(v=>String(v.id)===String(id));
const action = (name,label,value='',cls='outline') => `<button type="button" data-action="${name}" class="${cls}" data-value="${e(value)}">${e(label)}</button>`;
const options = (values,selected) => values.map(([val,label])=>`<option value="${e(val)}"${selected===val?' selected':''}>${e(label)}</option>`).join('');
const optionList = (label,values) => [['',label],...values.map(v=>[v,v])];
const unique = values => [...new Set(values.filter(Boolean))].sort((a,b)=>String(a).localeCompare(String(b),'zh-CN',{numeric:true}));
const dateFmt = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',weekday:'short',day:'numeric',month:'long'});
const dayFmt = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
const clockFmt = new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
function when(v) {
  if(!v) return '';
  if(typeof v==='number' || /(?:Z|[+-]\d\d:\d\d)$/.test(v)){
    const d = new Date(typeof v==='number' && v<1e12 ? v*1000 : v);
    if(!isNaN(+d)) return dayFmt.format(d)+' '+clockFmt.format(d);
  }
  return String(v).replace(/T(?=\d\d:)/,' ').slice(0,16);
}
const secondFmt=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
function dueInfo(value,now=new Date()) {
  const date=when(value), today=dayFmt.format(now);
  const unspecified={late:false,label:'',group:'未定日期'};
  if(!validDate(date)||!date) return unspecified;
  const days=(Date.parse(date.slice(0,10))-Date.parse(today))/86400000;
  const dayGroup=days===0?'今天截止':'后续待办';
  if(date.length===10) {
    const label=days===0?'今天截止，时间未注明':days<0?`逾期 ${ -days } 天`:`还有 ${days} 天`;
    return {late:days<0,label,group:days<0?'已过截止时间':dayGroup};
  }
  const ms=Date.parse(date.replace(' ','T')+':00+08:00')-now.getTime();
  const late=ms<0;
  const total=late?Math.floor(-ms/60000):Math.ceil(ms/60000);
  const d=Math.floor(total/1440), h=Math.floor(total%1440/60), m=total%60;
  const elapsed=[d&&d+' 天',h&&h+' 小时',m&&m+' 分钟'].filter(Boolean).join(' ');
  const label=ms===0?'已到截止时间':late?'逾期 '+(elapsed||'不足 1 分钟'):'还剩 '+elapsed;
  return {late,label,group:late?'已过截止时间':dayGroup};
}
function deadlineView(t,detail=false) {
  const date=when(t.deadline);
  const active=date&&!t.done&&t.status!=='cancelled';
  const due=dueInfo(date);
  const label=date?(date+(detail?'（北京时间）':'')):detail?'待确认':'时间待定';
  return `<span class="deadline ${active&&due.late?'urgent':detail?'':'muted'}" ${active?`data-deadline="${e(date)}"`:''}>${e(label)}${active?`<span class="remaining" aria-live="off">${e(due.label)}</span>`:''}</span>`;
}
function putText(node,text) {
  if(node && node.textContent!==text) node.textContent=text;
}
function tickClock(force=false) {
  const now=new Date();
  syncExams(now,force);
  putText($('#today'),dateFmt.format(now));
  putText($('#clock'),secondFmt.format(now));
  const cache=new Map();
  const info=value=>{
    if(!cache.has(value)) cache.set(value,dueInfo(value,now));
    return cache.get(value);
  };
  document.querySelectorAll('[data-deadline]').forEach(el=>{
    const due=info(el.dataset.deadline);
    putText(el.querySelector('.remaining'),due.label);
    el.classList.toggle('urgent',due.late);
    el.classList.toggle('muted',!due.late&&!!el.closest('.task-row'));
  });
  let last='';
  document.querySelectorAll('[data-due-group]').forEach(el=>{
    const due=info(el.dataset.dueGroup);
    if(el.hidden!==(last===due.group)) el.hidden=last===due.group;
    putText(el,due.group);
    el.classList.toggle('urgent',due.late);
    last=due.group;
  });
}
function safeLink(raw,label) {
  try {
    const u=new URL(String(raw));
    if(!['https:','http:'].includes(u.protocol)||u.username||u.password) return '';
    return `<a href="${e(u.href)}" rel="noopener noreferrer" target="_blank" title="${e(u.href)}">${e(label||u.hostname)}</a>`;
  } catch {return '';}
}
function linked(text) {
  return String(text??'').split(/(https?:\/\/[^\s<>「」【】，。；！？、（）"'’]+)/ig).map((s,i)=>i%2?(safeLink(s,s)||e(s)):e(s)).join('');
}
function flash(msg,problem=false) {
  const box=$('#notice');
  (panel.open?panel:document.body).append(box);
  box.textContent=msg||'已保存';box.classList.toggle('problem',problem);box.hidden=false;
  clearTimeout(alertTimer);alertTimer=setTimeout(()=>{box.hidden=true;},problem?6500:3400);
}
function warn(msg) {$('#warning').hidden=!msg;$('#warning').textContent=msg;}
async function refresh() {
  const ver=++requestVersion;
  try {
    const r=await fetch('/api/state',{cache:'no-store'});
    if(!r.ok) throw new Error();
    const data=await r.json();
    if(ver!==requestVersion) return;
    Object.assign(store,data);fetched=true;
    warn('');render();
    if(openUpdatesOnLoad){
      openUpdatesOnLoad=false;
      show('updates');
    }
    if(modal?.kind==='settings') showHealth();
    if(modal?.kind==='updates'&&modal.tokens.join()!==arr(store.unread).map(u=>u.token).join()){
      const focus=document.activeElement?.dataset?.value;
      body.innerHTML=updatesList();
      if(focus) [...body.querySelectorAll('.update-row')].find(b=>b.dataset.value===focus)?.focus({preventScroll:true});
    }
    if(['tasks','files'].includes(modal?.kind)&&!body.querySelector('details[open]')) {
      const y=panel.scrollTop, focus=document.activeElement;
      const index=[...body.querySelectorAll('button,input')].indexOf(focus);
      renderDetail();
      if(index>=0) body.querySelectorAll('button,input')[index]?.focus({preventScroll:true});
      panel.scrollTop=y;
    }
  } catch {
    if(ver!==requestVersion) return;
    warn('暂时无法读取本机数据。请确认课程助手仍在后台运行。');
    if(!fetched) $('#results').innerHTML=action('reload','重新连接');
  }
}
async function post(endpoint,payload) {
  const r=await fetch('/api/'+endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-Course-Hub':'1'},body:JSON.stringify(payload)});
  const data=await r.json().catch(()=>({}));
  if(!r.ok||!data.ok) throw new Error(data.message||'未能保存，请检查本机服务状态。');
  return data.message;
}
let writeChain=Promise.resolve();
function updateTask(payload){
  writeChain=writeChain.then(async()=>{
    try { await post('task',payload); }
    catch(err){flash(err.message,true);}
    await refresh();
  });
}
function badge(text,kind='') {return `<span class="badge ${kind}">${e(text)}</span>`;}
function subject(course) {
  return `<span class="subject"><i class="bullet c${courses.indexOf(course)%7}"></i>${e(course||'未分类')}</span>`;
}
function taskState(t) {
  return t.status==='cancelled'?'cancelled':t.done?'done':t.status==='review'?'review':'open';
}
const statusText={cancelled:'已取消',done:'已完成',review:'待确认',open:'待办',ready:'可打开',missing:'原件缺失',pending:'待接收'};
const teamPost=t=>t.kind==='team';
const teamOpen=t=>teamPost(t)&&!t.done&&t.status==='open';
function teamFeed(){
  const config=store.settings.teamWatch||{};
  const on=store.settings.enabled&&config.enabled;
  const receipts=arr(store.monitor.teamReceipts);
  const last=receipts.map(r=>`${r.group} · ${when(r.at)} · ${r.count} 条`).join('，');
  const area=config.group?'群名限定为「'+config.group+'」':'群名含“数学建模”或“数模”的 QQ 群';
  const scope=on?area:'数模招募接收已关闭';
  const help=!on?'在接收设置中开启群消息和数模招募。':last?
    '匹配群的最近实收（含非招募消息）　'+last:'等待第一条可识别的群消息。请保持电脑 QQ 登录，并允许群通知显示群名、发言人和正文。';
  return `<section class="team-status"><div class="section-head"><h2>QQ 数模招募</h2>
      ${action('settings','接收设置','','text-action')}</div>
    <p>${e(scope)}</p><p class="hint">${e(help)}</p>
    <p class="hint">只收录队伍招人的通知。招满信息能对应到同一发言人的唯一招募时，自动标为结束。</p></section>`;
}
const unread = (kind,id) => arr(store.unread).find(u=>u.kind===kind&&u.id===String(id));
const redDot = '<i class="red-dot" role="img" aria-label="未读更新"></i>';
const mark = (kind,id) => unread(kind,id)?redDot:'';
const findUpdate = u => u.kind==='school'
  ? arr(store.catchup?.school?.items).find(x=>String(x.id)===u.id) : item(u.kind,u.id);

function updateIndicators(teamCount){
  const all=arr(store.unread), count=all.length;
  const label=count?'查看更新，'+count+' 条未读':'查看更新，暂无未读';
  const bell=$('#updates-btn');
  bell.title=label;
  bell.setAttribute('aria-label',label);
  $('#updates-dot').hidden=!count;
  document.title=(count?'（'+count+' 条未读）':'')+(teamCount?'（'+teamCount+' 条数模招募）':'')+'课程助手';
  const favicon=$('#hub-icon');
  const state=count?'new':'read';
  if(favicon.dataset.state!==state){
    favicon.dataset.state=state;
    const base='<rect x="2" y="2" width="26" height="29" rx="5" fill="#215b49"/><path d="M9 3v27" stroke="#c5dbbd" stroke-width="2"/><path d="M15 2v13l4-3 4 3V2" fill="#f4bc72"/>';
    const dot=count?'<circle cx="24" cy="8" r="7" fill="#cf2e40" stroke="white" stroke-width="2"/>':'';
    favicon.href='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'+base+dot+'</svg>');
  }
  document.querySelectorAll('.views button').forEach(b=>{
    const visible=all.some(u=>(u.kind==='school'?'tasks':u.kind)===b.dataset.value);
    const dot=b.querySelector('.red-dot');
    if(visible&&!dot)b.insertAdjacentHTML('beforeend',redDot);
    if(!visible&&dot)dot.remove();
  });
}

function updatesList(){
  const items=arr(store.unread).filter(findUpdate);
  modal.tokens=items.map(u=>u.token);
  if(!items.length)return '<p>没有未读更新。</p><p class="hint">新待办、学校公告、资料和考试安排有变化时，铃铛会亮起红点。</p>';
  const head='<div class="updates-head"><strong>'+items.length+' 条未读</strong>'+action('read-all','全部标为已读','','text-action')+'</div>';
  return head+items.map(u=>{
    const obj=findUpdate(u);
    let type={tasks:'待办',files:'资料',exams:'考试',school:'学校公告'}[u.kind];
    if(teamPost(obj)) type='数模招募';
    else if(isEnrollment(obj)) type='选课';
    const title=obj.title||obj.name||obj.course;
    const info=[obj.group||obj.source, obj.deadline?'截止 '+when(obj.deadline):'',
      obj.start?when(obj.start):'',obj.room, obj.cancelled||obj.status==='cancelled'?'已取消':''].filter(Boolean);
    return `<button type="button" class="update-row" data-action="read-item" data-value="${e(u.token)}">
      ${redDot}<span class="row-main">
      <span class="metadata"><strong>${type} · ${u.new?'新增':u.kind==='school'?'提取信息更新':'有变动'}</strong>${e(when(u.at))}</span>
      <span class="row-title">${e(title)}</span><span class="metadata">${e(info.join(' · '))}</span>
      </span>${icon('arrow')}</button>`;
  }).join('');
}

function updateDetail(u){
  const x=findUpdate(u);
  if(u.kind==='exams'){
    return `<h3 class="item-name">${e(x.course)}</h3>
      <p>${e(x.cancelled?'已取消':x.start+' 至 '+x.end)}</p>
      <p>${e(x.room||'考场待定')}</p>${x.pause?'<p>中场休息 '+e(x.pause)+' 至 '+e(x.resume)+'</p>':''}
      <p class="pre">${e(x.note)}</p><p class="hint">${examSource(x)}</p>`;
  }
  const times=[x.starts?'开始 '+x.starts:'',x.deadline?'截止 '+x.deadline:''].filter(Boolean);
  const linkedTask=store.tasks.some(t=>t.officialId===x.id);
  return `<p class="hint">${e(x.source)} · ${e(x.date)}</p><h3 class="item-name">${e(x.title)}</h3>
    <p>${e(times.join('　')||'未提取到明确时段，请查看原文。')}</p>
    <p>${safeLink(x.url,'查看学校原文')}</p>
    ${linkedTask?'<p class="hint">已有待办保留原安排。如有更正，请按原文核对。</p>':x.stale?'上次记录':action('school','加入待确认',x.id)}`;
}

async function markRead(tokens){
  if(!tokens.length)return;
  try {
    for(let i=0;i<tokens.length;i+=1000)await post('read',{tokens:tokens.slice(i,i+1000)});
    await refresh();
  }catch(err){flash('未能标为已读。'+err.message,true);}
}
function readOne(kind,id){
  const u=unread(kind,id);
  if(u)return markRead([u.token]);
}
function openUpdate(token){
  const u=arr(store.unread).find(x=>x.token===token);
  if(!u||!findUpdate(u))return;
  if(['tasks','files'].includes(u.kind)){show(u.kind,u.id);return;}
  modal={kind:'announcement'};
  $('#panel-title').textContent=u.kind==='exams'?'考试安排':'学校公告';
  body.innerHTML=updateDetail(u);
  panel.scrollTop=0;
  panel.querySelector('[data-action=close]').focus({preventScroll:true});
  return markRead([token]);
}

function teamAlert(){
  const posts=store.tasks.filter(teamOpen).sort((a,b)=>when(b.updated).localeCompare(when(a.updated)));
  const alert=$('#team-alert');
  updateIndicators(posts.length);
  alert.hidden=!posts.length||(ui.view==='tasks'&&ui.tab==='teams');
  alert.innerHTML=alert.hidden?'':`<button class="team-notice" data-action="teams"><strong>数模招募 · ${posts.length} 条待查看</strong><span>${e(posts[0].title)}　${e(when(posts[0].updated))}</span>${icon('arrow')}</button>`;
}
function showTeams(){
  changeView('tasks');
  ui.course=ui.query='';ui.tab='teams';ui.sort='new';ui.page=1;
  const route=new URL(window.location.href);
  route.searchParams.set('view','teams');window.history.replaceState(null,'',route);
  render();
}
function teamDetail(t,s,history) {
  const first=t.history?.[0]||t;
  return `<div class="detail-top">${subject(t.course)}${badge(s==='cancelled'?'已结束':t.done?'已查看':'招募通知',s)}</div>
    <h3 class="item-name">${e(t.title)}</h3>
    <dl class="facts">
      <dt>发布时间</dt><dd>${e(when(first.at))}（北京时间）</dd>
      <dt>群聊</dt><dd>QQ · ${e(t.group)}</dd>
      <dt>发言人</dt><dd>${e(t.sender||'通知未显示')}</dd>
      <dt>缺口</dt><dd>${t.vacancies?e(t.vacancies)+' 人':'人数未明确'}　${e(t.role||'分工请看原文')}</dd>
      ${t.deadline?'<dt>联系截止</dt><dd>'+deadlineView(t,true)+'</dd>':''}
    </dl>
    ${section('招募原文与后续',history)}
    <p class="hint">${e(t.notes)}</p>
    ${s==='cancelled'?'':action('finish',t.done?'恢复为待查看':'标记已查看',t.id,'primary')}`;
}
const isEnrollment=t=>['enrollment','school'].includes(t.kind);
const fromCampus=t=>!!t.officialId;
function taskRow(t) {
  const s=taskState(t), id=e(t.id);
  if(teamPost(t)) return `<article class="task-row team-line"><button data-action="task" data-value="${id}">
    <span class="row-main"><span class="row-title">${mark('tasks',t.id)}${e(t.title)}</span>
      <span class="metadata">${[t.group,t.sender,when(t.history?.[0]?.at||t.updated)].filter(Boolean).map(v=>'<span>'+e(v)+'</span>').join('')}</span>
    </span>${t.deadline?deadlineView(t):''}${badge(s==='cancelled'?'已结束':t.done?'已查看':'待查看',s)}${icon('arrow')}</button></article>`;
  const sub=[subject(t.course),e(t.platform),t.steps?.length?`${arr(t.checked).length}/${t.steps.length} 项`:''].filter(Boolean);
  if(isEnrollment(t)||fromCampus(t))sub.splice(1,0,...[t.starts?e(when(t.starts))+' 开始':'',e(t.source)].filter(Boolean));
  return `<article class="task-row ${s==='done'?'finished':''}">
    ${s==='cancelled'?'':`<label><input type="checkbox" aria-label="标记完成 ${e(t.title)}" data-done="${id}" ${t.done?'checked':''}></label>`}
    <button data-action="task" data-value="${id}">
      <span class="row-main"><span class="row-title">${mark('tasks',t.id)}${e(t.title)}</span><span class="metadata">${sub.map(v=>`<span>${v}</span>`).join('')}</span></span>
      ${s!=='open' ? badge(statusText[s],s):''}
      ${deadlineView(t)}${icon('arrow')}
    </button></article>`;
}
function fileRow(f,small=false) {
  const ext=String(f.ext||'').replace(/^\./,'').toUpperCase();
  const type=ext==='PDF'?'pdf':/^PPT/.test(ext)?'slides':/^DOC/.test(ext)?'word':/ZIP|RAR|7Z/.test(ext)?'archive':'';
  const meta=[small?'':subject(f.course),e(f.category),e(f.chapter),e(f.version),f.task_id&&!small?'<span class="related">关联待办</span>':''].filter(Boolean);
  return `<article class="file-line">
    <button data-action="file" data-value="${e(f.id)}"><span class="format ${type}">${e(ext.slice(0,5))||icon('folder')}</span>
      <span class="row-main"><span class="row-title">${mark('files',f.id)}${e(f.title||f.name||'未命名资料')}</span>
      <span class="metadata">${meta.map(v=>`<span>${v}</span>`).join('')}</span></span>
      ${small?'':`<span class="file-date">${e(when(f.at).slice(0,10))}</span>`}</button>
    ${f.state==='ready'?action('open','打开',f.id,'text-action'):badge(statusText[f.state]||'待确认',f.state==='pending'?'pending':'missing')}
  </article>`;
}
function examPhase(x, now) {
  const at=value=>Date.parse(value.replace(' ','T')+':00+08:00');
  const windowed=x.mode==='window';
  if(x.cancelled) return {key:'cancelled',label:'已取消'};
  if(+now>=at(x.end)) return {key:'past',label:'已结束'};
  const remaining=(stamp,label)=>label+dueInfo(stamp,now).label.replace(/^还剩 /,'');
  if(+now<at(x.start)) return {key:'next',label:remaining(x.start,windowed?'距开放 ':'距开考 ')};
  if(x.pause&&+now>=at(x.pause)&&+now<at(x.resume))
    return {key:'break',label:remaining(x.resume,'距下半场 ')};
  const until=x.pause&&+now<at(x.pause)?x.pause:x.end;
  return {key:'running',label:remaining(until,windowed?'已开放 · 距关闭 ':until===x.pause?'距上半场结束 ':'距结束 ')};
}
function examTimes(x) {
  const time=v=>v.slice(11);
  if(x.start.slice(0,10)!==x.end.slice(0,10))
    return `${x.start} 至 ${x.end}`;
  return time(x.start)+'–'+(x.pause?time(x.pause)+'、'+time(x.resume)+'–':'')+time(x.end);
}
function examDate(x) {
  return dateFmt.format(new Date(x.start.slice(0,10)+'T00:00:00+08:00'));
}
function examRows(now) {
  // An open multi-day window must not hide an earlier seated exam.
  const milestone=x=>x.mode==='window'&&x.key==='running'?x.end:x.start;
  return store.exams.map(x=>({...x,...examPhase(x,now)}))
    .sort((a,b)=>milestone(a).localeCompare(milestone(b)));
}
const examActive=x=>!['cancelled','past'].includes(x.key);
function examSource(x) {
  const link=x.sourceUrl?safeLink(x.sourceUrl,'查看排考表'):'';
  const info=x.revision>1?'本机已调整':x.source?'':'本机录入';
  return [info,e(x.source),link].filter(Boolean).join(' · ');
}
function examLabel(x) {
  return `<span class="exam-left" data-exam-left="${e(x.id)}" aria-live="off">${e(x.label)}</span>`;
}
let examSignature='',examMinute=-1;
function syncExams(now,force=false) {
  const minute=Math.floor(+now/60000);
  if(!force&&minute===examMinute) return;
  examMinute=minute;
  const rows=examRows(now);
  const signature=rows.map(r=>r.id+':'+r.key).join(',');
  if(force||examSignature!==signature) {
    examSignature=signature;
    const active=rows.filter(examActive);
    $('#exam-total').textContent=active.length;
    const top=active[0],preview=$('#exam-preview');
    preview.hidden=ui.view!=='tasks'||!top;
    const period=top&&top.start.slice(0,10)===top.end.slice(0,10)?top.start.slice(0,4)+'年'+examDate(top)+'　':'';
    preview.innerHTML=preview.hidden?'':`<button type="button" class="next-exam" data-action="view" data-value="exams">
      <span class="exam-marker">${top.key==='next'?'下一场考试':top.key==='break'?'场间休息':top.mode==='window'?'考试已开放':'正在考试'}</span>
      <span class="exam-what"><strong>${e(top.course)}</strong>
        <span>${e(period+examTimes(top))}　${e(top.room||'考场待定')}</span></span>
      ${examLabel(top)}${icon('arrow')}</button>`;
    if(!force&&ui.view==='exams') examResults(rows);
  }else{
    const labels=new Map(rows.map(x=>[x.id,x.label]));
    document.querySelectorAll('[data-exam-left]').forEach(el=>putText(el,labels.get(el.dataset.examLeft)||''));
  }
}
function examResults(rows=examRows(new Date())) {
  const q=keyOf(ui.query);
  const list=rows.filter(x=>(!ui.course||ui.course===x.course)&&
    (!q||keyOf([x.course,x.room,x.note,x.start,x.end,examDate(x),examTimes(x)].join(' ')).includes(q)));
  const tabs=[['next','待考与进行中',examActive],['past','已结束',x=>x.key==='past'],['all','全部',()=>true]];
  $('#tabs').innerHTML=tabs.map(([v,title,pass])=>
    `<button data-action="tab" data-value="${v}" aria-pressed="${ui.tab===v}">${title}<span>${list.filter(pass).length}</span></button>`).join('');
  const show=list.filter(tabs.find(t=>t[0]===ui.tab)[2]);
  const active=show.filter(examActive);
  const items=[...active,...show.filter(x=>!examActive(x)).reverse()];
  let html='';
  for(const x of items) {
    const mode=x.mode==='window'?'线上考试窗口':x.key==='break'?'场间休息':x.key==='running'?'考试中':'';
    const first=x===active[0]&&ui.tab!=='past';
    html+=`<article class="exam-row ${first?'nearest':''} ${examActive(x)?'':'exam-closed'}">
      <div class="exam-day"><span>${e(x.start.slice(0,4))} 年</span><strong>${e(examDate(x))}</strong></div>
      <div class="exam-description"><h2>${mark('exams',x.id)}${e(x.course)}${mode?badge(mode,'ready'):''}</h2>
      <div class="exam-place"><strong>${e(examTimes(x))}</strong><span>${e(x.room||'考场待定')}</span></div>
      ${x.note?`<p class="hint">${e(x.note)}</p>`:''}
      <p class="hint">${examSource(x)}</p></div>
      <div class="exam-side">${examLabel(x)}${unread('exams',x.id)?action('read-exam','标为已读',x.id,'text-action'):''}${action('exam','修改',x.id,'text-action')}</div>
    </article>`;
  }
  if(!items.length) html=`<div class="exam-empty"><p>${!rows.length?'尚未添加考试。':q||ui.course?'没有符合筛选条件的考试。':'此分类暂无考试。'}</p>
    ${rows.length?action('reset','查看全部考试'):action('exam','添加考试')}</div>`;
  $('#results').innerHTML=html+'<p class="hint exam-foot">时间均为北京时间。考试结束后自动归入「已结束」，交卷情况请以平台或老师的记录为准。若有调考，请核对最新通知并点「修改」。</p>';
}
function examForm(x) {
  const date=(s='')=>s.slice(0,10);
  const hm=(s='')=>s.slice(11);
  const clock=(title,name,s,required='required')=>field(title,name,hm(s),'','type="time" '+required);
  const windowed=x?.mode==='window';
  return `<form id="exam-form" class="form">
    ${field('课程','course',x?.course||ui.course,'输入或选择课程','required list="course-options" maxlength="100"')}
    ${field('考场或平台','room',x?.room||'','待定可留空','maxlength="100"')}
    <label class="field">考试类型<select name="mode" id="exam-mode">${options([['exam','固定场次'],['window','线上考试窗口']],x?.mode||'exam')}</select></label>
    <div class="columns">${field('开始日期（北京时间）','date',date(x?.start),'','type="date" required')}
    <div id="exam-end-date" ${windowed?'':'hidden'}>${field('关闭日期','endDate',windowed?date(x.end):'','','type="date"')}</div></div>
    <div class="columns">${clock('开始时间','start',x?.start)}${clock('结束时间','end',x?.end)}</div>
    <details id="exam-split" ${windowed?'hidden':''} ${x?.pause?'open':''}><summary>分上、下半场（可选）</summary>
      <div class="columns">${clock('上半场结束','pause',x?.pause,'')}${clock('下半场开始','resume',x?.resume,'')}</div></details>
    <label class="field">备注<textarea name="note" maxlength="600" rows="3">${e(x?.note)}</textarea></label>
    ${x?`<p class="hint">原记录依据　${examSource(x)}</p><label class="check"><input name="cancelled" type="checkbox" ${x.cancelled?'checked':''}>该场已取消</label>`:''}
    <div class="actions"><button class="primary">保存考试</button>${action('close','放弃修改','','text-action')}</div></form>`;
}
function examPayload(fields,entry){
  const stamp=(date,time)=>time?date+' '+time:'';
  const windowed=fields.mode==='window';
  if(!fields.course) throw new Error('请填写考试课程。');
  if(windowed&&!fields.endDate) throw new Error('请填写线上考试的关闭日期。');
  return {id:entry.id,revision:entry.revision,course:fields.course,room:fields.room,mode:fields.mode,
      start:stamp(fields.date,fields.start),end:stamp(windowed?fields.endDate:fields.date,fields.end),
      pause:windowed?'':stamp(fields.date,fields.pause),resume:windowed?'':stamp(fields.date,fields.resume),
      note:fields.note,cancelled:fields.cancelled==='on'};
}
function render() {
  const isTasks=ui.view==='tasks',monitoring=ui.view==='monitor';
  $('#results').setAttribute('aria-busy','false');
  const exams=ui.view==='exams';
  $('#title').textContent=monitoring?'监测群聊':exams?'期末考试':isTasks?'我的待办':'资料索引';
  $('#exam-btn').hidden=!exams;
  $('#paste-btn').hidden=monitoring||exams;
  $('#rules-btn').hidden=!monitoring;
  $('#monitor-status').hidden=!monitoring;
  $('#order').hidden=monitoring||exams;
  $('#rule-total').textContent=groupRows().rows.length;
  $('#rule-total').title='已配置群聊数，按平台分别统计';
  tickClock(true);
  $('#task-total').textContent=store.tasks.filter(t=>!t.done&&t.status!=='cancelled').length;
  $('#file-total').textContent=store.files.length;
  document.querySelectorAll('.views button').forEach(b=>{
    if(b.dataset.value===ui.view) b.setAttribute('aria-current','page'); else b.removeAttribute('aria-current');
  });
  courses=unique((exams?store.exams:[...store.tasks,...store.files,...arr(store.settings.rules),...arr(store.settings.folders)]).map(o=>o.course));
  if(!courses.includes(ui.course)) ui.course='';
  const all=optionList('全部课程',courses);
  const menu=$('#courses'), scroll=menu.scrollTop;
  menu.innerHTML=all.map(([v,l],i)=>`<button data-action="course" data-value="${e(v)}" ${ui.course===v?'aria-current="true"':''}><i class="bullet c${(i-1)%7}"></i>${e(l)}</button>`).join('');
  menu.scrollTop=scroll;
  $('#mobile-course').innerHTML=options(all,ui.course);
  $('#category').hidden=isTasks||monitoring||exams;
  const categories=unique(store.files.map(f=>f.category));
  if(!categories.includes(ui.category)) ui.category='';
  $('#category').innerHTML=options(optionList('全部分类',categories),ui.category);
  $('#query').placeholder=monitoring?'搜索完整群名、课程或发言人':exams?'搜索考试课程、考场或日期':isTasks?'搜索任务、课程或要求':'搜索课件名、章节或老师';
  $('#query').value=ui.query;
  $('#order').innerHTML=options([...(isTasks?[['deadline','截止时间最早']]:[]),['new','最近更新'],['name','按名称排序']],ui.sort);
  results();
}
function empty(filtered) {
  const isTasks=ui.view==='tasks';
  let title='从第一条群消息开始',help='把老师的通知粘贴进来，或在接收设置里添加课程群。明确的作业会出现在这里，时间和要求不清楚的请到「待确认」查看。';
  let buttons=action('settings','设置课程群','','primary')+action('paste','粘贴消息');
  if(isTasks && !store.tasks.length && store.settings.enabled && store.settings.rules.length){
    const count = store.settings.rules.length;
    title='暂时没有待办';
    help='已配置 '+count+' 条群规则。'+(store.health.last==='尚未收到匹配的消息'?'还没有收到符合条件的群通知。':'')+'新作业会显示在这里，单独的课件会进入资料索引。';
    buttons=action('settings','查看接收状态','','primary');
  }
  if(filtered) {
    title='没有符合条件的记录';help='换个关键词，或查看全部课程和状态。';buttons=action('reset','清除筛选');
  } else if(!isTasks){
    title='把散落的课件放在一起';help='添加课程文件夹后，新资料会自动进入索引。要收录已保存的课件，请在接收设置中选择「索引已有文件」。';buttons=action('settings','设置课程文件夹','','primary');
  } else if(store.tasks.length){
    title='当前没有未完成的待办';help='新任务会按截止时间排列。可以回看以前的任务，或粘贴新通知。';buttons=action('reset','查看所有任务')+action('paste','粘贴消息');
  }
  if(isTasks&&store.files.length&&!filtered)buttons+=action('view',`查看 ${store.files.length} 份资料`,'files','text-action');
  return `<div class="empty">${$('#illustration').innerHTML}<h2>${title}</h2><p class="muted">${help}</p><div class="actions">${buttons}</div></div>`;
}
const channels=['QQ','微信'];
const keyOf=v=>String(v||'').replace(/\s+/g,'').toLowerCase();
function groupRows() {
  const records=store.monitor||{};
  const match=(a,b)=>a.source===b.source&&keyOf(a.group)===keyOf(b.group);
  const history=arr(records.history);
  const received=arr(records.received).filter(v=>!arr(records.teamReceipts).some(r=>match(r,v)));
  const rules=arr(store.settings.rules);
  const rows=[];
  for(const source of channels) {
    for(const rule of rules.filter(r=>r.source===source||r.source==='任意')){
      const entry={source,group:rule.group};
      let row=rows.find(r=>match(r,entry));
      if(!row){
        row={...entry,rules:[],history:history.filter(v=>match(v,entry)),received:received.filter(v=>match(v,entry))};
        rows.push(row);
      }
      row.rules.push(rule);
    }
  }
  const unlisted=v=>!rows.some(r=>match(v,r));
  const candidates=arr(records.candidates).map((v,index)=>({...v,index})).filter(unlisted);
  const prior=[...history.filter(unlisted).map(v=>({...v,kind:'历史核对'})),
      ...received.filter(unlisted).map(v=>({...v,kind:'过往实收'}))];
  return {rows,candidates,prior};
}
function schoolStatus(campus){
  if(!campus.at)return '等待首次核对';
  if(!campus.ok)return when(campus.at)+' · 官网暂时无法读取';
  return when(campus.at)+' · '+(campus.total?campus.success+' / '+campus.total+' 个栏目可读，':'')+
    '匹配 '+campus.matched+' 条，新增待办 '+campus.added+' 条';
}
function officialFeed(query){
  const campus=store.catchup?.school||{};
  const enabled=store.settings.scutNotices&&store.settings.enabled&&store.settings.qqCatchup;
  const links=arr(campus.sources).map(s=>`<dt>${s.ok?e(s.read)+' 条':'访问失败'}</dt><dd>${safeLink(s.url,s.name)}
    ${s.ok?' · 匹配 '+e(s.matched):s.lastOk?' · 上次成功 '+e(when(s.lastOk)):''}</dd>`).join('');
  const known=new Set(store.tasks.map(t=>t.officialId));
  const items=arr(campus.items).filter(x=>!known.has(x.id)&&
      (!query||[x.source,x.title,x.topic].join(' ').toLowerCase().includes(query)));
  const other=items.map(x=>`<div class="section-head"><p class="muted">${mark('school',x.id)}${e(x.date)} · ${e(x.source)}<br><span data-announcement="${e(x.id)}">${safeLink(x.url,x.title)}</span>
    ${x.deadline?'<br>待核对　'+(x.starts?e(x.starts)+' 至 ':'截止 ')+e(x.deadline):''}</p>
    ${x.stale?'上次记录':action('school','加入待确认',x.id)}</div>`).join('');
  return `<section class="coverage"><div class="section-head"><strong>华工官网公告</strong>${enabled?action('recheck','立即回查'):'自动回查已暂停'}</div>
    <p>${e(schoolStatus(campus))}</p>
    ${links?`<details><summary>查看各栏目读取结果</summary><dl>${links}</dl></details>`:''}
    <p class="hint">下方列出已建待办。选报、交流、资助等公告可按需加入，具体安排以学校原文为准。</p>
    ${other?`<details open><summary>其他相关公告（${items.length}）</summary>${other}</details>`:''}
  </section>`;
}
function catchupSummary(){
  const s=store.settings,meta=store.catchup||{},check=meta.last||{},campus=meta.school||{};
  const files=meta.materials||{};
  if(!s.qqCatchup)return '';
  const summary=check.at?`${when(check.at)} · ${check.reason} · 本次补录或更新 ${check.added} 条`:'还没有回查记录';
  const source=check.at?(check.windowsOk===null?'仅文件触发':check.windowsOk?`通知中心匹配 ${check.windows} 条`:'无法读取通知中心')+`，群记录文件匹配 ${check.local} 条`:'';
  const uni=s.scutNotices?schoolStatus(campus):'';
  return `<section class="coverage"><div class="section-head"><strong>QQ 打开时回查</strong>
    ${s.enabled?action('recheck','立即回查'):'群接收已暂停'}</div>
    <dl><dt>触发状态</dt><dd>${e(store.health.qqTriggers||'等待接收器')}</dd>
      <dt>最近一次</dt><dd>${e(summary)}</dd>
      <dt>14 天暂存</dt><dd>${e(meta.retained||0)} 条${source?' · '+e(source):''}</dd>
      <dt>资料补查</dt><dd>${files.at?e(when(files.at))+' · 本次补齐 '+e(files.added)+' 份':'等待首次补查'}${files.errors?' · 有 '+e(files.errors)+' 项未读完，请稍后回查':''}　<a href="/?view=files">资料索引</a></dd>
      <dt>下载文件夹</dt><dd>${s.enabled&&s.downloadWatch?'限顶层 · 已登记群文件名及复变英文课件':'未启用匹配'}</dd>
      ${check.groups?.length?`<dt>涉及群聊</dt><dd>${e(check.groups.join('、'))}</dd>`:''}
      ${uni?`<dt>华工官网</dt><dd>${e(uni)}　<a href="/?view=official">公告与来源</a>　<a href="/?view=enrollment">选课事项</a></dd>`:''}
    </dl>
    ${check.errors?'<p class="callout">部分记录读取失败，请检查本地文件或重新回查。</p>':''}
    <p class="hint">回查可读通知、本机暂存和指定群记录文件。助手无法直接读取 QQ 群历史或下载群文件。空结果不代表群里没有消息。资料补查和官网公告不计入 QQ 实收。</p></section>`;
}
function monitorSummary(count,pending) {
  const rec=store.monitor||{},s=store.settings,h=store.health;
  const active=s.enabled&&(count>0||s.teamWatch?.enabled);
  const message=!s.enabled?'自动接收已关闭':!active?'尚未添加群聊规则':'自动接收已开启';
  const stamp=when(rec.checkedAt);
  return `<div class="coverage">
    <div class="section-head"><strong>${e(message)}</strong>
      ${pending?action('tab',`${pending} 个候选群待核对`,'candidates','candidate-link'):''}
    </div>
    <p>已配置 ${count} 个群聊，按平台分别统计。${active?'能否收到消息取决于下方接收状态。':'当前不会自动处理新群消息。'}</p>
    <dl><dt>系统通知</dt><dd>${e(h.windows||'状态未知')}</dd>
      <dt>QQ 接收</dt><dd>${e(h.qq||'状态未知')}</dd></dl>
    <p class="hint">${e(rec.coverage||'这里只显示本机已有规则和记录，无法判断是否覆盖了所有课程群。')}${stamp?`<span class="checked-at">核对于 ${e(stamp)}（北京时间）</span>`:''}</p>
  </div>`;
}
function monitorRow(r) {
  const receipts=r.received.filter(x=>x.at&&Number(x.count)>0).sort((a,b)=>when(b.at).localeCompare(when(a.at)));
  const count=receipts.reduce((sum,x)=>sum+Number(x.count),0);
  const scope=r.rules.map(rule=>{
    const people=String(rule.senders||'').split(/[,，、;；\n]/).map(v=>v.trim()).filter(Boolean);
    return `<div class="rule-summary">${subject(rule.course)}
      <span>发言人　${e(people.length?people.join('、'):'全群成员')}</span>
      ${rule.source==='任意'?'<span class="hint">同一条规则适用于 QQ 和微信</span>':''}</div>`;
  }).join('');
  const history=r.history.map(h=>`<p class="hint">历史核对　${e([when(h.at),h.note].filter(Boolean).join(' · '))}</p>`).join('');
  const on=store.settings.enabled;
  return `<article class="monitored-group">
    <div class="group-main"><h3>${e(r.group)}</h3>${scope}${history}</div>
    <div class="group-receipt">
      ${badge(!on?'接收已关闭':count?'有实收记录':'待验证实收',!on?'cancelled':count?'ready':'review')}
      <span>${count?`最近实收　${e(when(receipts[0].at))}`:'暂无实收记录'}</span>
      ${count?`<span class="hint">累计 ${e(count)} 条</span>`:''}
    </div>
  </article>`;
}
function monitorResults() {
  const {rows,candidates,prior}=groupRows();
  const query=keyOf(ui.query);
  const matches=entry=>(!ui.course||(entry.rules||[entry]).some(rule=>rule.course===ui.course))
    && (!query||keyOf(JSON.stringify(entry)).includes(query));
  $('#monitor-status').innerHTML=monitorSummary(rows.length,candidates.length)+catchupSummary()+(store.settings.teamWatch?.enabled?teamFeed():'');
  const tabs=[['all','全部群聊',rows.length],...channels.map(s=>[s,s,rows.filter(r=>r.source===s).length]),['candidates','候选群',candidates.length]];
  $('#tabs').innerHTML=tabs.map(([val,label,n])=>
    `<button data-action="tab" data-value="${val}" aria-pressed="${ui.tab===val}">${label}<span>${n}</span></button>`).join('');
  const platform=entry=>['all','candidates'].includes(ui.tab)||entry.source===ui.tab;
  const list=rows.filter(g=>matches(g)&&platform(g));
  const pending=candidates.filter(c=>matches(c)&&platform(c));
  let html='';
  if(ui.tab!=='candidates'){
    html+='<p class="hint monitoring-help">实收只统计助手实际接到的群消息。历史核对用于确认群名，不能证明当前能收到新消息。</p>';
    for(const source of channels){
      if(ui.tab!=='all'&&ui.tab!==source) continue;
      const groups=list.filter(r=>r.source===source);
      if(!groups.length&&(query||ui.course)) continue;
      html+=`<section class="monitor-section"><div class="section-head">
        <h2>${source}<span>${groups.length} 个群聊</span></h2>${action('new-rule','添加群聊',source,'text-action')}</div>
        ${groups.map(monitorRow).join('')||'<p class="hint">这个平台还没有配置群聊。</p>'}</section>`;
    }
  }
  if(pending.length||ui.tab==='candidates'){
    html+=`<section class="monitor-section candidate-list"><div class="section-head"><h2>可能遗漏的群聊<span>${pending.length} 个</span></h2></div>
      <p class="hint">以下群聊未加入当前规则。请核对群名、对应课程和发言人，保存后才会生效。</p>
      ${pending.map(c=>`<article class="monitored-group">
        <div class="group-main"><h3>${e(c.group)}</h3>
          <div class="metadata"><span>${e(c.source)}</span>${subject(c.course)}</div><p class="hint">${e(c.reason)}</p></div>
        ${action('candidate','预填规则',c.index)}
      </article>`).join('')||'<p class="muted">当前范围内没有候选群。</p>'}</section>`;
  }
  if(ui.tab!=='candidates'){
    const other=prior.filter(p=>matches(p)&&platform(p));
    if(other.length) html+=`<details class="orphan-receipts"><summary>未匹配当前规则的旧记录（${other.length}）</summary>
      ${other.map(p=>`<p class="hint">${e([p.kind,p.source,p.group,when(p.at),p.note].filter(Boolean).join(' · '))}</p>`).join('')}</details>`;
  }
  if((query||ui.course)&&!(ui.tab==='candidates'?pending.length:list.length+pending.length)) html+=empty(true);
  $('#results').innerHTML=html;
}
function results(){
  teamAlert();
  if(ui.view==='exams'){examResults();return;}
  if(ui.view==='monitor'){monitorResults();return;}
  const isTasks=ui.view==='tasks', query=ui.query.trim().toLowerCase();
  const rows=store[ui.view].filter(v=>(!ui.course||v.course===ui.course)&&(!ui.category||v.category===ui.category)&&(!query||JSON.stringify(v).toLowerCase().includes(query)));
  const filters=isTasks?[
    ['open','未完成',t=>!t.done&&t.status!=='cancelled'],['review','待确认',t=>taskState(t)==='review'],
    ['teams','数模招募',teamPost],
    ['enrollment','选课',isEnrollment],
    ['official','学校官网',fromCampus],
    ['done','已完成',t=>taskState(t)==='done'],['all','全部',()=>true]
  ]:[['all','全部资料',()=>true],['ready','可打开',f=>f.state==='ready'],['missing','待补原件',f=>f.state!=='ready'],['linked','关联待办',f=>!!f.task_id]];
  $('#tabs').innerHTML=filters.map(([k,l,pass])=>`<button data-action="tab" data-value="${k}" aria-pressed="${ui.tab===k}">${l}<span>${rows.filter(pass).length}</span></button>`).join('');
  const visible=rows.filter(filters.find(f=>f[0]===ui.tab)[2]);
  if(isTasks&&ui.tab==='teams'){
    visible.sort((a,b)=>Number(teamOpen(b))-Number(teamOpen(a))||String(b.updated).localeCompare(String(a.updated)));
    $('#results').innerHTML=teamFeed()+(visible.map(t=>taskRow(t)).join('')||
      (query||ui.course?empty(true):'<p class="exam-empty">暂未收到符合条件的招募通知。</p>'));
    return;
  }
  const name=o=>String(o.title||o.name||'');
  const recent=o=>when(o.updated||o.at);
  const due=o=>when(o.deadline)||'9999';
  visible.sort((a,b)=>ui.sort==='name'?name(a).localeCompare(name(b),'zh-CN',{numeric:true}):ui.sort==='new'?recent(b).localeCompare(recent(a)):due(a).localeCompare(due(b))||recent(b).localeCompare(recent(a)));
  const pages=Math.ceil(visible.length/rowsPerPage);
  ui.page=Math.min(ui.page,pages||1);
  let previous='',html='';
  for(const row of visible.slice((ui.page-1)*rowsPerPage,ui.page*rowsPerPage)){
    if(isTasks&&ui.sort==='deadline'&&ui.tab==='open'){
      const {group,late}=dueInfo(row.deadline);
      html+=`<h2 data-due-group="${e(when(row.deadline))}" class="list-group ${late?'urgent':''}" ${group===previous?'hidden':''}>${group}</h2>`;
      previous=group;
    }
    html+=isTasks?taskRow(row):fileRow(row);
  }
  if(pages>1) html+=`<div class="pager"><button data-action="prev" ${ui.page===1?'disabled':''}>上一页</button>${ui.page} / ${pages}<button data-action="next" ${ui.page===pages?'disabled':''}>下一页</button></div>`;
  $('#results').innerHTML=(isTasks&&ui.tab==='official'?officialFeed(query):'')+(html||empty(query||ui.category||ui.course||!['open','all'].includes(ui.tab)));
}

function field(label,name,value='',placeholder='',extra='') {
  return `<label class="field">${e(label)}<input name="${name}" value="${e(value)}" placeholder="${e(placeholder)}" autocomplete="off" ${extra}></label>`;
}
function section(title,html) {
  return `<section class="detail-section"><h3>${e(title)}</h3>${html}</section>`;
}
function bullets(values) {
  return values?.length?`<ul>${arr(values).map(s=>`<li class="pre">${linked(s)}</li>`).join('')}</ul>`:'<p class="hint">通知中没有明确说明</p>';
}
function taskDetail(t) {
  const s=taskState(t);
  const files=store.files.filter(f=>f.task_id!=null&&String(f.task_id)===String(t.id));
  const messages=arr(t.history).filter(v=>v?.text);
  const history=messages.map((v,i)=>`<blockquote id="task-source-${i}" tabindex="-1"><div class="hint">${e([v.source,v.group,v.sender,v.method,when(v.at)].filter(Boolean).join(' · '))}</div><p class="pre">${linked(v.text)}</p></blockquote>`).join('');
  if(teamPost(t))return teamDetail(t,s,history);
  const portals=new Map([
    ['百步梯学堂','https://bbtxt.scut.edu.cn/'],['百步梯','https://bbtxt.scut.edu.cn/'],
    ['学习通','https://www.xuexitong.com/'],['雨课堂','https://www.yuketang.cn/'],
    ['优学院','https://www.ulearning.cn/'],['中国大学MOOC','https://www.icourse163.org/'],
    ['腾讯文档','https://docs.qq.com/'],['问卷星','https://www.wjx.cn/'],['GitHub','https://github.com/']
  ]);
  const refs=arr(t.links).filter(a=>safeLink(a?.url,'查看'));
  const direct=safeLink(t.submit_url,'查看')?t.submit_url:refs.find(a=>/提交入口|提交链接|提交地址/.test(a.label))?.url;
  const destination=direct||refs.find(a=>/平台首页/.test(a.label))?.url||portals.get(t.platform);
  const target=destination?new URL(destination):null;
  const homepage=!direct||(target.pathname==='/'&&!target.search&&!target.hash);
  const submit=safeLink(destination,homepage?'平台首页':'打开提交链接');
  const work=/作业|题目|实验说明|指导书|练习|习题|任务书|实现|编程/;
  const report=/报告|撰写|排版|封面|页数|字数|截图|格式规范/;
  const groups={work:[],report:[],other:[]},seen=new Set([target?.href]),names=new Map();
  for(const ref of refs){
    const url=new URL(ref.url);
    if(seen.has(url.href)) continue;
    seen.add(url.href);
    const origin=messages.find(v=>String(v.text).includes(ref.url));
    const before=String(origin?.text||'').split(ref.url)[0].split(/[。；，\n]/).pop().slice(-32);
    const label=String(ref.label||'参考链接');
    const match=report.test(label)||work.test(label)?label:before;
    const key=report.test(match)?'report':work.test(match)?'work':'other';
    const name=label==='参考链接'?({report:'报告说明',work:'作业说明',other:url.hostname})[key]:label;
    const n=(names.get(name)||0)+1;
    names.set(name,n);
    groups[key].push(safeLink(url.href,n>1?name+' '+n:name));
  }
  function requirements(values,key,pattern) {
    const source=messages.findIndex(v=>arr(values).some(x=>x&&String(v.text).includes(x)));
    const index=source>=0?source:messages.findIndex(v=>pattern.test(v.text));
    const refs=groups[key].slice();
    if(history) refs.push(`<a href="#task-source-${Math.max(0,index)}">${messages[Math.max(0,index)]?.summary?'查看核对依据':index<0?'查看通知原文':key==='report'?'查看报告原文':'查看作业原文'}</a>`);
    return bullets(values)+(refs.length?`<p class="actions">${refs.join('')}</p>`:'');
  }
  const links=groups.other;
  const enroll=isEnrollment(t);
  const campus=t.kind==='campus';
  return `<div class="detail-top">${subject(t.course)}${badge(statusText[s],s)}</div>
    <h3 class="item-name">${e(t.title)}</h3>
    <dl class="facts">
      ${t.starts?'<dt>开放时间</dt><dd>'+e(when(t.starts))+'（北京时间）</dd>':''}
      <dt>截止时间</dt><dd>${deadlineView(t,true)}</dd>
      <dt>${enroll?'选课平台':campus?'办理平台':'提交平台'}</dt><dd>${e(t.platform||'未说明')}　${enroll?safeLink(destination,'打开教务系统'):campus?safeLink(destination,'打开办理入口'):submit||'<span class="hint">暂无提交链接</span>'}</dd>
    </dl>
    <div class="actions">
      ${s==='cancelled'?'':action('finish',t.done?'恢复为未完成':'标记完成',t.id,'primary')}
      ${s==='review'?action('confirm','确认为待办',t.id):''}
    </div>
    <details><summary>编辑名称、日期与状态</summary>
      <form class="form" id="edit">
        ${field('任务名称','title',t.title,'','required maxlength="300"')}
        ${field('截止日期或时间（北京时间）','deadline',when(t.deadline),'YYYY-MM-DD 或 YYYY-MM-DD HH:MM','maxlength="16"')}
        <label class="field">任务状态<select name="status">${options([['open','正式待办'],['review','待确认'],['cancelled','已取消']],t.status)}</select></label>
        <button class="outline">保存更改</button>
      </form>
    </details>
    ${t.notes?section('补充说明',`<p class="pre">${linked(t.notes)}</p>`):''}
    ${section(enroll?'选课要求':campus?'办理要求':'作业要求',enroll||campus?bullets(t.requirements):requirements(t.requirements,'work',work))}
    ${enroll||campus?'':section('报告要求',requirements(t.report,'report',report))}
    ${campus&&groups.work.length+groups.report.length?section('相关材料',[...groups.work,...groups.report].join('　')):''}
    ${enroll&&groups.work.length?section('选课材料',groups.work.join('　')):''}
    ${links.length?section('通知中的链接',`<div class="action-list">${links.join('')}</div>`):''}
    ${t.steps?.length?section('执行清单',`<div class="action-list">${t.steps.map((v,i)=>`<label class="check"><input type="checkbox" data-step="${i}" ${arr(t.checked).includes(v)?'checked':''}><span class="step">${linked(v)}</span></label>`).join('')}</div>`):''}
    ${files.length?section('关联资料',files.map(f=>fileRow(f,true)).join('')):''}
    ${history?section('来源与变更记录',history):''}`;
}
function fileDetail(f) {
  const t=item('tasks',f.task_id);
  const facts=[['原文件名',f.name],['资料类别',f.category],['章节',f.chapter],['版本',f.version],['来源',[f.source,f.group,f.sender].filter(Boolean).join(' · ')],['记录时间',when(f.at)]];
  return `<div class="detail-top">${subject(f.course)}${badge(statusText[f.state]||'未知',f.state==='ready'?'ready':'pending')}</div>
    <h3 class="item-name">${e(f.title||f.name)}</h3>
    <dl class="facts">${facts.filter(a=>a[1]).map(([key,v])=>`<dt>${key}</dt><dd>${e(v)}</dd>`).join('')}</dl>
    ${f.state==='ready'?action('open','打开原件',f.id,'primary'):`<p class="callout">${f.state==='missing'?'本地原件已移动或缺失。':'已收到文件提示，尚未找到本地原件。'}请检查课程文件夹，或在接收设置中重新索引已有文件。</p>`}
    ${t?section('相关任务',action('task',t.title,t.id,'text-action')):''}`;
}
function renderDetail() {
  const obj=item(modal.kind,modal.id);
  body.innerHTML=!obj?'<p>这条记录已移除。</p>':modal.kind==='tasks'?taskDetail(obj):fileDetail(obj);
}
function showHealth(){
  const h=store.health;
  if(!$('#health'))return;
  $('#health').innerHTML=`<h3>接收状态</h3><dl class="facts">${[['系统通知',h.windows],['QQ 事件',h.qq],['文件夹',h.watch],['最近活动',h.last]].map(([k,v])=>`<dt>${k}</dt><dd>${e(v||'暂无记录')}</dd>`).join('')}</dl>`;
}
function ruleRow(kind,r={}) {
  const group=kind==='rules';
  return `<div class="rule" data-kind="${kind}">
    ${group?`<label class="field">消息来源<select name="source">${options(['QQ','微信','任意'].map(v=>[v,v]),r.source||'任意')}</select></label>
      ${field('群名称','group',r.group,'群聊完整名称','required')}`:`<div class="wide">${field('文件夹完整路径','path',r.path,'E:\\课程资料\\计组','required')}</div>`}
    ${field('对应课程','course',r.course,'填写课程名','required list="course-options"')}
    ${group?field('发言人（留空即全群）','senders',r.senders,'周老师，学习委员'):''}
    <div class="wide actions">
      ${!group&&r.path?action('import','索引已有文件',r.path):''}
      ${action('remove','移除','','remove')}
    </div></div>`;
}
function settingsForm() {
  const s=store.settings;
  return `<form class="form" id="settings-form">
    <div id="health" class="local-status"></div>
    <label class="check"><input type="checkbox" id="startup" ${store.health.startup?'checked':''}>登录 Windows 后自动启动助手</label>
    <p class="hint">自启开关立即生效。QQ 和微信仍需登录。兼容模式由通知中心变化触发，需实际收到包含群名和正文的通知，才能确认该群接收正常。</p>
    <section class="detail-section">
      <h3>静默接收</h3>
      <label class="check"><input type="checkbox" name="enabled" ${s.enabled?'checked':''}>自动处理符合规则的群消息</label>
      <label class="check"><input type="checkbox" name="downloadWatch" ${s.downloadWatch?'checked':''}>补录 Windows「下载」顶层的匹配课件</label>
      <p class="hint">在 QQ 点下载后，按近 14 天已登记的群文件名或复变英文课件命名规则匹配。每门课有唯一专用目录时另存副本。保留下载原件，不读子目录。关闭群接收也会暂停此功能。</p>
      <p class="hint">此开关同时控制 QQ 事件接入，文件夹独立工作。Windows 的通知访问权限覆盖所有应用，请先配置需要的群。可在系统通知设置里保留通知中心，分别关闭目标应用的声音和横幅。</p>
      ${action('authorize','请求 Windows 通知权限','','text-action')}
    </section>
    <section class="detail-section">
      <h3>QQ 打开时回查</h3>
      <label class="check"><input type="checkbox" name="qqCatchup" ${s.qqCatchup?'checked':''}>回查指定 QQ 群近 14 天的通知</label>
      <label class="check"><input type="checkbox" name="scutNotices" ${s.scutNotices?'checked':''}>同时核对华工校级、学院和校区官网公告</label>
      <p class="hint">匹配的 QQ 群通知在本机加密暂存，关闭回查并保存会清空暂存，已建待办保留。公开公告查询不上传聊天内容，也不登录学校账号。</p>
      ${store.catchup?.folder?'<p class="hint">本地历史补录目录　'+e(store.catchup.folder)+'。按完整群名命名，支持 TXT 和 ChatLab 0.0.2 的 JSON、JSONL。仅处理指定群近 14 天的文本和明确文件名，文件更新即触发。</p>':''}
    </section>
    <section class="detail-section">
      <h3>QQ 数模招募</h3>
      <label class="check"><input type="checkbox" name="teamsEnabled" ${s.teamWatch?.enabled?'checked':''}>接收队伍缺人通知</label>
      ${field('限定 QQ 群全名（选填）','teamsGroup',s.teamWatch?.group||'','留空时匹配数学建模或数模群','maxlength="140"')}
      <p class="hint">留空时按含「数学建模」或「数模」的群标题与发言人识别。只保留招募和能对应的结束通知，不自动发消息。</p>
    </section>
    <section class="detail-section">
      <div class="section-head"><h3>课程群</h3>${action('add','添加群','rules')}</div>
      <p class="hint">群名需与通知完全一致，QQ 事件也可用群号。填写老师的准确昵称，多人用逗号分隔。留空会接收该群所有人的消息。</p>
      <div id="rules">${arr(s.rules).map(r=>ruleRow('rules',r)).join('')}</div>
    </section>
    <section class="detail-section">
      <div class="section-head"><h3>课程文件夹</h3>${action('add','添加文件夹','folders')}</div>
      <p class="hint">每门课使用独立目录。启动和 QQ 回查时会补录已有文件。请勿选整个磁盘或混有私聊的目录。</p>
      <div id="folders">${arr(s.folders).map(r=>ruleRow('folders',r)).join('')}</div>
    </section>
    <div class="settings-bottom actions"><button class="primary">保存接收设置</button>${action('close','关闭','','text-action')}</div>
  </form>`;
}
function pasteForm() {
  return `<form id="paste-form" class="form">
    <p class="muted">粘贴一条通知，或将同一作业的几条补充说明放在一起。请保留原文中的截止时间和链接。</p>
    ${field('课程','course',ui.course,'输入或选择课程','required list="course-options"')}
    <div class="columns">${field('发言人（选填）','sender','','老师或班委昵称')}${field('群名（选填）','group','','来源群聊')}</div>
    <label class="field">通知原文<textarea rows="9" name="text" required placeholder="粘贴老师发布的作业、报告要求或课件通知"></textarea></label>
    <p class="hint">若是过去的消息，建议先把「明天」「下周」换成具体日期。</p>
    <div class="actions"><button class="primary">整理消息</button>${action('close','取消','','text-action')}</div>
  </form>`;
}
function show(kind,id){
  modal={kind,id};
  const exam=kind==='exam'&&id?item('exams',id):null;
  if(exam)modal.revision=exam.revision;
  $('#panel-title').textContent={updates:'未读更新',tasks:'待办详情',files:'资料详情',settings:'接收设置',paste:'粘贴群消息',exam:exam?'修改考试':'添加考试'}[kind];
  if(kind==='updates') body.innerHTML=updatesList();
  else if(['tasks','files'].includes(kind)) renderDetail();
  else body.innerHTML=(kind==='settings'?settingsForm():kind==='exam'?examForm(exam):pasteForm())+
      `<datalist id="course-options">${options(courses.map(v=>[v,v]),'')}</datalist>`;
  if(kind==='settings') showHealth();
  if(!panel.open) panel.showModal();
  if(['tasks','files'].includes(kind)) readOne(kind,id);
  if(exam) readOne('exams',id);
  panel.scrollTop=0;
  if(kind==='paste') body.querySelector(ui.course?'textarea':'input').focus();
  else panel.querySelector('[data-action=close]').focus({preventScroll:true});
}
function closePanel(){
  modal=null;panel.close();
  if(new URLSearchParams(window.location.search).get('view')==='updates'){
    const route=new URL(window.location.href);
    route.searchParams.delete('view');
    window.history.replaceState(null,'',route);
  }
  document.body.append($('#notice'));
  if(reloadDeferred) requestReload();
}
panel.addEventListener('cancel',ev=>{ev.preventDefault();closePanel();});
let lastCourse='';
function changeView(view) {
  const separate=v=>['monitor','exams'].includes(v);
  if(!separate(ui.view)&&separate(view))lastCourse=ui.course;
  if(separate(view))ui.course='';
  else if(separate(ui.view))ui.course=lastCourse;
  Object.assign(ui,{view,tab:view==='tasks'?'open':view==='exams'?'next':'all',category:'',query:'',sort:view==='tasks'?'deadline':'new',page:1});
  if(typeof window!=='undefined'&&window.history?.replaceState){
    const route=new URL(window.location.href);
    if(view==='tasks')route.searchParams.delete('view');
    else route.searchParams.set('view',view);
    route.searchParams.delete('course');
    route.hash='';
    window.history.replaceState(null,'',route);
  }
  render();
}
function prefillRule(r) {
  show('settings');
  const area=$('#rules');
  area.insertAdjacentHTML('beforeend',ruleRow('rules',{
    source:channels.includes(r.source)?r.source:'任意',group:r.group||'',course:r.course||'',senders:''
  }));
  const row=area.lastElementChild;
  row.classList.add('suggested-rule');
  row.insertAdjacentHTML('afterbegin','<p class="wide hint">尚未保存。请核对群名并指定发言人，留空即面向全群。</p>');
  row.scrollIntoView({block:'center'});
  row.querySelector(r.group?'[name=senders]':'[name=group]').focus({preventScroll:true});
}
function collect(kind){
  return [...document.querySelectorAll(`.rule[data-kind="${kind}"]`)].map(row=>Object.fromEntries([...row.querySelectorAll('[name]')].map(n=>[n.name,n.value.trim()])));
}
function validDate(value) {
  if(!value) return true;
  if(!/^\d{4}-\d{2}-\d{2}(?: (?:[01]\d|2[0-3]):[0-5]\d)?$/.test(value)) return false;
  const d=new Date(value.slice(0,10)+'T00:00:00Z');
  return !isNaN(+d)&&d.toISOString().slice(0,10)===value.slice(0,10);
}
body.addEventListener('submit',async ev=>{
  ev.preventDefault();
  const form=ev.target, btn=form.querySelector('button:not([type=button])');
  if(btn.disabled) return;
  btn.disabled=true;
  const entry=modal;
  try {
    const fields=Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,v.trim()]));
    let message;
    if(form.id==='exam-form'){
      const payload=examPayload(fields,entry);
      message=await post('exam',payload);
      if(modal===entry){
        ui.course=ui.query='';
        ui.tab=payload.cancelled?'all':examPhase(payload,new Date()).key==='past'?'past':'next';
      }
    }else if(form.id==='settings-form'){
      const rules=collect('rules'), folders=collect('folders');
      if(rules.some(r=>!r.group||!r.course)||folders.some(f=>!f.path||!f.course)) throw new Error('请填写群名、路径和对应课程。');
      message=await post('settings',{...store.settings,rules,folders,enabled:form.elements.enabled.checked,
        qqCatchup:form.elements.qqCatchup.checked,scutNotices:form.elements.scutNotices.checked,
        downloadWatch:form.elements.downloadWatch.checked,
        teamWatch:{enabled:form.elements.teamsEnabled.checked,group:fields.teamsGroup}});
    }else if(form.id==='edit'){
      if(!fields.title) throw new Error('任务名称不能为空。');
      if(!validDate(fields.deadline)) throw new Error('请填写有效日期，如 2026-12-30 或 2026-12-30 22:00。');
      message=await post('task',{...fields,id:entry.id});
      if(modal===entry) form.closest('details').open=false;
    }else{
      if(!fields.course||!fields.text)throw new Error('请填写课程和通知内容。');
      message=await post('message',fields);
      if(modal===entry) {ui.course='';changeView('tasks');}
    }
    if(modal===entry&&form.id!=='edit') closePanel();
    await refresh();flash(message);
  }catch(err){flash(err.message,true);}
  finally{btn.disabled=false;}
});

document.addEventListener('click',async ev=>{
  const source=ev.target.closest('[data-announcement] a');
  if(source)readOne('school',source.closest('[data-announcement]').dataset.announcement);
  const b=ev.target.closest('button[data-action]');
  if(!b||b.disabled) return;
  const a=b.dataset.action,v=b.dataset.value;
  if(!fetched&&!['reload','close','view'].includes(a)){flash('尚未读取本机数据，请先重新连接。',true);return;}
  try {
    switch(a){
      case 'view': changeView(v);break;
      case 'course': ui.course=v;ui.page=1;render();break;
      case 'teams':showTeams();break;
      case 'tab': {
        if(ui.view==='tasks'&&v==='teams'){showTeams();break;}
        if(ui.view==='tasks'&&['teams','enrollment','official'].includes(ui.tab))changeView('tasks');
        if(ui.view==='tasks'&&['enrollment','official'].includes(v)){
          if(ui.course||ui.query)changeView('tasks');
          const route=new URL(window.location.href);
          route.searchParams.set('view',v);window.history.replaceState(null,'',route);
        }
        ui.tab=v;ui.page=1;results();break;
      }
      case 'reset': ui.tab='all';ui.page=1;ui.course=ui.query=ui.category='';render();break;
      case 'next':case 'prev': ui.page+=a==='next'?1:-1;results();$('#tabs').scrollIntoView({block:'start'});break;
      case 'updates':show('updates');break;
      case 'read-item':await openUpdate(v);break;
      case 'read-all':if(modal?.kind==='updates'){b.disabled=true;await markRead(modal.tokens);}break;
      case 'read-exam':await readOne('exams',v);break;
      case 'task':show('tasks',v);break;
      case 'exam':show('exam',v);break;
      case 'file':show('files',v);break;
      case 'close':closePanel();break;
      case 'settings':case 'paste':show(a);break;
      case 'new-rule':prefillRule({source:v,course:ui.course});break;
      case 'candidate':{
        const c=arr(store.monitor?.candidates)[Number(v)];
        if(c)prefillRule(c);
        break;
      }
      case 'reload-page':requestReload(true);break;
      case 'finish':{
        const t=item('tasks',v);if(t)updateTask({id:t.id,done:!t.done});break;
      }
      case 'confirm':updateTask({id:item('tasks',v).id,status:'open'});break;
      case 'remove':b.closest('.rule').remove();break;
      case 'add':{
        const area=$('#'+v);area.insertAdjacentHTML('beforeend',ruleRow(v,{course:ui.course}));
        area.lastElementChild.querySelector('input').focus();break;
      }
      case 'open':{
        b.disabled=true;await post('open',{id:item('files',v).id});await readOne('files',v);break;
      }
      case 'import':{
        if(b.closest('.rule').querySelector('[name=path]').value.trim()!==v) throw new Error('请先保存更新后的路径，再索引文件。');
        b.disabled=true;b.textContent='正在索引…';
        const msg=await post('import',{path:v});await refresh();flash(msg||'索引已更新');break;
      }
      case 'authorize':{
        b.disabled=true;const msg=await post('authorize',{});await refresh();flash(msg||'请在 Windows 中确认授权。');break;
      }
      case 'recheck':b.disabled=true;flash(await post('recheck',{}));break;
      case 'school':{
        const msg=await post('school',{id:v});
        if(modal?.kind==='announcement')closePanel();
        await readOne('school',v);
        await refresh();flash(msg);break;
      }
      case 'reload':await refresh();break;
    }
  }catch(err){flash(err.message,true);}
  finally{b.disabled=false;if(a==='import')b.textContent='索引已有文件';}
});
document.addEventListener('change',async ev=>{
  const el=ev.target;
  if(el.id==='exam-mode'){
    $('#exam-end-date').hidden=el.value!=='window';
    $('#exam-split').hidden=el.value==='window';
    return;
  }
  const key={'order':'sort','category':'category','mobile-course':'course'}[el.id];
  if(key){ui[key]=el.value;ui.page=1;render();return;}
  if(el.id==='startup'){
    el.disabled=true;
    try{const m=await post('startup',{enabled:el.checked});await refresh();flash(m||'自启设置已更新');}
    catch(error){el.checked=!el.checked;flash(error.message,true);}
    finally{el.disabled=false;}
  }
  if(el.hasAttribute('data-done')){
    const t=item('tasks',el.dataset.done);
    if(t)updateTask({id:t.id,done:el.checked});
  }
  if(el.hasAttribute('data-step')&&modal?.kind==='tasks'){
    const t=item('tasks',modal.id);
    const checked=[...body.querySelectorAll('[data-step]:checked')].map(n=>t.steps[Number(n.dataset.step)]);
    updateTask({id:t.id,checked});
  }
});
$('#query').addEventListener('input',ev=>{ui.query=ev.target.value;ui.page=1;results();});
let reloadDeferred=false;
function requestReload(explicit=false) {
  if(panel.open||(!explicit&&(document.activeElement===$('#query')||ui.query))){
    reloadDeferred=true;
    $('#reload-hint').hidden=false;
    if(panel.open) flash('有新版本，等你保存或关闭面板后再刷新。');
    return;
  }
  reloadDeferred=false;
  writeChain.finally(()=>window.location.reload());
}
const events=new EventSource('/api/events');
events.onopen=()=>{
  $('#lamp').classList.add('live');$('#connection').textContent='已连接本机';
  refresh();
};
events.onerror=()=>{
  $('#lamp').classList.remove('live');$('#connection').textContent='正在重新连接';
};
events.onmessage=ev=>{
  if(ev.data==='reload')requestReload();
  if(ev.data==='refresh')refresh();
};
const initialView=new URLSearchParams(window.location.search).get('view');
let openUpdatesOnLoad=initialView==='updates';
if(initialView==='teams'){ui.tab='teams';ui.sort='new';}
if(['enrollment','official'].includes(initialView)){ui.tab=initialView;ui.sort='deadline';}
if(['files','monitor','exams'].includes(initialView)){
  ui.view=initialView;ui.tab=initialView==='exams'?'next':'all';ui.sort='new';
  if(initialView==='files')ui.course=new URLSearchParams(window.location.search).get('course')||'';
}
tickClock();
// Only update the clock and the currently displayed deadline text. No network activity.
setInterval(tickClock,1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)tickClock();});
refresh();
