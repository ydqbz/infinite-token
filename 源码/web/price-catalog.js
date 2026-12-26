"use strict";

const vendorIcons = {OpenAI:"openai", Anthropic:"anthropic", Google:"google", DeepSeek:"deepseek"};
function vendorLogo(company) {
 const file=vendorIcons[company];
 return typeof file==="string" ? `<span class="vendor-logo" aria-hidden="true"><img alt="" src="/assets/vendors/${file}.svg"></span>` : "";
}

// Derive families from a model's published name; new models remain searchable.
function modelFamily(p) {
 const name=p.model.toLowerCase();
 const gpt=name.match(/^gpt-(\d+o?)/);
 if(gpt)return "GPT-"+gpt[1];
 const claude=name.match(/^claude-([a-z]+)(?=-\d|$)/);
 if(claude)return "Claude "+claude[1][0].toUpperCase()+claude[1].slice(1);
 if(name.startsWith("gemini-"))return name.includes("flash")?"Gemini Flash":name.includes("pro")?"Gemini Pro":"Gemini";
 if(name.startsWith("deepseek-"))return "DeepSeek";
 return "其他系列";
}

// API rows are ranked by daily usage. Keep same-day launches and undated
// models in consistent ID order even as the usage totals change.
function byModelRelease(a,b) {
 const left=a.releasedOn||"",right=b.releasedOn||"";
 if(left!==right)return left>right?-1:1;
 return a.model===b.model?0:a.model<b.model?-1:1;
}

function hasPriceGap(p){
 return p.usedTokens>0 && (p.pricedTokens??(p.applicable?p.usedTokens:0))<p.usedTokens;
}
function dayPriceStatus(p){
 if(hasPriceGap(p))return p.pricedTokens>0?"部分计价":"待计价";
 if(p.evidenceState==="inferred")return p.usedTokens>0?"已补算":"可补算";
 return p.applicable?(p.usedTokens>0?"已计价":"可计价"):p.evidenceState==="prelaunch"?"尚未发布":"待核实";
}
function priceGap(p,day){
 if(!hasPriceGap(p))return "";
 const priced=p.pricedTokens||0;
 const ratio=100*priced/p.usedTokens;
 const percent=ratio>99.99?">99.99":ratio>0&&ratio<.01?"<0.01":String(+ratio.toFixed(2));
 return `<div class="price-gap"><div><strong>${dayPriceStatus(p)} · 覆盖${esc(percent)}%</strong>
   <div>共${fmt(p.usedTokens)}Token，${fmt(p.usedTokens-priced)}Token待计价</div></div>
   ${btn("查看原因 ↗",`data-receipt-model="${esc(p.model)}" data-receipt-date="${esc(day)}" data-source=""`,"tiny")}</div>`;
}

function priceTiers(p) {
 const tiers=p.peak?[["谷时",p],["峰时",p.peak]]:[["标准档",p],...(p.long?[["长上下文档",p.long]]:[])];
 const rateRows=tiers.map(([label,r],i)=>{
  const band=!p.peak&&p.threshold!=null?(i?"输入>":"输入≤")+fmt(p.threshold):label;
  const writes=[["5分钟",r.write5],["30分钟",r.write30],["1小时",r.write1h],["12小时",r.write12h]];
  return [esc(band),unitRate(r.input),unitRate(r.cached),unitRate(r.output),writes.filter(([,v])=>v!=null).map(([k,v])=>`<span class="write-rate">${k} ${unitRate(v)}</span>`).join("")||"—"];
 });
 return '<h3>适用价格 · 美元/百万Token</h3>'+table([["档位"],["输入",1],["缓存读",1],["输出",1],["缓存写入",1]],rateRows)+
 (p.peak?'<p class="source-note">北京时间周一至周五09:00–12:00、14:00–18:00为峰时（法定节假日除外）。按请求发生时刻选档。</p>':"");
}

function changeSummary(change) {
 if(!change?.items?.length)return "";
 const value=(n,unit)=>n==null?"—":unit==="tokens"?fmt(n)+" Token":unitRate(n);
 const first=change.items[0];
 const lines=change.items.map(x=>{
  return `<li><span>${esc(x.band)} · ${esc(x.label)}</span><span>${value(x.from,x.unit)} → <strong>${value(x.to,x.unit)}</strong></span></li>`;
 }).join("");
 return `<details class="rate-change"><summary><b>最近价格变化 · ${esc(change.observedOn)}</b><small>${esc(first.band)} · ${esc(first.label)}　${value(first.from,first.unit)} → ${value(first.to,first.unit)}${change.items.length>1?"　共"+change.items.length+"项":""}</small></summary><p>与${esc(change.previousOn)}的记录对比，费率单位为美元/百万Token。</p><ul>${lines}</ul></details>`;
}

function priceDetail(p,day,added) {
 const stateLabel=p.priceSource||(p.applicable?"当日有计价依据":"暂无历史记录");
 const notes={
  unpriced:"尚未核实此型号的官方价格。用量已入账，暂不计入费用。",
  prelaunch:"所选日期早于此型号的公开发布日期。",
  unavailable:"本机没有覆盖所选日期的价格记录。",
  reference:"之前的记录未注明覆盖所选日期，暂无法据此计价。",
  conflict:"所选日期的价格依据存在冲突，待核实。"
 };
 const meta=[];
 if(p.usedTokens>0)meta.push(["当日用量",fmt(p.usedTokens)+"Token"]);
 meta.push(["公开发布日期",p.releasedOn||"待核实"]);
 if(p.evidenceState==="reference"&&p.lastObservedOn)meta.push(["此前最近记录",p.lastObservedOn]);
 if(p.applicable&&p.checked)meta.push(["核价日期",p.checked]);
 const inferred=p.evidenceState==="inferred";
 if(inferred)meta.push(["同价核对日期",p.observedBefore+"、"+p.observedAfter]);
 if(p.applicable&&p.effectiveFrom)meta.push([inferred?"补算日期":"费率适用期",p.effectiveFrom+(p.effectiveTo&&p.effectiveTo!==p.effectiveFrom?" 至 "+p.effectiveTo:"")]);
 const proof=link(p.evidenceUrl||p.url,p.evidenceState==="unpriced"?"官方价格页":"价格依据");
 const terms=p.termsUrl&&p.termsUrl!==(p.evidenceUrl||p.url)?link(p.termsUrl,"计价条款"):"";
 const launch=p.releaseUrl&&p.releaseUrl!==(p.evidenceUrl||p.url)?link(p.releaseUrl,"发布记录"):"";
 return `<article class="panel panel-inner price-detail">
  <div class="price-identity">${vendorLogo(p.company)}<div><p class="subtext">${esc(p.company)} · ${esc(modelFamily(p))}</p><h2>${esc(p.model)}</h2></div></div>
  <p class="price-day-state"><time>${esc(day)}</time><strong>${esc(stateLabel)}</strong>${added?'<span class="price-added">本次新增</span>':""}</p>
  ${priceGap(p,day)}${p.applicable?priceTiers(p):`<p class="price-unavailable">${esc(notes[p.evidenceState]||notes.unavailable)}</p>`}
  ${meta.length?`<dl>${meta.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`:""}
  ${changeSummary(p.latestChange)}${proof||terms||launch?`<p class="footnote">${proof} ${terms} ${launch}</p>`:""}</article>`;
}

const manualPriceRefresh={pending:false,status:null};
function priceScheduleNote(status){
 if(!status.autoRefresh)return "";
 if(status.nextCheck&&["failed","partial"].includes(status.state)){
  return status.nextCheck.slice(11,19)+"自动重试";
 }
 return "北京时间零点自动核价，启动时补查当日价格";
}
function refreshNotice(status,pending=[],added=list(status.addedModels),localCount=0) {
 const manual=manualPriceRefresh;
 const checked=manual.pending||status.refreshing||status.attempted||added.length;
 if(!checked&&!pending.length)return "";
 const failed=list(status.failedSources),changed=list(status.changedModels);
 const names=ids=>ids.slice(0,3).join("、")+(ids.length>3?`等${ids.length}个`:"");
 let title,body;
 if(status.refreshing||manual.pending){
  title="正在刷新官方价格";
  body=status.totalSources?`已核查${status.completedSources||0}/${status.totalSources}个来源`:"正在连接官方价格来源…";
 }else{
  title=failed.length||status.state==="partial"||status.verifiedCount<status.totalModels?"官方目录核价未全部完成":"官方目录核价完成";
  if(status.state==="failed"||status.verifiedCount===0&&failed.length)title="本次核价未成功";
  const counts=status.totalModels?`官方目录已核实${status.verifiedCount||0}/${status.totalModels}个模型`:status.message;
  const changes=changed.length?"价格调整 "+names(changed):(!added.length&&!pending.length&&status.verifiedCount>0?"已核实模型未发现价格变化":"");
  if(pending.length){
   const missing=`当日有${pending.length}个模型仍有用量未计价`;
   title=checked?title+"，"+missing:missing;
  }
  const local=localCount?`另有${localCount}个仅在本机识别，未计入官方目录`:"";
  body=[status.attempted?"核查于"+status.attempted.slice(0,19).replace("T"," "):"",counts,local,added.length?"本次新增 "+names(added):"",changes,
   pending.length?"当日待核实 "+names(pending.map(p=>p.model)):"",failed.length?"待重试 "+failed.join("、"):"",priceScheduleNote(status)].filter(Boolean).join(" · ");
 }
 const busy=manual.pending||status.refreshing;
 return `<div class="price-notice" role="status" data-busy="${!!busy}"><span class="price-indicator" aria-hidden="true"></span><div><strong>${esc(title)}</strong><small>${esc(body)}</small></div></div>`;
}

async function refreshPrices(models=false) {
 const manual=manualPriceRefresh;
 if(manual.pending)return;
 manual.models=models;
 manual.pending=true;manual.status={refreshing:true};
 render();
 try{
  manual.status=await get(models?"/api/models/refresh":"/api/prices/refresh",{method:"POST",headers:{"X-Infinite-Token":"1","Content-Type":"application/json"},body:"{}"});
  do{
   await new Promise(resolve=>setTimeout(resolve,750));
   manual.status=await get("/api/prices/status");
   if(models&&!manual.status.refreshing){
    const scan=await get("/api/status");
    if(scan.scanning)manual.status={...manual.status,refreshing:true,scanning:true};
   }
   if(manual.status.refreshing&&["prices","models"].includes(state.view))render();
  }while(manual.status.refreshing);
 }catch(error){
  manual.status=null;
  toast("暂时无法确认核价结果，"+error.message);
 }finally{
  manual.pending=false;
  await load();
  if(["prices","models"].includes(state.view))render();
 }
}

document.addEventListener("change",event=>{
 if(event.target.id!=="price-scope")return;
 panels.priceScope=event.target.value;
 panels.priceModel="";
 render();
});

function prices(d) {
 const manual=manualPriceRefresh;
 if(!manual.pending&&manual.status?.attempted&&d.priceStatus?.attempted>=manual.status.attempted)manual.status=null;
 const status=manual.pending?manual.status:(d.priceStatus?.refreshing?d.priceStatus:manual.status||d.priceStatus||{});
 const busy=manual.pending||status.refreshing;
 const retry=list(status.failedSources).length||status.state==="failed";
 const added=new Set(list(status.addedModels??d.priceStatus?.addedModels));
 const rows=list(d.prices).slice().sort(byModelRelease);
 const used=rows.filter(p=>p.usedTokens>0), pending=used.filter(hasPriceGap);
 const local=rows.filter(p=>p.evidenceState==="unpriced");
 const scopes=[["","全部模型",rows],["used","当日使用",used],["pending","当日待核实",pending],["added","本次新增",rows.filter(p=>added.has(p.model))]];
 if(local.length)scopes.push(["local","仅本机识别",local]);
 const scope=scopes.find(([id,,items])=>id===panels.priceScope&&items.length)||scopes[0];
 panels.priceScope=scope[0];
 const companies=scope[2].map(r=>r.company);
 if(!companies.includes(panels.vendor))panels.vendor="";
 const companyRows=scope[2].filter(r=>!panels.vendor||r.company===panels.vendor);
 const families=companyRows.map(modelFamily);
 if(!families.includes(panels.family))panels.family="";
 const query=panels.search.trim().toLowerCase();
 const filtered=companyRows.filter(r=>(!panels.family||modelFamily(r)===panels.family)&&r.model.toLowerCase().includes(query));
 const selected=filtered.findIndex(p=>p.model===panels.priceModel);
 const page=listPage("price-catalog",JSON.stringify([d.date,panels.priceScope,panels.vendor,panels.family,query]),filtered,"模型目录",selected);
 const active=page.rows.find(p=>p.model===panels.priceModel)||page.rows[0];
 panels.priceModel=active?.model||"";
 const scopeOptions=scopes.map(([id,label,items])=>`<option value="${id}" ${id===panels.priceScope?"selected":""} ${items.length?"":"disabled"}>${label}（${items.length}）</option>`).join("");
 const toolbar=`<div class="price-tools"><select id="price-scope" aria-label="模型范围">${scopeOptions}</select>
  <select id="price-company" aria-label="价格公司">${options(companies,panels.vendor,"全部厂商")}</select>
  <select id="price-family" aria-label="模型系列">${options(families,panels.family,"全部系列")}</select>
  <input type="search" id="price-search" placeholder="搜索模型" aria-label="搜索模型" value="${esc(panels.search)}">
  ${btn(busy?"正在核价…":retry?"立即重试":"刷新官方价格",`data-action="refresh-prices" ${busy?"disabled":""}`,"tiny")}</div>`;
 const top=toolbar+refreshNotice(status,pending,[...added],local.length);
 if(!active)return `<div class="stack pricing-page">${top}<div class="panel empty">没有匹配的模型。</div></div>`;
 const rowState=dayPriceStatus;
 const buttons=page.rows.map(p=>`<button type="button" data-price="${esc(p.model)}" class="price-row" aria-pressed="${p===active}">${vendorLogo(p.company)}
  <span class="price-row-name"><b>${esc(p.model)}</b><small>${esc(p.company)} · ${p.usedTokens>0?"当日"+shortValue(p.usedTokens)+"Token":esc(modelFamily(p))}</small></span>
  <span class="price-row-status"><span>${added.has(p.model)?'<span class="price-added">新增</span> ':""}${rowState(p)}</span>
   <small>${p.releasedOn?`<time aria-label="发布于${esc(p.releasedOn)}">${esc(p.releasedOn)}</time>`:"日期待核实"}</small></span></button>`).join("");
 const choices=page.rows.map(p=>`<option value="${esc(p.model)}" ${p===active?"selected":""}>${esc(p.model)} · ${esc(p.releasedOn||"日期待核实")} · ${added.has(p.model)?"新增 · ":""}${rowState(p)}</option>`).join("");
 return `<div class="stack pricing-page">${top}<div class="price-layout"><section class="panel price-list" aria-label="模型目录">
   <div class="price-list-head"><h2>模型目录</h2><span>${filtered.length}个 · 发布日期从新到旧</span></div>
   <div class="price-options">${buttons}</div>
   <label class="price-picker" for="price-model">${vendorLogo(active.company)}<select id="price-model" aria-label="选择本页模型">${choices}</select></label>
   ${page.footer}</section>
   <div class="estimate-stack">${priceDetail(active,d.date,added.has(active.model))}${active.applicable?estimatePanel(active,d.date):""}</div></div></div>`;
}
