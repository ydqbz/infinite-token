"use strict";
const $ = id => document.getElementById(id);
const views = [
  ["overview","用量总览",0xE80F],["models","模型明细",0xF158],["projects","项目账本",0xE8B7],
  ["activity","使用足迹",0xE823],["sources","数据来源",0xEDA2],["prices","价格表",0xE8EC]
];
const titles = Object.fromEntries(views.map(([key,label]) => [key,label]));
const state = {view:"overview",followToday:true,date:"",windowEnd:"",days:7,metric:"tokens",period:"all",company:"",source:"",model:"",data:null,trend:[],version:0,receiptVersion:0};
const number = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:0});
const money = new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",minimumFractionDigits:2,maximumFractionDigits:2});
const esc = value => String(value ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const list = value => Array.isArray(value) ? value : [];
const fmt = value => number.format(Number(value)||0);
const usd = value => (value>0 && value<.01) ? "<$0.01" : money.format(Number(value)||0);
const covered = r => Number(r?.pricedTokens)>0;
const amount = r => covered(r) ? usd(r.cost) : "待计价";
function coverage(r){
  if(!(r.tokens>0&&r.pricedTokens<r.tokens))return "";
  const pct=r.pricedTokens/r.tokens*100;
  const display=pct>0&&pct<.1?"<0.1":pct>99.9?">99.9":String(+pct.toFixed(1));
  return `计价覆盖${display}%（${fmt(r.pricedTokens)}/${fmt(r.tokens)}Token）`;
}
const partial = r => covered(r)&&r.pricedTokens<r.tokens;
const btn = (label,attrs,cls="link-btn") => `<button class="${cls}" ${attrs}>${esc(label)}</button>`;
function localDate() {
  const parts = new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date());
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
function expense(r){return `${esc(amount(r))}${coverage(r)?`<small class="cell-note">${esc(coverage(r))}</small>`:""}`;}
function toast(message){$("toast").textContent=message;$("toast").classList.add("show");clearTimeout(toast.timer);toast.timer=setTimeout(()=>$("toast").classList.remove("show"),4000);}
async function get(url,options){
  const res=await fetch(url,{cache:"no-store",...options});
  if(!res.ok) throw Error(`服务返回${res.status}`);
  return res.json();
}
function nav(){
  if(!$("navigation").childElementCount){
    $("navigation").innerHTML=views.map(([key,label,icon],i)=>(i===4?'<hr class="nav-rule">':"")+`<button class="nav-item" data-view="${key}" title="${label}"><span class="icon" aria-hidden="true">${String.fromCodePoint(icon)}</span>${label}</button>`).join("");
  }
  for(const button of $("navigation").querySelectorAll("button")){
    if(button.dataset.view===state.view)button.setAttribute("aria-current","page");
    else button.removeAttribute("aria-current");
  }
  $("title").textContent=titles[state.view];
}
function selectView(view){
  if(!Object.hasOwn(titles,view))return;
  state.view=view;
  if(location.hash.slice(1)!==view) location.hash=view;
  render();
}
let timer;
let lastMarkup="";
let opener="";
async function load(){
  clearTimeout(timer);
  const version=++state.version;
  const args=new URLSearchParams({days:String(state.days)});
  if(!state.followToday)args.set("date",state.date);
  if(state.data&&state.data.date!==state.date){
    $("content").inert=true;
    $("content").setAttribute("aria-busy","true");
    $("connection").textContent="正在切换日期";
  }
  try{
    const d=await get(`/api/data?${args}`);
    if(version!==state.version)return;
    state.data=d;
    if(state.followToday)state.windowEnd=d.date;
    if(state.windowEnd===d.date||!state.trend.length)state.trend=list(d.trend);
    else {
      const updatedDays=new Map(list(d.trend).map(row=>[row.date,row]));
      state.trend=state.trend.map(row=>updatedDays.get(row.date)||row);
    }
    state.date=d.date;
    $("date").value=d.date;
    $("date").max=d.today||localDate();
    render();
    timer=setTimeout(load,(d.status?.scanning||d.priceStatus?.refreshing)?1800:30000);
  }catch(error){
    if(version!==state.version)return;
    $("connection").textContent="连接中断";
    $("content").inert=false;
    $("content").setAttribute("aria-busy","false");
    if(!state.data || state.date!==state.data.date){lastMarkup="";$("content").innerHTML=`<div class="panel empty">本地账本读取失败。${esc(error.message)} ${btn("重试",'data-action="retry"',"tiny")}</div>`;}
    timer=setTimeout(load,8000);
  }
}
function pickDate(value,reset){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(value))return;
  if(value>($("date").max||localDate())){toast("请选择今天或更早的日期");$("date").value=state.date;return;}
  state.followToday=value===(state.data?.today||localDate());
  state.date=value;$("date").value=value;
  if(reset){state.windowEnd=value;state.trend=[];if(state.view==="models")state.period="day";}
  if($("drawer").open)$("drawer").close();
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
function chart(){
  const rows=state.trend, isCost=state.metric==="cost";
  const peak=Math.max(0,...rows.map(r=>Number(r[state.metric])||0));
  const {ceiling,divisions}=chartAxis(peak,isCost);
  const step=ceiling/divisions;
  const valueLabel=v=>isCost?(v<1&&v>0?`$${Number(v.toPrecision(2))}`:`$${Number(v.toFixed(2))}`):shortValue(v);
  let y=Array.from({length:divisions+1},(_,i)=>`<span>${esc(valueLabel((divisions-i)*step))}</span>`).join("");
  let grid=Array.from({length:divisions+1},(_,i)=>`<span class="gridline ${i===0?"zero":""}" style="--fraction:${i/divisions}"></span>`).join("");
  const dense=rows.length>10;
  const selected=rows.findIndex(row=>row.date===state.date);
  const dateLabels=new Set();
  for(const i of [selected,0,rows.length-1,8,16,24]){
    if(i>=0&&i<rows.length&&[...dateLabels].every(j=>Math.abs(i-j)>=3))dateLabels.add(i);
  }
  const bars=rows.map((r,i)=>{
    const raw=Number(r[state.metric])||0, priced=!isCost||covered(r);
    const empty=!r.events;
    const label=empty?"—":priced?valueLabel(raw):"待计价";
    const active=r.date===state.date;
    const tip=`${r.date} · ${empty?"无记录":label+(!isCost?"Token":"")}${isCost&&partial(r)?` · 已计价小计 · ${coverage(r)}`:""}`;
    return `<button type="button" class="bar-day ${active?"active":""} ${!priced||empty?"no-value":""}" data-day="${esc(r.date)}" title="${esc(tip)}" aria-label="${esc(tip)}" aria-pressed="${active}"><span class="bar" style="--height:${Math.max(0,Math.min(1,raw/ceiling))}">${!dense||active?`<span class="bar-value">${esc(label)}</span>`:""}</span>${!dense||dateLabels.has(i)?`<span class="bar-date">${esc(r.date.slice(dense?8:5).replace("-","/"))}</span>`:""}</button>`;
  }).join("");
  return `<section class="panel panel-inner">${header("每日用量",`<div class="chart-tools"><select id="metric" aria-label="趋势指标"><option value="tokens" ${!isCost?"selected":""}>Token</option><option value="cost" ${isCost?"selected":""}>费用</option></select><select id="days" aria-label="趋势范围"><option value="7" ${state.days===7?"selected":""}>近7天</option><option value="30" ${state.days===30?"selected":""}>近30天</option></select></div>`)}<div class="chart"><div class="ticks">${y}</div><div class="plot ${dense?"bars-dense":""}">${grid}${bars}</div></div>${isCost&&rows.some(partial)?'<p class="footnote">部分日期仅显示已计价用量的小计。</p>':""}</section>`;
}
function toolShares(d){
  const entries=new Map();
  for(const m of list(d.models))entries.set(m.source,(entries.get(m.source)||0)+m.tokens);
  const shares=[...entries].sort((a,b)=>b[1]-a[1]).map(([k,v])=>{
    const share=d.totals.tokens?100*v/d.totals.tokens:0;
    return `<button class="share-button" data-filter-source="${esc(k)}" title="查看${esc(k)}的模型"><span class="share-label"><strong>${esc(k)}</strong>${+share.toFixed(1)}%</span><span class="share-track"><i style="width:${share}%"></i></span></button>`;
  }).join("");
  return `<section class="panel panel-inner">${header("工具占比")}<div class="shares">${shares||'<div class="empty">该日期暂无工具记录。</div>'}</div></section>`;
}
function modelTable(rows,empty){
  return table([["具体模型"],["公司"],["使用工具"],["Token",1],["API折算费用",1]],rows.map(r=>[
    btn(r.model,`data-receipt-model="${esc(r.model)}" data-source="${esc(r.source)}" data-company="${esc(r.company)}"`),esc(r.company||"未知"),esc(r.source),fmt(r.tokens),expense(r)
  ]),empty);
}
function overview(d){
  const t=d.totals;
  return `<div class="stack"><section class="panel hero"><canvas id="ribbon" aria-hidden="true"></canvas><div class="hero-metrics"><div class="metric"><div class="metric-label">当日Token</div><strong class="metric-value">${fmt(t.tokens)}</strong></div><div class="metric"><div class="metric-label">${partial(t)?"已计价小计":"API折算费用"}</div><strong class="metric-value ${covered(t)?"":"unknown"}">${esc(amount(t))}</strong>${btn("按官方价折算 · 查看收据 ↗",'data-action="receipt"',"receipt-link")}${coverage(t)?`<small class="cell-note">${esc(coverage(t))}</small>`:""}</div></div></section><div class="pair">${chart()}${toolShares(d)}</div><section class="panel panel-inner">${header("模型用量排行",btn("查看全部 ↗",'data-action="day-models"'))}${modelTable(list(d.models).slice(0,8))}</section></div>`;
}
function drawRibbon(){
  const c=$("ribbon");if(!c)return;
  const box=c.getBoundingClientRect(), ratio=Math.min(devicePixelRatio||1,2);
  if(!box.width||!box.height)return;
  c.width=Math.ceil(box.width*ratio);c.height=Math.ceil(box.height*ratio);
  const ctx=c.getContext("2d");if(!ctx)return;
  ctx.scale(ratio,ratio);const w=box.width,h=box.height;
  for(let k=0;k<38;k++){
    let f=k/37;
    ctx.beginPath();
    for(let i=0;i<=270;i++){
      const t=2*Math.PI*i/270;
      const x=Math.cos(t),s=Math.sin(t);
      const px=w*(.54+.47*x+.023*(f-.5)*s);
      const py=h*(.5+.27*Math.sin(2*t)-.23*x+(f-.5)*(.15+.085*s+.045*x));
      if(!i)ctx.moveTo(px,py);else ctx.lineTo(px,py);
    }
    ctx.strokeStyle=`rgba(202,201,200,${.12+.18*(.5+.5*Math.cos(f*Math.PI*1.6))})`;ctx.lineWidth=.67;ctx.stroke();
  }
}
function options(values,current,allLabel){
  return `<option value="">${allLabel}</option>`+[...new Set(values)].sort().map(v=>`<option value="${esc(v)}" ${current===v?"selected":""}>${esc(v)}</option>`).join("");
}
function models(d){
  const all=list(state.period==="all"?d.allModels:d.models);
  if(state.company&&!all.some(r=>r.company===state.company))state.company="";
  const byCompany=all.filter(r=>!state.company||r.company===state.company);
  if(state.source&&!byCompany.some(r=>r.source===state.source))state.source="";
  const matching=byCompany.filter(r=>!state.source||r.source===state.source);
  if(state.model&&!matching.some(r=>r.model===state.model))state.model="";
  const rows=matching.filter(r=>!state.model||r.model===state.model);
  const total={tokens:0,pricedTokens:0,cost:0};
  for(const row of rows){for(const key of Object.keys(total))total[key]+=Number(row[key])||0;}
  const range=`<div class="period-group" role="group" aria-label="模型统计范围">${[["day","所选日期"],["all","全部历史"]].map(([v,l])=>`<button data-period="${v}" aria-pressed="${state.period===v}">${l}</button>`).join("")}</div>`;
  const when=state.period==="all"?"全部已记录历史":esc(d.date);
  return `<section class="panel panel-inner">${header("按具体模型查看",range)}<div class="view-actions"><select id="company-filter" aria-label="筛选公司">${options(all.map(r=>r.company),state.company,"全部公司")}</select><select id="source-filter" aria-label="筛选使用工具">${options(byCompany.map(r=>r.source),state.source,"全部工具")}</select><select id="model-filter" aria-label="筛选模型">${options(matching.map(r=>r.model),state.model,"全部模型")}</select>${btn("查看费用收据 ↗",'data-action="filtered-receipt"')}</div><p class="filter-total">${when}<span>合计<strong>${fmt(total.tokens)}Token</strong></span><span>${partial(total)?"已计价小计":"API折算"}<strong>${esc(amount(total))}</strong></span>${coverage(total)?`<small>${esc(coverage(total))}</small>`:""}</p>${modelTable(rows,state.period==="all"?"该范围暂无已记录用量。":"该日期暂无记录。")}</section>`;
}
function projects(d){
  return `<section class="panel panel-inner">${header("当日项目用量")}${table([["项目"],["用量记录",1],["Token",1],["API折算费用",1]],list(d.projects).map(r=>[btn(r.project||"未归属项目",`data-project="${esc(r.project)}"`),fmt(r.events),fmt(r.tokens),expense(r)]))}</section>`;
}
function activity(d){
  const history=list(d.history),peak=Math.max(1,...history.map(r=>r.tokens));
  const cells=history.slice().reverse().map(r=>`<button class="day-cell ${r.date===d.date?"active":""}" data-history-day="${esc(r.date)}" style="--tint:${Math.round(6+42*Math.sqrt(r.tokens/peak))}%" title="${esc(r.date)} · ${fmt(r.tokens)}Token"><strong>${esc(r.date)}</strong><span>${esc(shortValue(r.tokens))}Token</span></button>`).join("");
  const sessions=list(d.sessions);
  return `<div class="stack"><section class="panel panel-inner">${header("有记录的日期",`<span class="muted">${history.length}天</span>`)}${cells?`<div class="activity">${cells}</div>`:'<div class="empty">暂无使用足迹。</div>'}</section><section class="panel panel-inner">${header("当日会话")}${sessionTable(sessions)}</section></div>`;
}
function sessionTable(sessions){
  return table([["会话"],["模型"],["工具"],["Token",1],["API折算费用",1]],sessions.map(r=>[ `<span title="${esc(r.session)}">${esc(r.session&&r.session.length>22?r.session.slice(0,19)+"…":r.session||"未知会话")}</span>`,esc(r.model),esc(r.source),fmt(r.tokens),expense(r)]));
}
function sourceCard(s,scanning){
  const note=String(s.note||"");
  const gaps=/\d+个文件缺少可读用量或格式未支持/.test(note);
  const failures=/\d+个文件上次读取失败/.test(note);
  let status="未发现文件";
  if(s.events>0)status=gaps||failures?"部分可计量":"已记录用量";
  else if(scanning)status="正在核对";
  else if(s.files>0&&note.includes("尚未接入逐次用量"))status="已发现 · 暂未支持计量";
  else if(failures)status="读取失败";
  else if(gaps)status="未取得可读用量";
  else if(s.files>0)status="已发现文件 · 暂无计量";
  else if(note==="等待读取")status="等待读取";
  const total=s.events>0?`${fmt(s.tokens)}Token`:"未取得Token数";
  return `<article class="source-card"><div class="source-heading"><h3>${esc(s.source)}</h3><span class="source-state">${esc(status)}</span></div><div class="source-facts"><span>${fmt(s.files)}个文件</span><span>${fmt(s.events)}条用量记录</span><span>${total}</span></div><p class="source-note">${esc(s.first?`${s.first} 至 ${s.last||s.first}`:"尚无可统计日期")}</p>${note?`<p class="source-note">${esc(note)}</p>`:""}</article>`;
}
function sources(d){
  const scan=d.status||{};
  const cards=list(d.sources).map(s=>sourceCard(s,scan.scanning)).join("");
  return `<section class="panel panel-inner">${header("本机来源",btn(scan.scanning?"正在扫描…":"重新扫描",`data-action="scan" ${scan.scanning?"disabled":""}`,"tiny"))}<p class="subtext">${esc([scan.message,scan.updated&&`最近更新 ${scan.updated}`].filter(Boolean).join(" · "))}</p><div class="source-grid">${cards||'<div class="empty">尚未发现可用来源。</div>'}</div></section>`;
}
function unitRate(value){
  return value==null?"—":`$${Number(value).toLocaleString("en-US",{maximumFractionDigits:8})}`;
}
function prices(d){
  const p=d.priceStatus||{};
  const rows=[];
  for(const entry of list(d.prices)){
    const tiers=entry.long&&entry.threshold!=null?[
      [`输入≤${fmt(entry.threshold)}`,entry],[`输入>${fmt(entry.threshold)}`,entry.long]
    ]:[["标准档",entry]];
    for(const [tier,r] of tiers){
      const write=[["5分钟",r.write5],["30分钟",r.write30],["1小时",r.write1h],["12小时",r.write12h]]
        .filter(([,value])=>value!=null).map(([label,value])=>`<span class="write-rate">${label} ${unitRate(value)}</span>`).join("");
      rows.push([`${esc(entry.model)}<small class="cell-note">${esc(entry.company)}</small>`,esc(tier),unitRate(r.input),unitRate(r.cached),unitRate(r.output),write||"—",esc(entry.checked||"尚无记录"),link(entry.url,"官网")||"—"]);
    }
  }
  const heads=[["模型 / 公司"],["单次请求档位"],["输入",1],["缓存读取",1],["输出",1],["缓存写入",1],["核价日期"],["依据"]];
  return `<section class="panel panel-inner">${header("官方API价格",btn(p.refreshing?"正在更新…":"刷新官方价格",`data-action="refresh-prices" ${p.refreshing?"disabled":""}`,"tiny"))}<p class="subtext">单位为美元/百万Token。${esc(p.message||"")}</p>${table(heads,rows,"暂无已核实价格。")}</section>`;
}
function focusKey(node){
  if(!node||node===document.body)return "";
  if(node.id)return `#${CSS.escape(node.id)}`;
  const attributes=[...node.attributes].filter(a=>a.name.startsWith("data-"));
  return attributes.length?node.localName+attributes.map(a=>`[${a.name}="${CSS.escape(a.value)}"]`).join(""):"";
}
function render(){
  nav();
  const d=state.data;
  if(!d||d.date!==state.date)return;
  const busy=d.status?.scanning;
  $("connection").textContent=busy?"正在扫描":"本地账本";
  $("connection").classList.toggle("busy",!!busy);
  const content=$("content");
  const markup=({overview,models,projects,activity,sources,prices}[state.view])(d);
  content.inert=false;
  content.setAttribute("aria-busy","false");
  if(markup===lastMarkup)return;
  const focus=content.contains(document.activeElement)?focusKey(document.activeElement):"";
  lastMarkup=markup;
  content.innerHTML=markup;
  if(focus)content.querySelector(focus)?.focus({preventScroll:true});
  drawRibbon();
}
function drawer(title,body){
  $("drawer-title").textContent=title;$("drawer-body").innerHTML=body;
  if(!$("drawer").open){opener=focusKey(document.activeElement);$("drawer").showModal();}
  $("drawer").scrollTop=0;
}
function receiptDetail(r){
  const items=list(r.items);
  const heads=[["计价项"],["Token",1],["单价/百万Token",1],["金额",1]];
  return table(heads,items.map(p=>[
    `${esc(p.label)}<small class="cell-note">${esc(p.band||p.tier||"档位未记录")}</small>`,
    fmt(p.tokens),unitRate(p.rate),esc(p.cost==null?"待计价":usd(p.cost))
  ]),"暂无可分项的计价记录。");
}
async function receipt(model="",source="",company=""){
  const period=state.view==="models"?state.period:"day";
  const id=++state.receiptVersion;
  drawer("费用收据",'<div class="empty">正在读取用量和价格…</div>');
  const q=new URLSearchParams({date:state.date});if(model)q.set("model",model);if(source)q.set("source",source);if(company)q.set("company",company);if(period==="all")q.set("period","all");
  try{
    const data=await get(`/api/receipt?${q}`);if(id!==state.receiptVersion||!$("drawer").open)return;
    const rows=list(data.rows).filter(r=>!company||r.company===company).map(r=>{
      const detail=receiptDetail(r);
      return `<article class="detail-card"><h3>${esc(r.model)}</h3><div class="source-note">${esc(r.company||"未知公司")} · ${esc(r.source)} · ${fmt(r.tokens)}Token</div><div class="receipt-value">${esc(amount(r))}</div>${coverage(r)?`<p class="source-note">${esc(coverage(r))}</p>`:""}${detail}<p class="footnote">${esc(r.note||"")} ${link(r.url,"官方价格")}</p></article>`;
    }).join("");
    drawer("费用收据",`<p class="subtext">${esc(data.date)} · API等值费用（USD）</p><div class="receipt-list">${rows||'<div class="empty">该范围暂无用量记录。</div>'}</div>`);
  }catch(error){if(id===state.receiptVersion&&$("drawer").open)drawer("费用收据",`<div class="empty">读取失败。${esc(error.message)} ${btn("重试",`data-receipt-model="${esc(model)}" data-source="${esc(source)}" data-company="${esc(company)}"`,"tiny")}</div>`);}
}
async function task(path,button){
  button.disabled=true;
  try{
    await get(path,{method:"POST",headers:{"X-Infinite-Token":"1","Content-Type":"application/json"},body:"{}"});
    toast(path==="/api/scan"?"已启动本机扫描":"已启动价格更新");await load();
    clearTimeout(timer);timer=setTimeout(load,1400);
  }catch(error){toast(`操作失败。${error.message}`);button.disabled=false;}
}
document.addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  const k=b.dataset;
  if(k.view){selectView(k.view);return;}
  if(k.day){pickDate(k.day,false);return;}
  if(k.historyDay){pickDate(k.historyDay,true);return;}
  if("filterSource" in k||k.action==="day-models"){state.source=k.filterSource||"";state.company="";state.model="";state.period="day";selectView("models");return;}
  if(k.period){state.period=k.period;render();return;}
  if("receiptModel" in k){receipt(k.receiptModel,k.source,k.company||"");return;}
  if("project" in k){
    drawer("项目会话",`<p class="subtext">${esc(state.date)} · ${esc(k.project||"未归属项目")}</p>${sessionTable(list(state.data.sessions).filter(r=>(r.project||"")===k.project))}`);return;
  }
  if(k.action==="retry")load();
  if(k.action==="receipt")receipt();
  if(k.action==="filtered-receipt")receipt(state.model,state.source,state.company);
  if(k.action==="scan")task("/api/scan",b);
  if(k.action==="refresh-prices")task("/api/prices/refresh",b);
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
$("close-drawer").onclick=()=>$("drawer").close();
$("drawer").addEventListener("close",()=>{
  if($("drawer").open)return;
  state.receiptVersion++;
  if(document.activeElement===document.body&&opener)document.querySelector(opener)?.focus({preventScroll:true});
  opener="";
});
$("drawer").addEventListener("click",e=>{if(e.target===$("drawer")&&e.clientX<$("drawer").getBoundingClientRect().left)$("drawer").close();});
window.addEventListener("hashchange",()=>{const v=location.hash.slice(1);if(Object.hasOwn(titles,v)&&state.view!==v){state.view=v;render();}});
window.addEventListener("resize",drawRibbon);
state.date=localDate();state.windowEnd=state.date;$("date").value=state.date;
const initial=location.hash.slice(1);
if(Object.hasOwn(titles,initial))state.view=initial;
nav();load();
