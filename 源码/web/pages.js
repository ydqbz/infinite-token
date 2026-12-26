"use strict";
const presentation = {
 overview:"按天查看用量与折算费用",models:"按公司、工具和模型查看用量",projects:"查看所选日期的项目与会话",
 activity:"按日期回看活动记录",flow:"按模型或项目比较用量和折算费用",sources:"查看本机工具与计量覆盖范围",prices:"按使用日期查阅模型费率",feedback:"提交使用反馈或联系项目作者",
 quotas:"剩余额度、数据来源和下一次重置",habits:"查看常用时段与模型偏好",settings:"调整主题、窗口与使用偏好"
};
const panels = {page:0,pageSize:14,source:"",vendor:"",family:"",priceModel:"",priceScope:"",search:"",
 flowDays:7,flowBy:"model",flowTopModel:null,flowProject:null,flowModel:null};
function watermark(){
 const strokes=[];
 function curve(width,start=0,end=Math.PI*2){
  const points=[],steps=Math.max(20,Math.ceil(250*(end-start)/(Math.PI*2)));
  for(let i=0;i<=steps;i++){
   const a=start+(end-start)*i/steps, du=395*Math.cos(a),dv=168*Math.cos(2*a);
   const depth=width*(.64+.36*Math.cos(a))/Math.hypot(du,dv);
   const x=395*Math.sin(a)-dv*depth,y=84*Math.sin(2*a)+du*depth,tilt=-8*Math.PI/180;
   points.push(`${i?'L':'M'}${(801+x*Math.cos(tilt)-y*Math.sin(tilt)).toFixed(1)} ${(103+x*Math.sin(tilt)+y*Math.cos(tilt)).toFixed(1)}`);
  }
  return points.join("");
 }
 for(const w of [-20,-15,-10,-5,0,5,10,15,20]){
  strokes.push(`<path d="${curve(w)}" stroke="#a8a9ad" opacity="${Math.abs(w)===20?.24:.105}" stroke-width="${Math.abs(w)===20?1.3:1}"/>`);
 }
 return `<svg class="ledger-watermark" viewBox="0 0 1166 199" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="recede"><stop offset=".27" stop-color="black"/><stop offset=".57" stop-color="#ccc"/><stop offset="1" stop-color="white"/></linearGradient><mask id="wm-mask"><rect width="1166" height="199" fill="url(#recede)"/></mask><linearGradient id="wm-red"><stop stop-color="var(--accent)" stop-opacity="0"/><stop offset=".53" stop-color="var(--accent-visible)" stop-opacity=".82"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs><g mask="url(#wm-mask)" fill="none">${strokes.join("")}<path d="${curve(-14,Math.PI-.23,Math.PI+.25)}" stroke="url(#wm-red)" stroke-width="1.7"/></g></svg>`;
}
const watermarkMarkup=watermark();
function heroValue(text) {
 if (!/\d/.test(text)) return esc(text);
 const glyphs = Array.from(text, ch =>
   '<span data-glyph="'+esc(ch)+'"'+(/\d/.test(ch)?' class="metric-digit"':'')+'></span>').join('');
 return '<span class="metric-exact">'+esc(text)+'</span><span class="metric-glyphs" aria-hidden="true">'+glyphs+'</span>';
}
function heroCoverage(t){
 if(!t.tokens)return "";
 const rate = `计价覆盖${esc(coverageRate(t))}`+(t.inferredTokens>0?(t.inferredTokens===t.pricedTokens?" · 按前后同价补算":" · 含补算"):"");
 if(t.pricedTokens===t.tokens)return `<span class="pricing-covered">${rate}</span>`;
 return `<button class="pricing-gap" data-action="unpriced" aria-haspopup="dialog">
   <span>${rate}</span><strong>${fmt(t.tokens-t.pricedTokens)}Token待计价 <span aria-hidden="true">↗</span></strong>
 </button>`;
}
function showUnpriced(d){
 const t=d.totals, rates=new Map(list(d.prices).map(row=>[row.model,row]));
 const pending=r=>r.tokens-r.pricedTokens;
 const rows=list(d.models).filter(r=>pending(r)>0).sort((a,b)=>pending(b)-pending(a));
 const subtotal=covered(t) ? "已计价小计 "+esc(amount(t)) : "全部待计价";
 drawer("待计价明细",()=>{
   const page=listPage("unpriced",d.date,rows,"待计价模型");
   const items=page.rows.map(row=>{
     const rate=rates.get(row.model);
     const note=!rate||rate.evidenceState==="unpriced" ? "暂无已核实的模型费率" : rate.applicable===false
       ? "费率未覆盖"+esc(d.date) : "当日有费率，具体原因见收据";
     return `<li><div><b>${esc(row.model)}</b><span>${esc(row.source)}</span></div>
       <div><strong>${fmt(pending(row))}Token待计价</strong>
       ${btn("查看收据 ↗",`data-receipt-model="${esc(row.model)}" data-receipt-date="${esc(d.date)}" data-source="${esc(row.source)}" data-company="${esc(row.company)}" aria-label="查看${esc(row.source)}的${esc(row.model)}收据"`)}</div>
       <p>${note}</p></li>`;
   }).join("");
   return `<div class="pricing-summary"><p>${esc(d.date)} · ${subtotal}</p>
     <p>${esc(coverage(t))}</p><strong>${fmt(pending(t))}Token待计价，未计入费用</strong></div>
     <ul class="pricing-breakdown">${items}</ul>${page.footer}`;
 });
}
function overview(d){
 const t=d.totals, modelCount=new Set(d.models.map(m=>m.model)).size, sourceCount=new Set(d.models.map(m=>m.source)).size;
 return `<div class="stack"><section class="panel hero">${watermarkMarkup}<div class="hero-overline">${esc(shortDate(d.date))} · 已入账用量</div><div class="hero-metrics" data-metric-date="${esc(d.date)}"><div class="metric"><div class="metric-label">当日Token</div><strong class="metric-value">${heroValue(fmt(t.tokens))}</strong></div><div class="metric metric-pricing"><div><div class="metric-label">${partial(t)?"已计价小计":"API折算费用"}</div><strong class="metric-value ${covered(t)?"":"unknown"}">${heroValue(displayCost(t))}</strong></div>${heroCoverage(t)}</div></div><div class="hero-foot">${modelCount}个模型　·　${sourceCount}个工具　　${btn("查看当日收据 ↗",'data-action="receipt"',"receipt-link")}</div></section><div class="home-columns"><div class="home-analysis"><div id="studio-trend">${dailyTrend()}</div><section class="panel panel-inner">${header("模型用量排行",btn("查看明细 ↗",'data-action="day-models"'))}${modelTable(list(d.models).slice(0,8))}</section></div><div class="home-context">${StudioInsights.mini()}${toolShares(d)}</div></div></div>`;
}
function displayCost(r){return r.tokens>0?amount(r):usd(0);}
function shortDate(s){return `${+s.slice(5,7)}月${+s.slice(8,10)}日`;}
const hues=["var(--accent)","#a7a8c6","#85b5b2","#c7aa85","#a2b283","#aab5c6"];
function toolShares(d){
 const totals=new Map();
 for(const m of d.models)totals.set(m.source,(totals.get(m.source)||0)+m.tokens);
 const entries=[...totals].sort((a,b)=>b[1]-a[1]);let pos=0;
 if(!entries.length||!d.totals.tokens)return `<section class="panel panel-inner">${header("工具占比")}<div class="empty">该日期暂无用量。</div></section>`;
 const colors=entries.map(([,v],i)=>{let start=pos;pos+=v/d.totals.tokens*100;return `${hues[i%hues.length]} ${start}% ${pos}%`});
 const page=listPage("share-legend",d.date,entries,"工具占比");
 const legend=page.rows.map(([name,v],i)=>`<button class="share-line" data-filter-source="${esc(name)}"><i style="background:${hues[(page.start+i)%hues.length]}"></i><span>${esc(name)}</span><small>${shortValue(v)}Token</small><b>${+(v/d.totals.tokens*100).toFixed(1)}%</b></button>`).join("");
 return `<section class="panel panel-inner">${header("工具占比")}<div class="ring-wrap"><div class="ring" style="background:conic-gradient(${colors.join(",")})"><b>${+(entries[0][1]/d.totals.tokens*100).toFixed(1)}%</b></div><div class="ring-list">${legend}</div></div>${page.footer}</section>`;
}
const bins=[0,1e7,5e7,1e8,2e8],binLabels=["低于1000万","1000万至不足5000万","5000万至不足1亿","1亿至不足2亿","2亿及以上"];
function activity(d){
 const history=list(d.history).slice().sort((a,b)=>b.date.localeCompare(a.date)), n=history.length;
 const size=panels.pageSize, count=Math.max(1,Math.ceil(n/size));
 panels.page=Math.max(0,Math.min(count-1,panels.page));
 const start=panels.page*size;
 const cells=history.slice(start,start+size).map(r=>`<button type="button" class="day-cell level${bins.filter(n=>r.tokens>=n).length-1} ${d.date===r.date?"active":""}" data-history-day="${esc(r.date)}" title="${esc(r.date)} · ${fmt(r.tokens)}Token" aria-label="${esc(r.date)} ${fmt(r.tokens)}Token"><small>${esc(r.date.slice(0,4))}</small><strong>${esc(r.date.slice(5).replace("-","/"))}</strong><span>${shortValue(r.tokens)}</span></button>`).join("");
 const legend=binLabels.map((v,i)=>`<span class="level${i}"><i></i>${v}</span>`).join("");
 return `<div class="stack"><section class="panel panel-inner">${header("有记录的日期",`<label>每页天数 <select id="page-size">${[14,28,56].map(k=>`<option ${k===size?'selected':''}>${k}</option>`).join("")}</select></label>`)}${cells?`<div class="activity">${cells}</div>`:'<div class="empty">尚无日期记录。</div>'}<div class="heat-legend">每日Token ${legend}</div><div class="page-footer"><span>共${n}个有记录的日期</span><div class="page-controls">${pageArrow(-1,`aria-label="上一页" data-history-page="${panels.page-1}" ${panels.page===0?"disabled":""}`)}<span>${panels.page+1} / ${count}</span>${pageArrow(1,`aria-label="下一页" data-history-page="${panels.page+1}" ${panels.page>=count-1?"disabled":""}`)}</div></div></section><section class="panel panel-inner">${header(`${d.date} · 当日会话`,`<span>${fmt(d.totals.tokens)}Token</span>`)}${sessionTable(list(d.sessions))}</section></div>`;
}
const sourceStyles = [
 [/claude桌面/i, "Cd", "#c49a86"], [/claude/i, "Cc", "#da8b70"],
 [/codex/i, "Cx", "#97caff"], [/antigravity/i, "Ag", "#aa9add"],
 [/cursor/i, "Cu", "#ccc9c5"], [/trae/i, "Tr", "#70dba5"],
 [/deepseek.*harness/i, "Dh", "#80aaff"], [/vs\s*code|visual studio code/i, "Vs", "#5da7da"],
 [/chatgpt/i, "Cg", "#93c5b6"], [/gemini/i, "Ge", "#a9adf9"],
 [/kimi/i, "Ki", "#a6baee"], [/豆包/, "豆", "#8fced9"], [/github/i, "Gh", "#bdadc9"]
];
function sourceStyle(name) {
 return sourceStyles.find(([pattern]) => pattern.test(name)) || [null, Array.from(name.trim()).slice(0, 2).join("") || "?", "#b6acbd"];
}
let extraIcons = {};
function sourceLogo(s) {
 const imported = s.source.startsWith("外部用量 · ");
 const name = imported ? s.source.slice("外部用量 · ".length) : s.source;
 const file = Object.hasOwn(extraIcons, name) ? extraIcons[name] : imported && extraIcons["外部用量"];
 if (file && /^[a-z0-9-]+\.(?:png|svg)$/.test(file)) return `<img src="/assets/${file}" alt="">`;
 const [, initials, color] = sourceStyle(s.source);
 return `<span class="source-initials" style="--tone:${color}" aria-hidden="true">${esc(initials)}</span>`;
}
function sourceStatus(s,scanning){
 const note=String(s.note||"");
 if(s.events>0)return /读取失败|缺少可读/.test(note)?"部分可计量":"已记录";
 if(scanning)return "正在核对";
 if(/读取失败/.test(note))return "读取失败";
 if(s.files>0)return "待计量";
 if(s.source==="外部用量")return "导入入口";
 if(s.installed||s.detected)return "待计量";
 return "未发现记录";
}
function sources(d){
 const rows=list(d.sources),page=listPage("source-directory","sources",rows,"数据来源");
 const active=page.rows.find(s=>s.source===panels.source)||page.rows[0];
 if(!active)return `<section class="panel panel-inner">${header("本机来源",btn("重新扫描",'data-action="scan"',"tiny"))}<div class="empty">尚无来源记录。</div></section>`;
 const scan=d.status||{}, cards=page.rows.map(s=>{
  const [,,color]=sourceStyle(s.source);
  const name=s.source==="外部用量"?"外部导入":s.source;
  return `<button class="tool-card ${s===active?"selected":""}" style="--tone:${color}" data-tool="${esc(s.source)}" aria-pressed="${s===active}"><span class="tool-head"><span class="tool-icon">${sourceLogo(s)}</span><b>${esc(name)}</b><i>›</i></span><span class="tool-foot"><span>${s.events?shortValue(s.tokens)+"Token":s.files?fmt(s.files)+"个文件":"暂无用量记录"}</span><small>${sourceStatus(s,scan.scanning)}</small></span></button>`;
 }).join("");
 const note=active.note||"尚无来源说明"; const rootName=active.source.startsWith("外部用量")?"外部用量":active.source;
 return `<div class="stack"><div class="panel-header"><span>${rows.length}个来源　·　${rows.filter(s=>s.events>0).length}个已记录用量</span><span class="source-controls">${btn("添加来源",'data-root-editor=""',"tiny")}${btn(scan.scanning?"正在扫描…":"重新扫描",`data-action="scan" ${scan.scanning?"disabled":""}`,"tiny")}</span></div><div class="source-layout"><div><div class="tool-grid">${cards}</div>${page.footer}</div><article class="panel panel-inner tool-details"><div class="panel-header"><span class="tool-icon large">${sourceLogo(active)}</span><span class="status-pill">${sourceStatus(active,scan.scanning)}</span></div><h2>${esc(active.source)}</h2><p class="subtext">已计量Token</p><strong class="detail-num">${active.events?fmt(active.tokens):"待取得"}</strong><dl><dt>来源文件</dt><dd>${fmt(active.files)}</dd><dt>用量记录</dt><dd>${fmt(active.events)}</dd><dt>记录范围</dt><dd>${esc(active.first?`${active.first} 至 ${active.last||active.first}`:"待确定")}</dd></dl><p class="source-note">${esc(note)}</p>${btn("设置来源目录",`data-root-editor="${esc(rootName)}"`,"tiny root-edit")}</article></div><p class="footnote">${esc([scan.message,scan.updated&&`最近更新 ${scan.updated}`].filter(Boolean).join(" · "))}</p></div>`;
}
let flowRequest=0,flowState={key:"",snapshot:null,data:null,error:""};
function ensureFlow(d){
 const key=`${d.date}/${panels.flowDays}`;
 if(key===flowState.key&&flowState.snapshot===d)return;
 const id=++flowRequest;
 flowState={key,snapshot:d,data:key===flowState.key?flowState.data:null,error:""};
 get(`/api/flow?date=${encodeURIComponent(d.date)}&days=${panels.flowDays}`).then(result=>{
  if(id!==flowRequest)return;
  flowState.data=result;if(state.view==="flow")render();
 }).catch(err=>{
  if(id!==flowRequest)return;
  flowState.error=err.message;flowState.data=null;if(state.view==="flow")render();
 });
}
const pct=n=>`${Number((n*100).toFixed(1))}%`;
const flowModelKey=row=>JSON.stringify([row.company,row.model]);
const flowCost=row=>esc(displayCost(row))+(partial(row)?"（小计）":"");

function flowBars(row,totals){
 const value=row.tokens/(totals.tokens||1),cost=row.cost/(totals.cost||1);
 function bar(ratio,kind,label,text){
  const width=Number.isFinite(ratio)?Math.max(0,Math.min(100,100*ratio)):0;
  return `<span class="lensbar ${kind}" style="--pct:${width}%"><span class="sr-only">${label}</span><i></i><em>${esc(text)}</em></span>`;
 }
 return `<span class="lensbars">${bar(value,"","Token占比",pct(value))}${bar(cost,"redbar","费用占比",!covered(row)?"待计价":totals.cost>0?pct(cost):"—")}</span>`;
}

function flowItems(row){
 const items=list(row?.items);
 const priced=items.filter(v=>v.cost>0),sum=priced.reduce((a,v)=>a+v.cost,0);
 const parts=sum?`<div class="coststrip">${priced.map(v=>`<span style="flex:${v.cost};background:${partColor(v.label)}" title="${esc(v.label)} ${pct(v.cost/sum)}"></span>`).join("")}</div>`:"";
 return parts+table([["计费分项"],["Token",1],["折算费用",1]],items.map(v=>[
  `<i class="part-key" style="background:${partColor(v.label)}"></i>${esc(v.label)}`,fmt(v.tokens),flowCost(v)
 ]),"暂无用量分项。");
}

function flowDistribution(model,scope){
 function details(key,title,name){
  const page=listPage("flow-detail-"+key,scope,list(model[key]),title);
  const rows=page.rows.map(v=>[name(v),fmt(v.tokens),flowCost(v)]);
  return table([[title],["Token",1],["折算费用",1]],rows)+page.footer;
 }
 return details("sources","使用工具",s=>`<span class="flow-source"><span class="tool-icon">${sourceLogo(s)}</span>${esc(s.source)}</span>`)
       +details("projects","项目与会话分类",p=>esc(p.project||"未归属项目"));
}

function flowProjectModels(selected,scope){
 const page=listPage("flow-models",scope,list(selected.models),"流向模型");
 const model=page.rows.find(v=>flowModelKey(v)===panels.flowModel)||page.rows[0];
 const choices=page.rows.map(v=>`<button class="modelchip" data-flow-model="${esc(flowModelKey(v))}" aria-pressed="${v===model}"><span>${esc(v.model||"未知模型")}</span><small>${shortValue(v.tokens)}Token · <b>${flowCost(v)}</b></small></button>`).join("");
 return `<div class="modelchoice">${choices}</div>${page.footer}${flowItems(model)}`;
}

function flowCount(groups,byModel){
 if(byModel)return `${groups.length}个模型`;
 const extra=groups.filter(g=>!g.project||["独立会话","未归属项目"].includes(g.project)).length;
 return `${groups.length-extra}个项目`+(extra?`，另有${extra}类会话`:"");
}

function flow(d){
 ensureFlow(d);
 const data=flowState.data,byModel=panels.flowBy==="model",label=byModel?"模型":"项目";
 const timeRange=`<select id="flow-days" aria-label="流向统计周期">${[1,7,30,90,365].map(n=>`<option value="${n}" ${n===panels.flowDays?'selected':''}>${n===1?'所选日期':'近'+n+'天'}</option>`).join("")}</select>`;
 if(!data)return `<div class="panel panel-inner">${header(label+"对比",timeRange)}<div class="empty">${flowState.error?`读取失败。${esc(flowState.error)} ${btn("重试",'data-action="flow-retry"',"tiny")}`:"正在读取所选周期…"}</div></div>`;
 const groups=list(byModel?data.models:data.projects),t=data.totals||{},periodKey=JSON.stringify([data.start,data.date]);
 const page=listPage(byModel?"flow-top-models":"flow-projects",periodKey,groups,"流向"+label);
 const selected=page.rows.find(v=>byModel?flowModelKey(v)===panels.flowTopModel:v.project===panels.flowProject)||page.rows[0];
 const strip=`<div class="sumstrip">
   <div><small>累计Token</small><b class="cnnum">${fmt(t.tokens)}</b></div>
   <div><small>${partial(t)?"已计价小计":"API折算费用"}</small><b class="cnnum">${esc(displayCost(t))}</b></div>
   <div><small>统计周期</small><div class="rscope"><span><time>${esc(data.start)}</time> 至 <time>${esc(data.date)}</time></span></div></div>
   <div><small>覆盖${label}</small><div class="rscope"><span>${flowCount(groups,byModel)}</span>${timeRange}</div></div>
  </div>`;
 const switcher=`<div class="flow-switch" role="group" aria-label="用量分类">
   <button type="button" data-flow-by="model" aria-pressed="${byModel}">按模型</button>
   <button type="button" data-flow-by="project" aria-pressed="${!byModel}">按项目</button>
  </div>`;
 const heading=`<div class="flow-heading"><h2>${label}占比</h2>${switcher}</div>`;
 if(!selected)return `<div class="costview">${strip}<div class="panel panel-inner">${heading}<div class="empty">所选周期暂无用量。</div></div></div>`;
 const title=p=>esc(byModel?p.model||"未知模型":p.project||"未归属项目");
 const rows=page.rows.map(p=>{
  const attr=byModel?`data-flow-top-model="${esc(flowModelKey(p))}"`:`data-flow-project="${esc(p.project??"")}"`;
  return `<button class="projectrow" ${attr} aria-pressed="${p===selected}" aria-controls="flow-detail">
   <span class="projhead"><b class="projname">${byModel?vendorLogo(p.company):""}<span>${title(p)}</span></b><span class="projtotal">${shortValue(p.tokens)}Token　${flowCost(p)}</span></span>
   ${flowBars(p,t)}
  </button>`;
 }).join("");
 const scope=JSON.stringify([periodKey,byModel?flowModelKey(selected):selected.project]);
 const delta=100*(selected.cost/(t.cost||1)-selected.tokens/(t.tokens||1));
 const compare=covered(selected)&&t.cost>0?(Math.abs(delta)<.05?"用量和费用占比接近":`${partial(t)?"已计价费用":"费用"}占比较用量占比${delta>0?"高":"低"}${Math.abs(delta).toFixed(1)}个百分点`):"";
 const right=`<div class="detailcap">${label}明细${byModel&&selected.company?" · "+esc(selected.company):""}<button class="link-btn flow-back" data-flow-back>返回列表</button></div>
  <div class="detailhead"><h2>${title(selected)}</h2><strong>${flowCost(selected)}</strong></div>
  <p class="lensdescription">${fmt(selected.tokens)}Token${compare?"，"+compare:""}。${esc(coverage(selected))}</p>
  ${byModel?flowItems(selected)+flowDistribution(selected,scope):flowProjectModels(selected,scope)}`;
 return `<div class="costview">${strip}<div class="lensgrid">
  <section class="lenspanel flow-list"><div class="lenspad">${heading}
   <div class="lenslegend"><span><i></i>Token占比</span><span><i class="costline"></i>${partial(t)?"已计价费用占比":"费用占比"}</span></div></div>
   <div class="lensaxis" aria-hidden="true">${[0,25,50,75,100].map(n=>`<span>${n}%</span>`).join("")}</div>
   <div class="lensrows">${rows}</div>${page.footer}
  </section>
  <section id="flow-detail" tabindex="-1" aria-label="${label}明细" class="lenspanel"><div class="lenspad">${right}</div></section>
 </div>${coverage(t)?`<p class="footnote">${esc(coverage(t))}</p>`:""}</div>`;
}
function partColor(label){return /输出/.test(label)?"var(--accent-visible)":/读取/.test(label)?"#c7b69d":/写入/.test(label)?"#99b8b1":"#9fa4b4";}
