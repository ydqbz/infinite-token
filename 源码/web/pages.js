"use strict";
const presentation = {
 overview:"按天查看用量与折算费用",models:"按公司、工具和模型查看用量",projects:"查看所选日期的项目与会话",
 activity:"按日期回看活动记录",flow:"比较项目用量与费用，再查看模型构成",sources:"查看本机工具与计量覆盖范围",prices:"按使用日期查阅模型费率",feedback:"提交使用反馈或联系项目作者"
};
const panels = {page:0,pageSize:14,source:"",vendor:"",priceModel:"",search:"",flowDays:7,flowProject:null,flowModel:0,allProjects:false};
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
 return `<svg class="ledger-watermark" viewBox="0 0 1166 199" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="recede"><stop offset=".27" stop-color="black"/><stop offset=".57" stop-color="#ccc"/><stop offset="1" stop-color="white"/></linearGradient><mask id="wm-mask"><rect width="1166" height="199" fill="url(#recede)"/></mask><linearGradient id="wm-red"><stop stop-color="#834d4a" stop-opacity="0"/><stop offset=".53" stop-color="#bf6c64" stop-opacity=".82"/><stop offset="1" stop-color="#834d4a" stop-opacity="0"/></linearGradient></defs><g mask="url(#wm-mask)" fill="none">${strokes.join("")}<path d="${curve(-14,Math.PI-.23,Math.PI+.25)}" stroke="url(#wm-red)" stroke-width="1.7"/></g></svg>`;
}
const watermarkMarkup=watermark();
function overview(d){
 const t=d.totals, modelCount=new Set(d.models.map(m=>m.model)).size, sourceCount=new Set(d.models.map(m=>m.source)).size;
 return `<div class="stack"><section class="panel hero">${watermarkMarkup}<div class="hero-overline">${esc(shortDate(d.date))} · 用量摘要</div><div class="hero-metrics"><div class="metric"><div class="metric-label">当日Token</div><strong class="metric-value">${fmt(t.tokens)}</strong></div><div class="metric"><div class="metric-label">${partial(t)?"已计价小计":"API折算费用"}</div><strong class="metric-value ${covered(t)?"":"unknown"}">${esc(displayCost(t))}</strong></div></div><div class="hero-foot">${modelCount}个模型　·　${sourceCount}个工具　　${btn("查看当日收据 ↗",'data-action="receipt"',"receipt-link")}${coverage(t)?`<small>${esc(coverage(t))}</small>`:""}</div></section><div class="pair">${chart()}${toolShares(d)}</div><section class="panel panel-inner">${header("模型用量排行",btn("查看明细 ↗",'data-action="day-models"'))}${modelTable(list(d.models).slice(0,8))}</section></div>`;
}
function displayCost(r){return r.tokens>0?amount(r):usd(0);}
function shortDate(s){return `${+s.slice(5,7)}月${+s.slice(8,10)}日`;}
const hues=["#ee8178","#a7a8c6","#85b5b2","#c7aa85","#a2b283","#aab5c6"];
function toolShares(d){
 const totals=new Map();
 for(const m of d.models)totals.set(m.source,(totals.get(m.source)||0)+m.tokens);
 const entries=[...totals].sort((a,b)=>b[1]-a[1]);let pos=0;
 if(!entries.length||!d.totals.tokens)return `<section class="panel panel-inner">${header("工具占比")}<div class="empty">该日期暂无用量。</div></section>`;
 const colors=entries.map(([,v],i)=>{let start=pos;pos+=v/d.totals.tokens*100;return `${hues[i%hues.length]} ${start}% ${pos}%`});
 const legend=entries.map(([name,v],i)=>`<button class="share-line" data-filter-source="${esc(name)}"><i style="background:${hues[i%hues.length]}"></i><span>${esc(name)}</span><small>${shortValue(v)}Token</small><b>${+(v/d.totals.tokens*100).toFixed(1)}%</b></button>`).join("");
 return `<section class="panel panel-inner">${header("工具占比")}<div class="ring-wrap"><div class="ring" style="background:conic-gradient(${colors.join(",")})"><b>${+(entries[0][1]/d.totals.tokens*100).toFixed(1)}%</b></div><div class="ring-list">${legend}</div></div></section>`;
}
const bins=[0,1e7,5e7,1e8,2e8],binLabels=["低于1000万","1000万至不足5000万","5000万至不足1亿","1亿至不足2亿","2亿及以上"];
function activity(d){
 const history=list(d.history).slice().sort((a,b)=>b.date.localeCompare(a.date)), n=history.length;
 const size=panels.pageSize, count=Math.max(1,Math.ceil(n/size));
 panels.page=Math.max(0,Math.min(count-1,panels.page));
 const start=panels.page*size;
 const cells=history.slice(start,start+size).map(r=>`<button type="button" class="day-cell level${bins.filter(n=>r.tokens>=n).length-1} ${d.date===r.date?"active":""}" data-history-day="${esc(r.date)}" title="${esc(r.date)} · ${fmt(r.tokens)}Token" aria-label="${esc(r.date)} ${fmt(r.tokens)}Token"><small>${esc(r.date.slice(0,4))}</small><strong>${esc(r.date.slice(5).replace("-","/"))}</strong><span>${shortValue(r.tokens)}</span></button>`).join("");
 const legend=binLabels.map((v,i)=>`<span class="level${i}"><i></i>${v}</span>`).join("");
 return `<div class="stack"><section class="panel panel-inner">${header("有记录的日期",`<label>每页天数 <select id="page-size">${[14,28,56].map(k=>`<option ${k===size?'selected':''}>${k}</option>`).join("")}</select></label>`)}${cells?`<div class="activity">${cells}</div>`:'<div class="empty">尚无日期记录。</div>'}<div class="heat-legend">每日Token ${legend}</div><div class="page-footer"><span>共${n}个有记录的日期</span><div>${btn("‹",`aria-label="上一页" data-history-page="${panels.page-1}" ${panels.page===0?"disabled":""}`,"tiny")}　${panels.page+1} / ${count}　${btn("›",`aria-label="下一页" data-history-page="${panels.page+1}" ${panels.page>=count-1?"disabled":""}`,"tiny")}</div></div></section><section class="panel panel-inner">${header(`${d.date} · 当日会话`,`<span>${fmt(d.totals.tokens)}Token</span>`)}${sessionTable(list(d.sessions))}</section></div>`;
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
 const rows=list(d.sources),active=rows.find(s=>s.source===panels.source)||rows[0];
 if(!active)return `<section class="panel panel-inner">${header("本机来源",btn("重新扫描",'data-action="scan"',"tiny"))}<div class="empty">尚无来源记录。</div></section>`;
 const scan=d.status||{}, cards=rows.map(s=>{
  const [,,color]=sourceStyle(s.source);
  const name=s.source==="外部用量"?"外部导入":s.source;
  return `<button class="tool-card ${s===active?"selected":""}" style="--tone:${color}" data-tool="${esc(s.source)}" aria-pressed="${s===active}"><span class="tool-head"><span class="tool-icon">${sourceLogo(s)}</span><b>${esc(name)}</b><i>›</i></span><span class="tool-foot"><span>${s.events?shortValue(s.tokens)+"Token":s.files?fmt(s.files)+"个文件":"暂无用量记录"}</span><small>${sourceStatus(s,scan.scanning)}</small></span></button>`;
 }).join("");
 const note=active.note||"尚无来源说明"; const rootName=active.source.startsWith("外部用量")?"外部用量":active.source;
 return `<div class="stack"><div class="panel-header"><span>${rows.length}个来源　·　${rows.filter(s=>s.events>0).length}个已记录用量</span><span class="source-controls">${btn("添加来源",'data-root-editor=""',"tiny")}${btn(scan.scanning?"正在扫描…":"重新扫描",`data-action="scan" ${scan.scanning?"disabled":""}`,"tiny")}</span></div><div class="source-layout"><div class="tool-grid">${cards}</div><article class="panel panel-inner tool-details"><div class="panel-header"><span class="tool-icon large">${sourceLogo(active)}</span><span class="status-pill">${sourceStatus(active,scan.scanning)}</span></div><h2>${esc(active.source)}</h2><p class="subtext">已计量Token</p><strong class="detail-num">${active.events?fmt(active.tokens):"待取得"}</strong><dl><dt>来源文件</dt><dd>${fmt(active.files)}</dd><dt>用量记录</dt><dd>${fmt(active.events)}</dd><dt>记录范围</dt><dd>${esc(active.first?`${active.first} 至 ${active.last||active.first}`:"待确定")}</dd></dl><p class="source-note">${esc(note)}</p>${btn("设置来源目录",`data-root-editor="${esc(rootName)}"`,"tiny root-edit")}</article></div><p class="footnote">${esc([scan.message,scan.updated&&`最近更新 ${scan.updated}`].filter(Boolean).join(" · "))}</p></div>`;
}
function revealPriceSelection(previousScroll) {
 const viewport = document.querySelector(".price-options");
 if (!viewport?.clientHeight) return;
 if (previousScroll !== undefined) viewport.scrollTop = previousScroll;
 const selected = viewport.querySelector('[aria-pressed="true"]');
 if (!selected) return;
 const bounds = viewport.getBoundingClientRect();
 const row = selected.getBoundingClientRect();
 if (row.top < bounds.top) viewport.scrollTop += row.top - bounds.top;
 else if (row.bottom > bounds.bottom) viewport.scrollTop += row.bottom - bounds.bottom;
}

function prices(d){
 const rows=list(d.prices),companies=[...new Set(rows.map(r=>r.company))];
 const filtered=rows.filter(r=>(!panels.vendor||r.company===panels.vendor)&&String(r.model).toLowerCase().includes(panels.search.toLowerCase()));
 const active=filtered.find(r=>r.model===panels.priceModel)||filtered[0],status=d.priceStatus||{};
 let detail='';
 if(active){
  const p=active,applicable=p.applicable===true;
  const tiers=p.peak?[["谷时",p],["峰时",p.peak]]:[["标准档",p],...(p.long?[["长上下文档",p.long]]:[])];
  const rateRows=tiers.map(([label,r],i)=>[esc(p.peak?label:p.threshold!=null?(i?"输入>":"输入≤")+fmt(p.threshold):label),unitRate(r.input),unitRate(r.cached),unitRate(r.output),[["5分钟",r.write5],["30分钟",r.write30],["1小时",r.write1h],["12小时",r.write12h]].filter(pair=>pair[1]!=null).map(([key,v])=>`<span class="write-rate">${key} ${unitRate(v)}</span>`).join("")||"—"]);
  detail=`<article class="panel panel-inner price-detail"><p class="subtext">${esc(p.company)}</p><h2>${esc(p.model)}</h2><p class="price-status">${applicable?"当日适用费率":"当日费率待核"}</p><h3>${applicable?"适用价格":"最近核价参考"} · 美元/百万Token</h3>${table([["档位"],["输入",1],["缓存读",1],["输出",1],["缓存写入",1]],rateRows)}${p.peak?'<p class="source-note">北京时间周一至周五09:00–12:00、14:00–18:00为峰时（法定节假日除外），其余为谷时。按请求发生时刻选档。</p>':""}<dl><dt>使用日期</dt><dd>${esc(d.date)}</dd><dt>参考核价日期</dt><dd>${esc(p.checked||"未知")}</dd>${applicable?`<dt>适用日期</dt><dd>${esc(p.effectiveFrom||d.date)}${p.effectiveTo&&p.effectiveTo!==p.effectiveFrom?" 至 "+esc(p.effectiveTo):""}</dd>`:""}</dl><p class="footnote">${applicable?"当日记录按对应费率与请求档位折算。":"缺少覆盖当日的依据时，Token保留，费用待核。"} ${link(p.evidenceUrl||p.url,"价格依据")} ${p.termsUrl?link(p.termsUrl,"计价条款"):""}</p></article>`;
 }
 const tools = `<div class="price-tools">
   <select id="price-company" aria-label="价格公司">${options(companies,panels.vendor,"全部公司")}</select>
   <input type="search" id="price-search" placeholder="搜索模型" aria-label="搜索模型" value="${esc(panels.search)}">
   ${btn(status.refreshing?"正在刷新…":"刷新官方价格",`data-action="refresh-prices" ${status.refreshing?"disabled":""}`,"tiny")}
 </div>`;
 const note = status.message ? `<p class="footnote">${esc(status.message)}</p>` : "";
 if (!active) return `<div class="stack pricing-page">${tools}<div class="panel empty">没有匹配的模型。</div>${note}</div>`;
 const buttons = filtered.map(r => `<button type="button" data-price="${esc(r.model)}" class="price-row" aria-pressed="${r === active}">
   <span><b>${esc(r.model)}</b><small>${esc(r.company)}</small></span>
   <span class="price-row-status">${r.applicable ? "可计价" : "待核价"} <i aria-hidden="true">›</i></span>
 </button>`).join("");
 const choices = filtered.map(r => `<option value="${esc(r.model)}" ${r === active ? "selected" : ""}>${esc(r.model)} · ${esc(r.company)}</option>`).join("");
 return `<div class="stack pricing-page">${tools}
   <div class="price-layout">
     <section class="panel price-list" aria-label="模型目录">
       <div class="price-list-head"><h2>模型目录</h2><span>${filtered.length}个模型</span></div>
       <div class="price-options">${buttons}</div>
     </section>
     <label class="panel price-picker" for="price-model">选择模型<select id="price-model">${choices}</select></label>
     ${detail}
   </div>${note}
 </div>`;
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
function flow(d){
 ensureFlow(d);
 const data=flowState.data,timeRange=`<select id="flow-days" aria-label="流向统计周期">${[1,7,30,90,365].map(n=>`<option value="${n}" ${n===panels.flowDays?'selected':''}>${n===1?'所选日期':'近'+n+'天'}</option>`).join("")}</select>`;
 if(!data)return `<div class="panel panel-inner">${header("项目对比",timeRange)}<div class="empty">${flowState.error?`读取失败。${esc(flowState.error)} ${btn("重试",'data-action="flow-retry"',"tiny")}`:"正在读取所选周期…"}</div></div>`;
 const projects=list(data.projects),t=data.totals||{},index=Math.max(0,projects.findIndex(p=>p.project===panels.flowProject)),selected=projects[index],limit=6;
 const entries=panels.allProjects?projects:projects.slice(0,limit);
 if(selected&&!entries.includes(selected))entries.push(selected);
 function dollars(r){return esc(displayCost(r))+(partial(r)?"（小计）":"");}
 const costLabel=partial(t)?"已计价小计":"API折算费用";
 const strip=`<div class="sumstrip"><div><small>累计Token</small><b class="cnnum">${fmt(t.tokens)}</b></div><div><small>${costLabel}</small><b class="cnnum">${dollars(t).replace("（小计）","")}</b></div><div><small>统计周期</small><div class="rscope">${esc(data.start)} 至 ${esc(data.date)}</div></div><div><small>覆盖项目</small><div class="rscope">${projects.length}个项目　${timeRange}</div></div></div>`;
 if(!selected)return `<div class="costview">${strip}<div class="panel empty">所选周期暂无项目用量。</div></div>`;
 function bar(ratio,klass,label){
  const value=Number.isFinite(ratio)?Math.min(1,Math.max(0,ratio)):0;
  return `<span class="lensbar ${klass} ${value>.85?"end":""}" style="--pct:${pct(value)}"><i></i><em>${esc(label)}</em></span>`;
 }
 const rows=entries.map(p=>{
  const tokenShare=p.tokens/(t.tokens||1),costShare=p.cost/(t.cost||1);
  return `<button class="projectrow" data-flow-project="${esc(p.project??"")}" aria-pressed="${p===selected}"><span class="projhead"><b class="projname">${esc(p.project||"未归属项目")}</b><span class="projtotal">${shortValue(p.tokens)}Token　${dollars(p)}</span></span><span class="lensbars">${bar(tokenShare,"",pct(tokenShare))}${bar(costShare,"redbar",covered(p)&&t.cost>0?pct(costShare):covered(p)?"—":"待计价")}</span></button>`;
 }).join("");
 const models=list(selected.models),m=models[panels.flowModel]||models[0];
 const modelChoices=models.map((v,i)=>`<button class="modelchip" data-flow-model="${i}" aria-pressed="${v===m}"><span>${esc(v.model||"未知模型")}</span><small>${shortValue(v.tokens)}Token · <b>${dollars(v)}</b></small></button>`).join("");
 const items=list(m?.items);
 const pricedSum=items.reduce((a,v)=>a+(v.cost||0),0);
 const parts=pricedSum?`<div class="coststrip">${items.filter(v=>v.cost>0).map(v=>`<span style="flex:${v.cost};background:${partColor(v.label)}" title="${esc(v.label)} ${pct(v.cost/pricedSum)}"></span>`).join("")}</div>`:"";
 const differential=100*(selected.cost/(t.cost||1)-selected.tokens/(t.tokens||1));
 const compare=covered(selected)&&t.cost>0?`，${partial(t)?"已计价费用":"费用"}占比比用量占比${differential>=0?"高":"低"}${Math.abs(differential).toFixed(1)}个百分点。`:"。";
 const right=`<div class="detailcap">项目明细</div><div class="detailhead"><h2>${esc(selected.project||"未归属项目")}</h2><strong>${dollars(selected)}</strong></div><p class="lensdescription">${shortValue(selected.tokens)}Token${compare}</p><div class="modelchoice">${modelChoices}</div>${parts}${table([["计费分项"],["Token",1],["折算费用",1]],items.map(v=>[`<i class="part-key" style="background:${partColor(v.label)}"></i>${esc(v.label)}`,fmt(v.tokens),dollars(v)]),"暂无用量分项。")}`;
 return `<div class="costview">${strip}<div class="lensgrid"><section class="lenspanel"><div class="lenspad"><h2>项目占比</h2><div class="lenslegend"><span><i></i>Token占比</span><span><i class="costline"></i>${partial(t)?"已计价费用占比":"费用占比"}</span></div></div><div class="lensaxis">${[0,25,50,75,100].map(n=>`<span>${n}%</span>`).join("")}</div><div class="lensrows">${rows}</div>${projects.length>limit?`<div class="lensbottom">${btn(panels.allProjects?"收起项目":`显示全部${projects.length}个项目`,'data-action="flow-more"')}</div>`:""}</section><section class="lenspanel"><div class="lenspad">${right}</div></section></div>${coverage(t)?`<p class="footnote">${esc(coverage(t))}</p>`:""}</div>`;
}
function partColor(label){return /输出/.test(label)?"#f18379":/读取/.test(label)?"#c7b69d":/写入/.test(label)?"#99b8b1":"#9fa4b4";}
