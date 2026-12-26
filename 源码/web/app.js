"use strict";
const $ = id => document.getElementById(id);
const views = [
  ["overview","用量总览",0xE80F],["models","模型明细",0xF158],["projects","项目账本",0xE8B7],
  ["activity","使用足迹",0xE823],["flow","用量流向",0xE9D9],["sources","数据来源",0xEDA2],["prices","价格表",0xE8EC],
  ["quotas","订阅额度",0xE8C7],["habits","使用习惯",0xE9F9],["settings","设置",0xE713],
  ["feedback","反馈与联系",0xE939]
];
const titles = Object.fromEntries(views.map(([key,label]) => [key,label]));
const state = {view:"overview",followToday:true,date:"",windowEnd:"",days:7,metric:"cost",period:"day",company:"",source:"",model:"",data:null,trend:[],version:0,receiptVersion:0};
const number = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:0});
const money = new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",minimumFractionDigits:2,maximumFractionDigits:2});
const esc = value => String(value ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const list = value => Array.isArray(value) ? value : [];
const fmt = value => number.format(Number(value)||0);
const usd = value => (value>0 && value<.01) ? "<$0.01" : money.format(Number(value)||0);
const covered = r => Number(r?.pricedTokens)>0;
const amount = r => covered(r) ? (r.inferredTokens>0?"≈":"")+usd(r.cost) : "待计价";
function coverageRate(r){
  if(!(r.tokens>0))return "";
  if(r.pricedTokens===r.tokens)return "100%";
  const pct=r.pricedTokens/r.tokens*100;
  const display=pct>0&&pct<.1?"<0.1":pct>99.9?">99.9":String(+pct.toFixed(1));
  return display+"%";
}
function coverage(r){
  if(!(r.tokens>0&&r.pricedTokens<r.tokens))return "";
  return `计价覆盖${coverageRate(r)}（${fmt(r.pricedTokens)}/${fmt(r.tokens)}Token）`;
}
const partial = r => covered(r)&&r.pricedTokens<r.tokens;
const btn = (label,attrs,cls="link-btn") => `<button class="${cls}" ${attrs}>${esc(label)}</button>`;
const dateInBeijing = new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"});
function localDate() {
  const parts = dateInBeijing.formatToParts(new Date());
  const p=Object.fromEntries(parts.map(x=>[x.type,x.value]));
  return `${p.year}-${p.month}-${p.day}`;
}
function shortValue(value){
  if(value>=1e8) return `${+(value/1e8).toFixed(1)}亿`;
  if(value>=1e4) return `${+(value/1e4).toFixed(1)}万`;
  return fmt(value);
}
function link(url,label){
  try{const u=new URL(url);if(u.protocol==="https:") return `<a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`;}catch{}
  return "";
}
function table(headers,rows,empty="该日期暂无记录。"){
  if(!rows.length) return `<div class="empty">${esc(empty)}</div>`;
  return `<div class="table-wrap"><table><thead><tr>${headers.map(([name,num])=>`<th scope="col" class="${num?"num":""}">${esc(name)}</th>`).join("")}</tr></thead><tbody>${rows.map(cells=>`<tr>${cells.map((cell,i)=>`<td class="${headers[i]?.[1]?"num":""}">${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
// Each list keeps its own cursor. A new date or filter starts a new result set.
const listCursors = new Map();
function pageArrow(step, attrs) {
  const path = step < 0 ? "m10.5 3-5 5 5 5" : "m5.5 3 5 5-5 5";
  return `<button type="button" class="tiny page-arrow" ${attrs}><svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg></button>`;
}
function listPage(id, scope, items, label, selectedIndex = -1) {
  const size = 10, pages = Math.max(1, Math.ceil(items.length / size));
  const previous = listCursors.get(id);
  const page = previous?.scope !== scope ? 0 : selectedIndex >= 0
    ? Math.floor(selectedIndex / size) : Math.min(previous.page, pages - 1);
  listCursors.set(id, {scope, page, pages});
  const start = page * size, end = Math.min(start + size, items.length);
  const arrow = (step, text, disabled) => pageArrow(step,
    `data-page-list="${id}" data-page-step="${step}" aria-label="${label}${text}" ${disabled ? "disabled" : ""}`);
  const footer = pages === 1 ? "" : `<div class="list-pager" role="group" aria-label="${label}分页">
    <small>${fmt(start + 1)}–${fmt(end)} / 共${fmt(items.length)}条</small>
    <div>${arrow(-1, "上一页", page === 0)}<span tabindex="-1" data-page-position="${id}" aria-live="polite">第${page + 1} / ${pages}页</span>${arrow(1, "下一页", page === pages - 1)}</div></div>`;
  return {rows:items.slice(start, end), start, footer};
}
function expense(r){return `${partial(r)?"小计 ":""}${esc(amount(r))}${coverage(r)?`<small class="cell-note">${esc(coverage(r))}</small>`:""}`;}
function toast(message){$("toast").textContent=message;$("toast").classList.add("show");clearTimeout(toast.timer);toast.timer=setTimeout(()=>$("toast").classList.remove("show"),4000);}
async function get(url,options){
  const res=await fetch(url,{cache:"no-store",...options});
  if(!res.ok) throw Error(`服务返回${res.status}`);
  return res.json();
}
function nav(){
  if(!$("navigation").childElementCount){
    $("navigation").innerHTML=views.map(([key,label,icon],i)=>(i===5?'<hr class="nav-rule">':"")+`<button class="nav-item" data-view="${key}" title="${label}" aria-label="${label}"><span class="icon" aria-hidden="true">${String.fromCodePoint(icon)}</span><span class="nav-label">${label}</span></button>`).join("");
  }
  for(const button of $("navigation").querySelectorAll("button")){
    if(button.dataset.view===state.view)button.setAttribute("aria-current","page");
    else button.removeAttribute("aria-current");
  }
  $("title").textContent=titles[state.view];$("subtitle").textContent=presentation[state.view];
  document.querySelector(".top-actions").hidden=state.view==="feedback";
  document.querySelector(".date-control").hidden=["quotas","settings"].includes(state.view);
}
function selectView(view){
  if(!Object.hasOwn(titles,view))return;
  if(view==="models"&&state.view!==view&&!state.data?.status?.scanning&&
      Date.now()-Date.parse(state.data?.status?.updated||"1970-01-01")>15000){
    // Catch records written before opening the live subscription.
    get("/api/scan",{method:"POST",headers:{"X-Infinite-Token":"1","X-Infinite-Incremental":"1"}}).then(()=>load()).catch(()=>toast("暂时无法读取新用量，可点刷新重试"));
  }
  state.view=view;
  if(location.hash.slice(1)!==view) location.hash=view;
  render();
}
let timer;
let loading=false;
let lastMarkup="";
let opener="";
async function load(){
  clearTimeout(timer);
  loading=true;
  const version=++state.version;
  const args=new URLSearchParams({days:String(state.days)});
  if(!state.followToday){
    args.set("date",state.date);
    if(state.windowEnd && state.windowEnd!==state.date)args.set("trendEnd",state.windowEnd);
  }
  if(state.data&&state.data.date!==state.date){
    $("content").inert=true;
    $("content").setAttribute("aria-busy","true");
    $("connection").textContent="正在切换日期";
  }
  try{
    const d=await get(`/api/data?${args}`);
    if(version!==state.version)return;
    state.data=d;
    window.InfiniteDesktop?.update();
    if(state.followToday)state.windowEnd=d.date;
    state.trend=list(d.trend);
    state.date=d.date;
    $("date").value=d.date;
    $("date").max=d.today||localDate();
    render();
    timer=setTimeout(load,ledgerPollDelay(d));
  }catch(error){
    if(version!==state.version)return;
    $("connection").textContent="连接中断";
    $("content").inert=false;
    $("content").setAttribute("aria-busy","false");
    if(state.view!=="feedback"&&(!state.data || state.date!==state.data.date)){lastMarkup="";$("content").innerHTML=`<div class="panel empty">本地账本读取失败。${esc(error.message)} ${btn("重试",'data-action="retry"',"tiny")}</div>`;}
    timer=setTimeout(load,8000);
  }finally{if(version===state.version)loading=false;}
}
function ledgerPollDelay(d){
  if(d.status?.scanning||d.priceStatus?.refreshing)return 1800;
  // Reuse the normal poll, timed just after the Beijing midnight / retry tick.
  const due=Date.parse(d.priceStatus?.nextCheck);
  return Number.isFinite(due)?Math.min(30000,Math.max(1800,due-Date.now()+1200)):30000;
}
function refreshAfterRestore(){
  const d=state.data;
  if(!document.hidden&&!loading&&d&&(d.today!==localDate()||d.priceStatus?.refreshing||
      Date.parse(d.priceStatus?.nextCheck)<=Date.now()))load();
}
document.addEventListener("visibilitychange",refreshAfterRestore);
window.addEventListener("focus",refreshAfterRestore);
window.addEventListener("usage-change",event=>{
  // The live stream only sends a revision; all costs still come from a committed ledger.
  if(window.InfiniteDesktop?.deferUsage(event.detail))return;
  if(!loading&&state.data&&event.detail!==state.data.status?.changeId)load();
});
function pickDate(value,reset){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(value))return;
  if(value>($("date").max||localDate())){toast("请选择今天或更早的日期");$("date").value=state.date;return;}
  state.followToday=value===(state.data?.today||localDate());
  state.date=value;$("date").value=value;
  if(reset&&state.view==="activity"&&state.data){const days=list(state.data.history).slice().sort((a,b)=>b.date.localeCompare(a.date));const index=days.findIndex(row=>row.date===value);if(index>=0)panels.page=Math.floor(index/panels.pageSize);}
  if(reset){state.windowEnd=value;state.trend=[];if(state.view==="models")state.period="day";}
  if($("drawer").open)closeDrawer();
  load();
}
function header(title,actions=""){return `<div class="panel-header"><h2>${esc(title)}</h2>${actions}</div>`;}
function chartAxis(peak,isCost){
  const scale=10**Math.floor(Math.log10(peak||1));
  const factor=[1,1.5,2,2.5,3,4,5,6,8,10].find(v=>v*scale>=peak)||10;
  const ceiling=scale*factor;
  let divisions=({1:4,1.5:3,2:4,2.5:5,3:3,4:4,5:5,6:3,8:4,10:5})[factor];
  if(!isCost&&ceiling<divisions)divisions=ceiling;
  if(!isCost&&ceiling%divisions!==0)divisions=1;
  return {ceiling,divisions};
}
function modelTable(rows,empty){
  return table([["具体模型"],["公司"],["使用工具"],["Token",1],["API折算费用",1]],rows.map(r=>[
    btn(r.model,`data-receipt-model="${esc(r.model)}" data-source="${esc(r.source)}" data-company="${esc(r.company)}"`),esc(r.company||"未知"),esc(r.source),fmt(r.tokens),expense(r)
  ]),empty);
}
function options(values,current,allLabel){
  return `<option value="">${allLabel}</option>`+[...new Set(values)].sort().map(v=>`<option value="${esc(v)}" ${current===v?"selected":""}>${esc(v)}</option>`).join("");
}
function modelRefresh(d,rows){
  const manual=manualPriceRefresh;
  const status=manual.pending?manual.status:d.priceStatus||{};
  const busy=manual.pending||status.refreshing;
  const waiting=rows.filter(r=>r.tokens>r.pricedTokens);
  const hints=(!state.source||state.source==="Antigravity")?list(d.unmeteredAntigravity)
    .filter(name=>!state.model||state.model===name):[];
  const messages=[];
  if(manual.pending&&status.scanning)messages.push("正在同步本机模型和用量…");
  else if(busy)messages.push(status.totalSources?`正在核对费率 · ${status.completedSources||0}/${status.totalSources}个来源`:"正在读取本机记录并核对官方费率…");
  else if(d.status?.scanning)messages.push(d.status.message);
  else if(manual.models){
    if(status.state==="failed")messages.push("联网核价失败，已保留本机价格");
    else if(status.attempted){
      const added=list(status.addedModels);
      messages.push(`已核实${status.verifiedCount||0}个模型费率`+(added.length?`，新增${added.length}个`:""));
    }
  }
  if(!busy&&(waiting.length||manual.models)&&["partial","failed"].includes(status.state)){
    if(list(status.failedSources).length)messages.push("待重试 "+status.failedSources.join("、"));
    if(status.autoRefresh)messages.push(priceScheduleNote(status));
  }
  if(!busy&&waiting.length){
    const pending=new Set(list(d.prices).filter(p=>!p.applicable).map(p=>p.model));
    const missing=state.period==="day"&&waiting.some(r=>pending.has(r.model));
    messages.push(missing?"部分模型缺少当天费率，点击模型名查看依据":"部分用量暂未计价，点击模型名查看原因");
  }
  if(hints.length)messages.push("本机另有Antigravity记录缺少可核实的用量或时间，未计入合计（"+hints.slice(0,3).join("、")+"）");
  return `<div class="model-sync" role="status"><span>${esc(messages.join(" · "))}</span>
    ${btn(busy?"正在刷新…":"刷新模型与价格",`data-action="refresh-models" ${busy?"disabled":""}`,"tiny")}</div>`;
}

function models(d){
  const all=list(state.period==="all"?d.allModels:d.models);
  if(state.company&&!all.some(r=>r.company===state.company))state.company="";
  const byCompany=all.filter(r=>!state.company||r.company===state.company);
  if(state.source&&!byCompany.some(r=>r.source===state.source))state.source="";
  const matching=byCompany.filter(r=>!state.source||r.source===state.source);
  if(state.model&&!matching.some(r=>r.model===state.model))state.model="";
  const rows=matching.filter(r=>!state.model||r.model===state.model);
  const total={tokens:0,pricedTokens:0,inferredTokens:0,cost:0};
  for(const row of rows){for(const key of Object.keys(total))total[key]+=Number(row[key])||0;}
  const range=`<div class="period-group" role="group" aria-label="模型统计范围">${[["day","所选日期"],["all","全部历史"]].map(([v,l])=>`<button data-period="${v}" aria-pressed="${state.period===v}">${l}</button>`).join("")}</div>`;
  const when=state.period==="all"?"全部已记录历史":esc(d.date);
  const page=listPage("models",JSON.stringify([state.period,d.date,state.company,state.source,state.model]),rows,"模型明细");
  return `<section class="panel panel-inner models-panel">${header("模型与工具",range)}${modelRefresh(d,rows)}<div class="view-actions"><select id="company-filter" aria-label="筛选公司">${options(all.map(r=>r.company),state.company,"全部公司")}</select><select id="source-filter" aria-label="筛选使用工具">${options(byCompany.map(r=>r.source),state.source,"全部工具")}</select><select id="model-filter" aria-label="筛选模型">${options(matching.map(r=>r.model),state.model,"全部模型")}</select>${btn("查看费用收据 ↗",'data-action="filtered-receipt"')}</div><div class="filter-total"><span>统计范围<strong>${when}</strong></span><span>合计Token<strong>${fmt(total.tokens)}</strong></span><span>${partial(total)?"已计价小计":"API折算"}<strong>${esc(amount(total))}</strong></span>${coverage(total)?`<small>${esc(coverage(total))}</small>`:""}</div>${modelTable(page.rows,state.period==="all"?"该范围暂无已记录用量。":"该日期暂无记录。")}${page.footer}</section>`;
}
function projects(d){
  const page=listPage("projects",d.date,list(d.projects),"项目");
  return `<section class="panel panel-inner project-table">${header("当日项目用量")}${table([["项目"],["用量记录",1],["Token",1],["API折算费用",1]],page.rows.map(r=>[btn(r.project||"未归属项目",`data-project="${esc(r.project||"")}"`),fmt(r.events),fmt(r.tokens),expense(r)]))}${page.footer}</section>`;
}
// A session can switch models. Keep its lines for the disclosure, not pagination.
function sessionGroups(sessions){
  const groups=new Map();
  for(const r of sessions){
    const key=r.session && r.session!=="未知会话" ? JSON.stringify([r.source,r.session]) : Symbol();
    let group=groups.get(key);
    if(!group){
      group={...r,tokens:0,pricedTokens:0,inferredTokens:0,cost:0,events:0,lines:[]};
      groups.set(key,group);
    }
    group.lines.push(r);
    for(const field of ["tokens","pricedTokens","inferredTokens","cost","events"])group[field]+=r[field]||0;
  }
  return [...groups.values()].sort((a,b)=>b.tokens-a.tokens||b.events-a.events);
}
function sessionTable(sessions, project){
  const inProject = project !== undefined;
  const page = listPage(inProject ? "project-sessions" : "daily-sessions",
    JSON.stringify([state.date, project]),sessionGroups(sessions),inProject ? "项目会话" : "当日会话");
  const headers=[["会话摘要"],["模型"],["工具"],["Token",1],["API折算费用",1]];
  const rows=page.rows.map(r=>{
    const text=r.summary?.trim() || "暂无摘要";
    const parentTopic=r.summaryKind==="parent" && Boolean(r.summary?.trim());
    const origin=parentTopic ? "子会话缺少独立摘要，显示关联主会话的主题。" :
      r.summaryKind==="fallback" ? "没有可读的摘要，按当天首次记录时间显示。" :
      r.source==="Antigravity" && r.summaryKind==="summary" ? "来自Antigravity会话摘要" :
      r.summaryKind==="title" && r.summary?.trim() ? "来自会话标题" : "";
    const key=esc(JSON.stringify([state.date,r.source,r.session,project,r.lines.length===1?r.model:null,r.project]));
    const models=new Set(r.lines.map(line=>line.model));
    const splitProject=new Set(r.lines.map(line=>line.project)).size>1;
    const breakdown=r.lines.length>1 ? `<ul class="session-split">${r.lines.map(line=>
      `<li><b>${esc(line.model)}</b>${splitProject?esc(line.project):""}<div>${fmt(line.tokens)}Token · ${expense(line)}</div></li>`
    ).join("")}</ul>` : "";
    const disclosure=`<details class="session-topic">
      <summary data-session-key="${key}"><span>${parentTopic ? '<small class="parent-topic-label">主会话主题</small>' : ""}${esc(text)}</span></summary>
      ${breakdown}${origin ? `<div class="session-origin">${origin}</div>` : ""}
      ${r.source!=="Antigravity" ? `<div class="session-id">会话编号 <code>${esc(r.session || "未记录")}</code></div>` : ""}
    </details>${typeof projectAssignment === "function" ? projectAssignment(r) : ""}`;
    const values=[models.size>1?`${models.size}个模型`:esc(r.model),esc(r.source),fmt(r.tokens),expense(r)];
    return [disclosure,...values.map((value,i)=>
      `<span class="session-label" aria-hidden="true">${headers[i+1][0]}</span>${value}`)];
  });
  return `<div class="session-table">${table(headers,rows)}${page.footer}</div>`;
}
function unitRate(value){
  return value==null?"—":`$${Number(value).toLocaleString("en-US",{maximumFractionDigits:8})}`;
}
function focusKey(node){
  if(!node||node===document.body)return "";
  if(node.id)return `#${CSS.escape(node.id)}`;
  const attributes=[...node.attributes].filter(a=>a.name.startsWith("data-"));
  return attributes.length?node.localName+attributes.map(a=>`[${a.name}="${CSS.escape(a.value)}"]`).join(""):"";
}
function render(){
  try{renderView();}
  finally{InfiniteBoost.sync();StudioInsights.mount();}
}

function animateHeroTotals(previous, current) {
  if (!previous || !current || previous.dataset.metricDate !== current.dataset.metricDate ||
      document.documentElement.dataset.motion === "off" || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const previousValues = previous.querySelectorAll(".metric-value");
  current.querySelectorAll(".metric-value").forEach((value, index) => {
    const before = previousValues[index]?.textContent;
    const after = value.textContent;
    if (before === after || !before || !/\d/.test(before) || !/\d/.test(after)) return;

    const glyphs = value.querySelectorAll("[data-glyph]");
    for (const [i, glyph] of glyphs.entries()) {
      if (glyph.classList.contains("metric-digit") && after[i] !== before[before.length - after.length + i]) {
        glyph.classList.add("metric-digit-change");
        const finish = () => glyph.classList.remove("metric-digit-change");
        glyph.addEventListener("animationend", finish, {once:true});
        glyph.addEventListener("animationcancel", finish, {once:true});
      }
    }
  });
}

function renderView(){
  nav();
  const d=state.data;
  if(state.view==="feedback"){
    const page=feedbackPage();
    const content=$("content");
    content.inert=false;
    content.setAttribute("aria-busy","false");
    if(lastMarkup!==page){lastMarkup=page;content.innerHTML=page;}
    if(d)updateDateMeta(d);
    return;
  }
  if(!d||d.date!==state.date){
    if($("content").querySelector(".feedback-layout")){
      lastMarkup="";
      $("content").innerHTML='<div class="panel empty">正在读取本地账本…</div>';
      load();
    }
    return;
  }
  const busy=d.status?.scanning;
  $("connection").textContent=busy?"正在扫描":d.priceStatus?.refreshing?"正在核价":"本地账本";
  $("connection").classList.toggle("busy",!!(busy||d.priceStatus?.refreshing));
  const content=$("content");
  updateDateMeta(d);
  const markup=["quotas","habits","settings"].includes(state.view) ? StudioInsights.page(state.view)
    : ({overview,models,projects,activity,flow,sources,prices}[state.view])(d);
  content.inert=false;
  content.setAttribute("aria-busy","false");
  if(markup===lastMarkup)return;
  const focus=content.contains(document.activeElement)?focusKey(document.activeElement):"";
  const expandedSessions=new Set(Array.from(content.querySelectorAll(".session-topic[open] > summary"),s=>s.dataset.sessionKey));
  const previousTotals = state.view === "overview" && content.querySelector(".hero-metrics");
  lastMarkup=markup;
  content.innerHTML=markup;
  if (previousTotals) animateHeroTotals(previousTotals, content.querySelector(".hero-metrics"));
  if(expandedSessions.size){
    for(const summary of content.querySelectorAll(".session-topic > summary")){
      if(expandedSessions.has(summary.dataset.sessionKey))summary.parentElement.open=true;
    }
  }
  if(focus)content.querySelector(focus)?.focus({preventScroll:true});
  if(state.view==="prices")updateEstimate();
}
let drawPagedBody=null;
function drawer(title,body){
  drawPagedBody=typeof body==="function"?body:null;
  $("drawer-title").textContent=title;$("drawer-body").innerHTML=drawPagedBody?drawPagedBody():body;
  if(!$("drawer").open){opener=focusKey(document.activeElement);$("drawer").showModal();}
  $("drawer-body").scrollTop=0;
}
function receiptDetail(r,index,scope){
  const page=listPage("receipt-lines-"+index,scope,list(r.items),"计价分项");
  const heads=[["计价项"],["Token",1],["单价/百万Token",1],["金额",1]];
  return table(heads,page.rows.map(p=>[
    `${esc(p.label)}<small class="cell-note">${esc(p.band||p.tier||"档位未记录")}</small>`,
    fmt(p.tokens),unitRate(p.rate),esc(p.cost==null||p.rate==null&&p.cost===0?"待计价":usd(p.cost))
  ]),"暂无可分项的计价记录。")+page.footer;
}
function receiptEvidence(row,index,scope){
 const proofs=list(row.evidence).filter(p=>p.checked||p.effectiveFrom||p.url||p.termsUrl);
 if(!proofs.length)return row.url?link(row.url,"官方价格"):"";
 const page=listPage("receipt-evidence-"+index,scope,proofs,"计价依据");
 const html=page.rows.map(p=>{
  const range=p.effectiveFrom?(p.effectiveTo&&p.effectiveTo!==p.effectiveFrom?`${p.effectiveFrom} 至 ${p.effectiveTo}`:p.effectiveFrom):"未指定";
  const basis=p.evidenceState==="inferred"
    ? `补算日期 ${range} · ${p.observedBefore}与${p.observedAfter}核价一致`
    : `适用日期 ${range} · 核价 ${p.checked||"未知"}`;
  return `<p class="source-note">${esc(basis)} ${link(p.url,"价格依据")} ${p.termsUrl!==p.url?link(p.termsUrl,"计价条款"):""}</p>`;
 }).join("");
 return `<details class="receipt-evidence" data-evidence-key="${esc(scope)}" ${proofs.length===1?"open":""}><summary>计价依据（${proofs.length}条）</summary>${html}${page.footer}</details>`;
}
async function receipt(model="",source="",company="",date=state.date){
  const period=state.view==="models"?state.period:"day";
  const id=++state.receiptVersion;
  drawer("费用收据",'<div class="empty">正在读取用量和价格…</div>');
  const q=new URLSearchParams({date});if(model)q.set("model",model);if(source)q.set("source",source);if(company)q.set("company",company);if(period==="all")q.set("period","all");
  try{
    const data=await get(`/api/receipt?${q}`);if(id!==state.receiptVersion||!$("drawer").open)return;
    const records=list(data.rows).filter(r=>!company||r.company===company);
    drawer("费用收据",()=>{
      const page=listPage("receipts",id,records,"费用收据");
      const rows=page.rows.map((r,index)=>{
      const scope=JSON.stringify([id,r.model,r.source]);
      const detail=receiptDetail(r,index,scope);
      return `<article class="detail-card"><h3>${esc(r.model)}</h3><div class="source-note">${esc(r.company||"未知公司")} · ${esc(r.source)} · ${fmt(r.tokens)}Token</div><div class="receipt-value">${partial(r)?"已计价小计 ":""}${esc(amount(r))}</div>${r.tokens>r.pricedTokens?`<p class="source-note">待计价用量 ${fmt(r.tokens-r.pricedTokens)}Token</p>`:""}${coverage(r)?`<p class="source-note">${esc(coverage(r))}</p>`:""}${detail}<p class="footnote">${esc(r.note||"")}</p>${receiptEvidence(r,index,scope)}</article>`;
    }).join("");
      return `<p class="subtext">${esc(data.date)} · API等值费用（USD）</p><div class="receipt-list">${rows||'<div class="empty">该范围暂无用量记录。</div>'}</div>${page.footer}`;
    });
  }catch(error){if(id===state.receiptVersion&&$("drawer").open)drawer("费用收据",`<div class="empty">读取失败。${esc(error.message)} ${btn("重试",`data-receipt-model="${esc(model)}" data-receipt-date="${esc(date)}" data-source="${esc(source)}" data-company="${esc(company)}"`,"tiny")}</div>`);}
}
async function task(path,button){
  button.disabled=true;
  try{
    await get(path,{method:"POST",headers:{"X-Infinite-Token":"1","Content-Type":"application/json"},body:"{}"});
    toast("已启动本机扫描");await load();
    clearTimeout(timer);timer=setTimeout(load,1400);
  }catch(error){toast(`操作失败。${error.message}`);button.disabled=false;}
}
document.addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  const k=b.dataset;
  if(k.pageList){
    const cursor=listCursors.get(k.pageList);
    if(!cursor)return;
    if(k.pageList==="price-catalog")panels.priceModel="";
    cursor.page=Math.max(0,Math.min(cursor.pages-1,cursor.page+Number(k.pageStep)));
    const inDrawer=$("drawer-body").contains(b);
    const container=inDrawer?$("drawer-body"):$("content");
    if(inDrawer&&drawPagedBody){
      const openProofs=new Set(Array.from(container.querySelectorAll("details[open][data-evidence-key]"),el=>el.dataset.evidenceKey));
      container.innerHTML=drawPagedBody();
      for(const el of container.querySelectorAll("details[data-evidence-key]")){
        if(openProofs.has(el.dataset.evidenceKey))el.open=true;
      }
    }else if(b.closest("[data-si-grid]"))StudioInsights.paintQuota(true);
    else render();
    const next=container.querySelector(`button[data-page-list="${k.pageList}"][data-page-step="${k.pageStep}"]:not(:disabled)`)
      ||container.querySelector(`[data-page-position="${k.pageList}"]`);
    next?.focus({preventScroll:true});
    return;
  }
  if(k.view){selectView(k.view);return;}
  if(k.day){pickDate(k.day,false);return;}
  if(k.historyDay){pickDate(k.historyDay,true);return;}
  if("filterSource" in k||k.action==="day-models"){state.source=k.filterSource||"";state.company="";state.model="";state.period="day";selectView("models");return;}
  if(k.period){state.period=k.period;render();return;}
  if("receiptModel" in k){receipt(k.receiptModel,k.source,k.company||"",k.receiptDate);return;}
  if("project" in k){
    const project=k.project;
    listCursors.delete("project-sessions");
    drawer("项目会话",()=>{
      const sessions=list(state.data.sessions).filter(r=>(r.project||"")===project);
      return `<p class="subtext">${esc(state.date)} · ${esc(project||"未归属项目")}</p>${sessionTable(sessions,project)}`;
    });return;
  }
  if(k.action==="retry")load();
  if(k.action==="receipt")receipt();
  if(k.action==="unpriced")showUnpriced(state.data);
  if(k.action==="filtered-receipt")receipt(state.model,state.source,state.company);
  if(k.action==="scan")task("/api/scan",b);
  if(k.action==="refresh-prices")refreshPrices();
  if(k.action==="refresh-models")refreshPrices(true);
});
document.addEventListener("change",e=>{
  const value=e.target.value;
  switch(e.target.id){
    case "date":if(value)pickDate(value,true);else $("date").value=state.date;break;
    case "metric":state.metric=value;render();break;
    case "days":state.days=Number(value);state.windowEnd=state.date;state.trend=[];load();break;
    case "company-filter":state.company=value;state.source="";state.model="";render();break;
    case "source-filter":state.source=value;state.model="";render();break;
    case "model-filter":state.model=value;render();break;
  }
});

$("drawer").addEventListener("close",()=>{
  if($("drawer").open)return;
  drawPagedBody=null;
  state.receiptVersion++;
  if(document.activeElement===document.body&&opener)document.querySelector(opener)?.focus({preventScroll:true});
  opener="";
});

window.addEventListener("hashchange",()=>{const v=location.hash.slice(1);if(Object.hasOwn(titles,v)&&state.view!==v){state.view=v;render();}});

state.date=localDate();state.windowEnd=state.date;$("date").value=state.date;
const initial=location.hash.slice(1);
if(Object.hasOwn(titles,initial))state.view=initial;
initControls();render();load();initSupport();
