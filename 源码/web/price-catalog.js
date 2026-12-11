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
 const claude=name.match(/^claude-(opus|sonnet|haiku|fable)/);
 if(claude)return "Claude "+claude[1][0].toUpperCase()+claude[1].slice(1);
 if(name.startsWith("gemini-"))return name.includes("flash")?"Gemini Flash":name.includes("pro")?"Gemini Pro":"Gemini";
 if(name.startsWith("deepseek-"))return "DeepSeek";
 return "其他系列";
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

function priceDetail(p,day) {
 const stateLabel=p.priceSource||(p.applicable?"当日有计价依据":"暂无历史记录");
 const notes={
  prelaunch:"所选日期早于此型号的公开发布日期。",
  unavailable:"本机没有覆盖所选日期的价格记录。",
  reference:"之前的记录未注明覆盖所选日期，暂无法据此计价。",
  conflict:"所选日期的价格依据存在冲突，待核实。"
 };
 const meta=[];
 if(p.releasedOn)meta.push(["公开发布日期",p.releasedOn]);
 if(p.evidenceState==="reference"&&p.lastObservedOn)meta.push(["此前最近记录",p.lastObservedOn]);
 if(p.applicable&&p.checked)meta.push(["核价日期",p.checked]);
 if(p.applicable&&p.effectiveFrom)meta.push(["费率适用期",p.effectiveFrom+(p.effectiveTo&&p.effectiveTo!==p.effectiveFrom?" 至 "+p.effectiveTo:"")]);
 const proof=link(p.evidenceUrl||p.url,"价格依据");
 const terms=p.termsUrl&&p.termsUrl!==(p.evidenceUrl||p.url)?link(p.termsUrl,"计价条款"):"";
 return `<article class="panel panel-inner price-detail">
  <div class="price-identity">${vendorLogo(p.company)}<div><p class="subtext">${esc(p.company)} · ${esc(modelFamily(p))}</p><h2>${esc(p.model)}</h2></div></div>
  <p class="price-day-state"><time>${esc(day)}</time><strong>${esc(stateLabel)}</strong></p>
  ${p.applicable?priceTiers(p):`<p class="price-unavailable">${esc(notes[p.evidenceState]||notes.unavailable)}</p>`}
  ${meta.length?`<dl>${meta.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`:""}
  ${changeSummary(p.latestChange)}<p class="footnote">${proof} ${terms}</p></article>`;
}

const manualPriceRefresh={pending:false,status:null,error:"",requested:false};
function refreshNotice(status) {
 const manual=manualPriceRefresh;
 if(!manual.requested&&!status.refreshing&&!status.attempted)return "";
 const failed=list(status.failedSources),changed=list(status.changedModels);
 let title,body;
 if(manual.error){
  title="暂时无法确认核价结果";body=manual.error;
 }else if(status.refreshing||manual.pending){
  title="正在刷新官方价格";
  body=status.totalSources?`已核查${status.completedSources||0}/${status.totalSources}个来源`:"正在连接官方价格来源…";
 }else{
  title=failed.length||status.state==="partial"?"部分价格仍待核实":"价格核查完成";
  if(status.state==="failed"||status.verifiedCount===0&&failed.length)title="本次核价未成功";
  const counts=status.totalModels?`已核实${status.verifiedCount||0}/${status.totalModels}个模型`:status.message;
  const changes=changed.length?"价格有变化："+changed.join("、"):(status.verifiedCount>0?"已核实模型未发现价格变化":"");
  body=[status.attempted?.slice(0,10),counts,changes,failed.length?"待重试："+failed.join("、"):""].filter(Boolean).join(" · ");
 }
 const busy=manual.pending||status.refreshing;
 return `<div class="price-notice" role="status" data-busy="${!!busy}"><span class="price-indicator" aria-hidden="true"></span><div><strong>${esc(title)}</strong><small>${esc(body)}</small></div></div>`;
}

async function refreshPrices() {
 const manual=manualPriceRefresh;
 if(manual.pending)return;
 manual.requested=true;manual.pending=true;manual.error="";manual.status={refreshing:true};
 render();
 try{
  await get("/api/prices/refresh",{method:"POST",headers:{"X-Infinite-Token":"1","Content-Type":"application/json"},body:"{}"});
  do{
   await new Promise(resolve=>setTimeout(resolve,750));
   manual.status=await get("/api/prices/status");
   if(manual.status.refreshing&&state.view==="prices")render();
  }while(manual.status.refreshing);
 }catch(error){
  manual.status={refreshing:false};
  manual.error=error.message+"。可重新刷新查看。";
 }finally{
  manual.pending=false;
  if(state.view==="prices")render();
  await load();
 }
}

function prices(d) {
 const rows=list(d.prices), companies=rows.map(r=>r.company);
 const companyRows=rows.filter(r=>!panels.vendor||r.company===panels.vendor);
 const query=panels.search.trim().toLowerCase();
 const filtered=companyRows.filter(r=>(!panels.family||modelFamily(r)===panels.family)&&r.model.toLowerCase().includes(query));
 const page=listPage("price-catalog",JSON.stringify([d.date,panels.vendor,panels.family,query]),filtered,"模型目录");
 const active=page.rows.find(p=>p.model===panels.priceModel)||page.rows[0];
 if(active)panels.priceModel=active.model;
 const manual=manualPriceRefresh;
 if(!manual.pending&&manual.status?.attempted&&d.priceStatus?.attempted>=manual.status.attempted)manual.status=null;
 const status=manual.pending?manual.status:(d.priceStatus?.refreshing?d.priceStatus:manual.status||d.priceStatus||{});
 const busy=manual.pending||status.refreshing;
 const retry=manual.error||list(status.failedSources).length||status.state==="failed";
 const toolbar=`<div class="price-tools"><select id="price-company" aria-label="价格公司">${options(companies,panels.vendor,"全部厂商")}</select>
  <select id="price-family" aria-label="模型系列">${options(companyRows.map(modelFamily),panels.family,"全部系列")}</select>
  <input type="search" id="price-search" placeholder="搜索模型" aria-label="搜索模型" value="${esc(panels.search)}">
  ${btn(busy?"正在核价…":retry?"重新刷新价格":"刷新官方价格",`data-action="refresh-prices" ${busy?"disabled":""}`,"tiny")}</div>`;
 const top=toolbar+refreshNotice(status);
 if(!active)return `<div class="stack pricing-page">${top}<div class="panel empty">没有匹配的模型。</div></div>`;
 const buttons=page.rows.map(p=>`<button type="button" data-price="${esc(p.model)}" class="price-row" aria-pressed="${p===active}">${vendorLogo(p.company)}
  <span class="price-row-name"><b>${esc(p.model)}</b><small>${esc(p.company)} · ${esc(modelFamily(p))}</small></span>
  <span class="price-row-status">${p.applicable?"可计价":p.evidenceState==="prelaunch"?"尚未发布":"待核价"}</span></button>`).join("");
 const choices=page.rows.map(p=>`<option value="${esc(p.model)}" ${p===active?"selected":""}>${esc(p.model)}</option>`).join("");
 return `<div class="stack pricing-page">${top}<div class="price-layout"><section class="panel price-list" aria-label="模型目录">
   <div class="price-list-head"><h2>模型目录</h2><span>${filtered.length}个模型</span></div>
   <div class="price-options">${buttons}</div>
   <label class="price-picker" for="price-model">${vendorLogo(active.company)}<select id="price-model" aria-label="选择本页模型">${choices}</select></label>
   ${page.footer}</section>
   <div class="estimate-stack">${priceDetail(active,d.date)}${active.applicable?estimatePanel(active,d.date):""}</div></div></div>`;
}
