"use strict";
const StudioInsights = (() => {
  const themes = [
    {name:"绛红",bg:"#111315",panel:"#191c1f",accent:"#9f2942"},
    {name:"松石",bg:"#101816",panel:"#1b2420",accent:"#478872"},
    {name:"岩紫",bg:"#19171d",panel:"#252229",accent:"#806994"},
    {name:"纸白",bg:"#eeebe6",panel:"#fbf9f5",accent:"#97384b"}
  ];
  const validColor = s => typeof s === "string" && /^#[0-9a-f]{6}$/i.test(s);
  const settings = () => ({
    bg:validColor(prefs.themeBg)?prefs.themeBg:themes[0].bg,
    panel:validColor(prefs.themePanel)?prefs.themePanel:themes[0].panel,
    accent:validColor(prefs.themeAccent)?prefs.themeAccent:themes[0].accent,
    habitsEnabled:prefs.habitsEnabled !== false, reduceMotion:prefs.reduceMotion === true,
    scanMinutes:prefs.scanMinutes === 1?1:3
  });
  const media=matchMedia("(prefers-reduced-motion: reduce)");
  const channels=c=>[1,3,5].map(i=>parseInt(c.slice(i,i+2),16));
  function mix(c,target,t) {
    const second=channels(target);
    return "#"+channels(c).map((v,i)=>Math.round(v+(second[i]-v)*t).toString(16).padStart(2,"0")).join("");
  }
  function luminance(c) {
    return channels(c).reduce((sum,v,i)=>{
      const n=v/255;
      return sum+[.2126,.7152,.0722][i]*(n<=.04045?n/12.92:((n+.055)/1.055)**2.4);
    },0);
  }
  function contrast(a,b) {
    const x=luminance(a),y=luminance(b);
    return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);
  }
  const ink=c=>contrast(c,"#f5f3f0")>=contrast(c,"#111214")?"#f5f3f0":"#111214";
  function legible(c,on,minimum=4.5){
    let a=c,target=ink(on);
    for(let i=1;contrast(a,on)<minimum&&i<=10;i++) a=mix(c,target,i/10);
    return a;
  }
  function palette(s,boosted){
    const lightBase=luminance(s.bg)>.28,lightPanel=luminance(s.panel)>.28;
    const deep=mix(s.accent,"#09090d",.78);
    const bg=boosted?mix(s.bg,deep,lightBase ? .13 : .49):s.bg;
    const panel=boosted?mix(s.panel,deep,lightPanel ? .09 : .31):s.panel;
    const text=ink(panel),active=legible(s.accent,panel);
    return {"studio-bg":bg,"studio-panel":panel,"studio-accent":s.accent,"studio-accent-text":active,
      bg,panel,accent:s.accent,red:s.accent,coral:s.accent,"accent-visible":active,
      "accent-ink":ink(s.accent),text,ink:text,muted:legible(mix(panel,text,.59),panel),
      line:mix(panel,text,.16),soft:mix(panel,text,.06),dim:legible(mix(panel,text,.5),panel),
      "brand-dot":legible(s.accent,bg,3.15),
      "bg-ink":ink(bg),"bg-muted":legible(mix(bg,ink(bg),.56),bg),tint:mix(panel,s.accent,.17)};
  }
  let previewTheme=null,paintedWeeklyOnly=false;
  function desktopTheme(){
    const {bg,panel,accent}=previewTheme||settings();
    return {bg,panel,accent};
  }
  function apply(){
    const s=settings(),root=document.documentElement;
    const vars=palette(s,root.classList.contains("studio-active"));
    for(const [name,value] of Object.entries(vars)) root.style.setProperty("--"+name,value);
    root.style.colorScheme=luminance(vars.bg)>.28?"light":"dark";
    window.chrome?.webview?.postMessage?.(`caption:${vars.bg}:${vars["bg-ink"]}`);
    root.dataset.reducedMotion=String(s.reduceMotion||media.matches);
    root.dataset.motion=root.dataset.reducedMotion==="true"?"off":"on";
    // The preferences and quota requests can complete in either order.
    if(quotaData&&paintedWeeklyOnly!==(prefs.codexWeeklyOnly===true))paintQuota(true);
    window.dispatchEvent(new CustomEvent("studio-preferences",{detail:s}));
    window.InfiniteDesktop?.update();
  }
  media.addEventListener("change",apply);
  const numberFmt=new Intl.NumberFormat("zh-CN",{maximumFractionDigits:3});
  const fmtCount=n=>numberFmt.format(n);
  const clocks=[false,true].map(seconds=>new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",...(seconds?{second:"2-digit"}:{}),hourCycle:"h23"}));
  const displayTime=(ts,seconds=false)=>clocks[seconds?1:0].format(ts*1000);
  let quotaData=null,quotaRequest=null,quotaRead=0,quotaWrite=0,quotaIssue="",quotaExpiry;
  let detailProvider="",modePreview=false;
  const windowPeriod=row=>String(row.window).split(" · ").pop();
  const weeklyPeriod=/^(7天|每周|周|一周)(额度|限额)?$/;
  const fiveHourPeriod=/^(5|五)小时(额度|限额)?$/;
  function windowExpiry(row){
    if(row.resetAt!=null)return row.resetAt;
    // Bound undated snapshots by one window, without inventing a reset.
    if(row.origin==="ag-app"||row.origin==="ag-image"||row.origin==="codex-app")
      return row.observedAt+(windowPeriod(row)==="5小时额度"?18000:604800);
    if(row.provider==="Codex"&&row.origin==="local"&&windowPeriod(row)==="5小时额度")
      return row.observedAt+18000;
    return Infinity;
  }
  function visibleWindow(row,now){
    if(row.origin==="codex-app"&&row.resetAt==null&&windowExpiry(row)<=now)return false;
    if(row.origin==="ag-app"||row.origin==="ag-image")return windowExpiry(row)>now;
    if(row.provider!=="Codex")return true;
    const period=windowPeriod(row);
    if(prefs.codexWeeklyOnly===true)return weeklyPeriod.test(period);
    // Keep historical snapshots in the ledger. Never resurface a stale
    // short window simply because a new plan stopped reporting it.
    return !(period==="5小时额度"&&row.origin==="local"&&windowExpiry(row)<=now);
  }
  function desktopTools(){
    return [...new Set(quotaData?.providers||["Codex","Claude Code","Antigravity","TRAE CN"])];
  }
  // Rank by reported balance for the same provider only. Never sort
  // percentages against currencies or tokens, and never compare estimates.
  function lowestFirst(rows) {
    return rows.filter(r=>r.unit==="%").sort((a,b)=>a.remaining-b.remaining);
  }
  function sortedProviders(data) {
    const now=Date.now()/1000;
    const expired=r=>r.resetAt!=null&&r.resetAt<=now;
    function byReset(a,b){return Number(expired(a))-Number(expired(b))||(a.resetAt>now?a.resetAt:Infinity)-(b.resetAt>now?b.resetAt:Infinity)||b.observedAt-a.observedAt;}
    return data.providers.map(name=>({name,rows:data.windows.filter(r=>r.provider===name&&visibleWindow(r,now)).sort(byReset)}))
      .sort((a,b)=>{if(!a.rows.length||!b.rows.length)return b.rows.length-a.rows.length;return byReset(a.rows[0],b.rows[0]);});
  }
  function until(reset) {
    if(reset==null)return "重置时间未知";
    const minutes=Math.ceil((reset*1000-Date.now())/60000);
    if(minutes<=0)return "已到重置时间，等待新记录";
    const days=Math.floor(minutes/1440),h=Math.floor(minutes%1440/60),m=minutes%60;
    const text=days?days+"天"+(h?h+"小时":""):(h?h+"小时":"")+(m?m+"分":"");
    return text+"后重置";
  }
  function resetText(row,compact=false){
    if(row.resetAt==null){
      if(row.origin==="ag-app"||row.origin==="ag-image")return "未显示重置时间";
      return compact?"未知":"重置时间未知";
    }
    const seconds=row.resetAt-Date.now()/1000;
    if(seconds<=0)return compact?"已到重置时间":until(row.resetAt);
    return (row.resetEstimated?"约":"")+(compact?QuotaPace.duration(seconds):until(row.resetAt));
  }
  function quotaOrigin(row,compact=false){
    switch(row?.origin){
      case "manual":return compact?"手动":"手动记录";
      case "agy":return compact?"CLI":"Antigravity CLI";
      case "codex-app":return compact?"桌面":"Codex桌面端";
      case "ag-app":return compact?"桌面":"Antigravity桌面端";
      case "ag-image":return compact?"截图":"导入截图";
      default:return compact?"快照":"本地日志";
    }
  }
  const localIcons={"Codex":"codex.png","Claude Code":"claude.png","Antigravity":"antigravity.png","TRAE CN":"trae.png","TRAE":"trae.png","Cursor":"cursor.png","Gemini":"gemini-desktop.png","ChatGPT":"chatgpt-desktop.png","Kimi":"kimi-desktop.png","GitHub Copilot CLI":"github-copilot.svg"};
  function identity(name) {
    const file=Object.hasOwn(localIcons,name)&&localIcons[name];
    return `<span class="si-identity">${file?`<img width="26" height="26" src="/assets/${file}" alt="">`:'<span class="si-custom-icon" aria-hidden="true">◇</span>'}<b>${esc(name)}</b></span>`;
  }
  function remaining(row){
    if(!row)return "未知";
    if(row.resetAt!=null && row.resetAt<=Date.now()/1000) return "待同步";
    return fmtCount(row.remaining)+(row.unit==="%"?"%":" "+row.unit);
  }
  function meter(row){
    if(!row||row.unit!=="%"||remaining(row)==="待同步")return "";
    return `<span class="si-meter"><i style="width:${Math.max(0,Math.min(100,row.remaining))}%"></i></span>`;
  }
  function sharedSnapshot(row){
    return ["ag-app","ag-image","agy","codex-app"].includes(row.origin);
  }
  function staleCodex(row,now=Date.now()/1000){
    return row.provider==="Codex"&&["codex-app","local"].includes(row.origin)&&now-row.observedAt>900;
  }
  function syncTime(observed,now){
    const day=seconds=>Math.floor((seconds+8*3600)/86400);
    const stamp=displayTime(observed);
    return day(observed)===day(now)?stamp.slice(-5):stamp;
  }
  function freshness(row) {
    const old=Date.now()/1000-row.observedAt>900;
    const expired=row.resetAt!=null&&row.resetAt<=Date.now()/1000;
    const actual=boostOn()&&!sharedSnapshot(row)&&row.unit==="%"?(expired?"上期快照":"快照")+fmtCount(row.remaining)+"%":"";
    const origin=quotaOrigin(row);
    return [actual,origin,displayTime(row.observedAt,true),old?"较早快照":""].filter(Boolean).join(" · ");
  }
  const boostOn=()=>Boolean(window.InfiniteBoost?.active);
  // Keep both windows on the same subscription. Never borrow a fresh
  // percentage from another tool or present an expired snapshot as 0%.
  function desktopQuota(selection="auto",cycle="auto"){
    const now=Date.now()/1000, tools=quotaData?sortedProviders(quotaData):[];
    const valid=r=>r.unit==="%"&&Number.isFinite(r.remaining)&&r.observedAt<=now+5&&
      (r.resetAt==null||r.resetAt>now);
    const chosen=selection==="auto"?tools.find(p=>p.rows.some(valid)):tools.find(p=>p.name===selection);
    const clean=x=>String(x||"").replace(/[\u0000-\u001f\u007f]/g,"").slice(0,40);
    const sourceName=clean(chosen?.name||(selection==="auto"?"Codex":selection));
    const rows=(chosen||tools.find(p=>p.name===sourceName))?.rows.filter(r=>r.unit==="%"&&r.observedAt<=now+5)||[];
    const fixed=cycle==="week"?weeklyPeriod:cycle==="five"?fiveHourPeriod:null;
    // Manual readings can name the pool in the window label only.
    const pool=r=>r.sharedGroup||String(r.window).split(" · ").slice(0,-1).join(" · ");
    let poolRows=rows,group="";
    if(sourceName==="Antigravity"){
      const boostApi=typeof InfiniteBoost!=="undefined"?InfiniteBoost:window.InfiniteBoost;
      const agModels=(boostApi?.desktopModels?.()||[]).filter(m=>m.source==="Antigravity");
      if(agModels.length){
        group=agModels.every(m=>/^gemini/i.test(m.model))?"Gemini"
          :agModels.every(m=>/^(?:claude|gpt)/i.test(m.model))?"Claude与GPT":"";
        const scoped=group?rows.filter(r=>(fixed?pool(r):r.sharedGroup)===group):[];
        if(scoped.some(valid)||(fixed&&group&&rows.some(pool)))poolRows=scoped;
      }
    }
    const live=lowestFirst(poolRows.filter(valid));
    let ordered;
    if(fixed){
      // Select before truncation: a requested week may rank behind several
      // smaller balances. Keep the second line within this same model pool.
      const selected=live.find(r=>fixed.test(windowPeriod(r)));
      const anchor=selected||live[0];
      const alternate=cycle==="week"?fiveHourPeriod:weeklyPeriod;
      if(anchor)group=pool(anchor);
      const rest=live.filter(r=>!fixed.test(windowPeriod(r))&&pool(r)===group);
      const other=rest.find(r=>alternate.test(windowPeriod(r)))||rest[0];
      ordered=other?[selected,other]:[selected];
    }else ordered=[...live,...poolRows.filter(r=>!valid(r))];
    const windows=ordered.slice(0,2).map(row=>{
      if(!row)return {period:cycle==="week"?"7天":"5小时",value:"—",reset:"",
        sharedGroup:clean(group),missing:true,stale:false};
      const active=valid(row);
      const reading=active&&boostOn()&&!sharedSnapshot(row)?QuotaPace.percent(row,now):null;
      const estimated=reading&&reading.basis!=="snapshot";
      const value=active?(estimated?"≈":"")+(reading?.value??row.remaining).toFixed(2)+"%":"—";
      const reset=active&&row.resetAt!=null?resetText(row):"";
      const period=clean(row.window).replace(/额度$/,"")||"订阅";
      const stale=active&&staleCodex(row,now);
      return {period,value,reset,sharedGroup:clean(row.sharedGroup),stale,
        syncTime:stale?syncTime(row.observedAt,now):"",
        aged:!!quotaIssue||!Number.isFinite(row.observedAt)||now-row.observedAt>900};
    });
    const row=fixed?ordered[0]:live[0]||rows[0],old=row&&now-row.observedAt>900;
    const origin=quotaOrigin(row,true);
    const stamp=row?origin+" "+displayTime(row.observedAt)+(old?" · 较早":""):"";
    const provider=clean(sourceName+(windows.length?" · "+windows[0].period:"")+(old?" · 旧快照":""));
    return {sourceName,windows,quota:windows[0]?.value||"—",provider:provider||"额度快照",
      freshness:quotaIssue?"读取失败 · "+(stamp||"请刷新"):stamp||"暂无额度快照"};
  }
  function quotaHeadline(row,mini=false){
    const raw=remaining(row),stale=staleCodex(row),percent=boostOn()&&!sharedSnapshot(row)&&!stale&&row.unit==="%"&&raw!=="待同步";
    const tag=mini?"b":"strong";
    const label=stale?" · 上次记录":percent?'<span data-quota-kind> · 快照剩余</span>':mini?"":" · 快照剩余";
    return `<span class="si-line"><span>${esc(row.window)}${label}</span><${tag}${percent?' data-quota-value':''}>${esc(raw)}</${tag}></span>`;
  }
  let previousPercents=new Map();
  function paintPercent(container,row,now,current){
    const value=container.querySelector("[data-quota-value]");
    if(!value)return;
    const reading=QuotaPace.percent(row,now);
    if(!reading)return;
    const {basis}=reading;
    const key=JSON.stringify([row.provider,row.window,row.origin,row.resetAt]);
    const prior=previousPercents.get(key),text=reading.value.toFixed(2)+"%";
    current.set(key,text);
    const changedBasis=value.dataset.basis!==basis;
    if(changedBasis){
      value.dataset.basis=basis;
      const kind=container.querySelector("[data-quota-kind]");
      kind.textContent=basis==="snapshot"?" · 快照剩余":basis==="rate"?" · 估算剩余":" · 粗估剩余";
      kind.title=basis==="snapshot"?"来源记录的剩余额度":basis==="rate"?
        "按此窗口近期消耗速度和同一工具有新增用量的秒数估算":
        "暂无可用速率。同一工具有新增用量的每秒粗估消耗0.01个百分点，累计最多0.25个百分点。";
    }
    if(!changedBasis&&value.dataset.reading===text)return;
    value.dataset.reading=text;
    const bar=container.querySelector(".si-meter i");
    if(bar)bar.style.width=text;
    // Roll only the changed digits, aligned from the decimal point. The old
    // glyph is decorative so assistive tools read just the new percentage.
    const animate=prior&&prior!==text&&!document.hidden&&document.documentElement.dataset.motion==="on"&&
      !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    value.innerHTML=(basis==="snapshot"?"":"≈")+[...text].map((digit,i)=>{
      if(!/\d/.test(digit))return digit;
      const from=animate?prior[prior.length-text.length+i]:null;
      const change=from&&from!==digit?`<span data-from="${from}">${digit}</span>`:digit;
      return `<span class="si-quota-digit">${change}</span>`;
    }).join("");
  }
  function finishRoll(e){
    if(e.animationName==="si-quota-roll")e.target.removeAttribute("data-from");
  }
  document.addEventListener("animationend",finishRoll);
  document.addEventListener("animationcancel",finishRoll);
  function forecast(row){
    if(sharedSnapshot(row)||staleCodex(row))return `<small>${esc(resetText(row))}</small>`;
    return `<span class="si-forecast" data-forecast="${quotaData.windows.indexOf(row)}">
      <span><small>预计还能用</small><b data-eta>正在积累样本</b></span>
      <span><small>距重置</small><b data-reset>—</b></span>
      <small class="si-basis" data-basis></small></span>`;
  }
  function tickForecast(){
    const nodes=document.querySelectorAll("[data-forecast]");
    if(!quotaData||!nodes.length||!boostOn())return;
    const now=Date.now()/1000,estimates=quotaData.windows.map(row=>QuotaPace.estimate(row,now));
    const first=new Map(),windowCounts=new Map();
    quotaData.windows.forEach((row,i)=>{
      if(!visibleWindow(row,now)||sharedSnapshot(row)||staleCodex(row,now))return;
      windowCounts.set(row.provider,(windowCounts.get(row.provider)||0)+1);
      if(estimates[i].idle) return;
      const secs=estimates[i].seconds;
      if(secs===null||(row.resetAt && now+secs>=row.resetAt))return;
      if(!first.has(row.provider)||secs<estimates[first.get(row.provider)].seconds)first.set(row.provider,i);
    });
    const current=new Map();
    for(const node of nodes){
      const index=Number(node.dataset.forecast),row=quotaData.windows[index],estimate=estimates[index];
      if(!row)continue;
      paintPercent(node.parentElement,row,now,current);
      const soon=windowCounts.get(row.provider)>1 && first.get(row.provider)===index;
      const reset=resetText(row,true);
      const note=(soon?"预计最先用完 · ":"")+estimate.note;
      node.classList.toggle("si-limiting",soon);
      for(const [key,value] of [["eta",estimate.label],["reset",reset],["basis",note]]){
        const el=node.querySelector("[data-"+key+"]");
        if(el.textContent!==value)el.textContent=value;
      }
    }
    previousPercents=current;
  }
  function quotaMini(data){
    const rows=sortedProviders(data).slice(0,3).map(({name,rows})=>{
      const now=Date.now()/1000;
      const valid=rows.filter(r=>r.observedAt<=now+5&&(r.resetAt==null||r.resetAt>now));
      const row=lowestFirst(valid)[0]||valid[0]||rows[0];
      if(!row&&name==="Antigravity"&&data.antigravity){
        const today=data.antigravity.today;
        const text=today?.tokens?"今日已记录"+shortValue(today.tokens)+"Token · 查看额度来源":"查看额度来源或手动记录";
        return `<button type="button" class="si-summary" data-si-provider="Antigravity"><span class="si-line">${identity(name)}<b class="si-value">未同步</b></span><small>${esc(text)} ↗</small></button>`;
      }
      if(boostOn() && row){
        const windows=[row,...rows.filter(r=>r!==row)].slice(0,3).map(w=>`<span class="si-mini-window">${quotaHeadline(w,true)}${meter(w)}${forecast(w)}<small>${esc(freshness(w))}</small></span>`).join("");
        return `<button type="button" class="si-summary" data-si-provider="${esc(name)}">${identity(name)}${windows}${rows.length>3?`<small>查看全部${rows.length}个窗口 ↗</small>`:""}</button>`;
      }
      const prefix=row&&staleCodex(row)&&remaining(row)!=="待同步"?"上次记录 ":"";
      return `<button type="button" class="si-summary" data-si-provider="${esc(name)}"><span class="si-line">${identity(name)}<b class="si-value">${prefix}${esc(remaining(row))}</b></span>${meter(row)}<small>${row?esc(row.window+" · "+resetText(row)):"缺少可读额度快照"}</small>${row?`<small>${esc(freshness(row))}</small>`:""}</button>`;
    }).join("");
    return `<header class="panel-header"><h2>订阅额度</h2><button class="link-btn" type="button" data-si-nav="quotas">查看全部 ↗</button></header><div role="status" class="si-quota-status" data-si-status></div>${rows}`;
  }
  function quotaWindow(row){
    const reset=row.resetAt&&!row.resetEstimated ? `<time>${esc(displayTime(row.resetAt))}</time>` : "";
    const remove=row.origin==="manual" ? `<button type="button" class="link-btn si-remove" data-si-remove="${esc(row.provider)}" data-si-label="${esc(row.window)}">移除手动记录</button>` : "";
    const estimate=boostOn()&&!sharedSnapshot(row)&&!staleCodex(row)?forecast(row):"";
    return `<section class="si-window">${quotaHeadline(row)}${meter(row)}${estimate}<p>${esc(resetText(row))}${reset}</p><small>${esc(freshness(row))}</small>${remove}</section>`;
  }
  let queryingAg=false;
  function agDetails(info,rows){
    const usage=info.today;
    const amountLabel=partial(usage)?"已计价小计":"API折算";
    const totals=usage?.tokens?`<div class="si-line"><span>今日已记录</span><b>${esc(fmt(usage.tokens))}Token</b></div>
        <div class="si-line"><span>${amountLabel}</span><b>${esc(amount(usage))}</b></div>`:"";
    const canImport=typeof window.InfiniteDesktop?.importQuota==="function";
    const open="在Antigravity模型菜单中打开“查看用量”，停留片刻以同步额度。";
    const messages={
      "live":"已从“查看用量”同步。组内模型共享额度。",
      "cached":"显示上次的额度快照。"+open,
      "not-open":open,
      "unavailable":"未检测到Antigravity桌面端。启动后打开“查看用量”即可同步。",
      "unreadable":"暂时读不到“查看用量”。"+(canImport?"可导入额度截图并核对。":"可按页面显示的余额手动补录。")
    };
    const hasCli=rows.some(row=>row.origin==="agy");
    const state=!rows.length&&["cached","live"].includes(info.app?.state)?"not-open":info.app?.state;
    const status=hasCli?"当前显示CLI账号的额度。"+open:
      Object.hasOwn(messages,state)?messages[state]:
      "本地日志仅记录用量。可在Antigravity模型菜单中打开“查看用量”核对余额。";
    return `<section class="si-window si-ag">
      ${!rows.length?"<strong>订阅额度未同步</strong>":""}
      ${totals}
      <p>${esc(status)}</p>
      ${info.cli?`<p>CLI查询会联网，账号可能与桌面端不同。结果仅保留到本次退出。</p>`:""}
      <div class="si-ag-actions">
        ${canImport?'<button type="button" class="tiny" data-si-import-ag>导入额度截图</button>':""}
        ${info.cli?`<button type="button" class="tiny" data-si-query-ag ${queryingAg?"disabled":""}>${queryingAg?"查询中…":"查询CLI额度"}</button>`:""}
        <button type="button" class="link-btn" data-si-enter-ag>手动记录额度<span aria-hidden="true"> ›</span></button>
      </div>
    </section>`;
  }
  async function agImageRequest(url,body){
    const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-Infinite-Token":"1"},body,
      signal:AbortSignal.timeout(15000)});
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||"无法读取额度，请重新选择截图。");
    return data;
  }
  // Hold OCR input only while this modal is open. The preview request never
  // writes a snapshot, and the rendered summary contains only parsed fields.
  async function confirmAgImage(text,observedAt){
    const dialog=document.getElementById("si-ag-import");
    if(dialog.open||dialog.onclose)return;
    const readings=document.getElementById("si-ag-readings"),status=document.getElementById("si-ag-response");
    const save=document.getElementById("si-ag-save"),cancel=document.getElementById("si-ag-cancel");
    let saving=false;
    let body=JSON.stringify({text,observedAt});
    readings.replaceChildren();
    status.textContent="正在核对额度…";
    save.disabled=true;
    cancel.disabled=false;
    dialog.oncancel=e=>{if(saving)e.preventDefault();};
    dialog.onclose=()=>{
      body=null;
      readings.replaceChildren();
      status.textContent="";
      cancel.onclick=save.onclick=dialog.oncancel=dialog.onclose=null;
      document.querySelector("[data-si-import-ag]")?.focus({preventScroll:true});
    };
    cancel.onclick=()=>{if(!saving)dialog.close();};
    dialog.showModal();
    try{
      const {rows}=await agImageRequest("/api/quotas/image/preview",body);
      if(!body||!dialog.open)return;
      if(!Number.isFinite(observedAt)||!Array.isArray(rows)||rows.length<2||rows.length>4||rows.length%2!==0||
         !rows.every(r=>r?.provider==="Antigravity"&&r.origin==="ag-image"&&r.unit==="%"&&
           Number.isFinite(r.remaining)&&r.remaining>=0&&r.remaining<=100)){
        throw new Error("未能识别完整的模型组额度，请重新截取“查看用量”面板。");
      }
      readings.innerHTML=`<small>截图时间 · 北京时间 ${esc(displayTime(observedAt,true))}</small>`+
        rows.map(row=>`<section class="si-window"><div class="si-line"><span>${esc(row.window)}</span>
          <strong>剩余 ${fmtCount(row.remaining)}%</strong></div>${meter(row)}
          <small>${esc(resetText(row))}</small></section>`).join("");
      status.textContent="";
      save.disabled=false;
    }catch(error){
      if(body&&dialog.open)status.textContent=error.message;
      return;
    }
    save.onclick=async()=>{
      if(saving||!body||!dialog.open)return;
      saving=cancel.disabled=save.disabled=true;
      status.textContent="正在保存额度快照…";
      try{
        const data=await agImageRequest("/api/quotas/image",body);
        quotaWrite+=1;
        acceptQuota(data);
        dialog.close();
        toast("已导入Antigravity额度快照");
      }catch(error){
        status.textContent=error.message;
        saving=cancel.disabled=false;
      }
    };
  }
  function enterAgQuota(){
    const form=document.querySelector("[data-si-form]");
    if(!form)return;
    const fields=form.elements;
    form.closest("details").open=true;
    if(!fields.provider.value&&!fields.window.value&&!fields.remaining.value&&!fields.reset.value){
      fields.provider.value="Antigravity";
      fields.window.value="Gemini · 7天额度";
      fields.unit.value="%";
    }
    const focus=fields.provider.value==="Antigravity"?fields.remaining:fields.provider;
    focus.focus({preventScroll:true});
    form.scrollIntoView({block:"center"});
  }
  function quotaDetails(data){
    const providers=listPage("subscriptions","providers",sortedProviders(data),"订阅来源");
    const cards=providers.rows.map(({name,rows},index)=>{
      const windows=listPage("quota-windows-"+index,name,rows,"额度窗口");
      const diagnostic=name==="Antigravity"&&data.antigravity?agDetails(data.antigravity,rows):
        name==="Codex"&&(!rows.length||rows.some(r=>staleCodex(r)))?
          '<div class="si-window"><small>等待新的额度记录。可在Codex桌面端左下角展开用量，悬停在周限额上。读到后会自动同步。</small></div>':"";
      const body=windows.rows.map(quotaWindow).join("")+diagnostic || '<div class="si-window"><strong>余额未知</strong><p>暂未读到此来源的订阅余额及重置记录。</p></div>';
      const weekly=name==="Codex"?`<label class="si-weekly"><input type="checkbox" data-si-weekly aria-label="Codex仅看周额度" ${prefs.codexWeeklyOnly===true?"checked":""}>仅看周额度</label>`:"";
      return `<article class="panel si-provider ${detailProvider===name?"si-chosen":""}"><header class="si-provider-head"><h2>${identity(name)}</h2>${weekly}</header>${body}${windows.footer}</article>`;
    });
    return cards.join("")+providers.footer;
  }
  function manualForm() {
    return `<details class="panel si-manual"><summary>手动记录其他订阅额度</summary><form data-si-form><label>订阅或工具<input name="provider" list="si-provider-options" required maxlength="60" placeholder="如 Gemini"></label><datalist id="si-provider-options"></datalist><label>额度窗口<input name="window" required maxlength="60" placeholder="如 每月积分"></label><label>剩余额度<input name="remaining" type="number" required min="0" step="any"></label><label>单位<select name="unit">${["%","积分","次","Token","USD"].map(v=>`<option>${v}</option>`).join("")}</select></label><label>下次重置（本机时间，可留空）<input name="reset" type="datetime-local"></label><button class="si-primary" type="submit">保存快照</button><output role="status"></output></form></details>`;
  }
  function paintQuotaStatus(){
    const refreshing=Boolean(quotaRequest?.force);
    for(const el of document.querySelectorAll("[data-si-status]")){
      const checked=quotaData?.checked;
      const message=refreshing?"正在刷新快照…":quotaIssue?quotaIssue+(quotaData?.windows.length?" 已保留已有快照。":""):
        checked&&!el.closest("[data-si-mini]")?"日志检查 "+displayTime(checked,true):"";
      if(el.textContent!==message)el.textContent=message;
      el.classList.toggle("si-quota-issue",Boolean(quotaIssue)&&!refreshing);
    }
    for(const button of document.querySelectorAll("[data-si-refresh]")){
      button.disabled=refreshing;
      const text=refreshing?"刷新中…":"刷新快照";
      if(button.textContent!==text)button.textContent=text;
    }
  }
  function paintQuota(pageChanged=false){
    if(window.InfiniteDesktop?.hidden)return;
    const mini=document.querySelector("[data-si-mini]"),grid=document.querySelector("[data-si-grid]");
    if(!quotaData){
      if(quotaIssue){
        if(mini)mini.innerHTML='<span class="si-message" role="status">读取订阅额度失败。</span> <button type="button" data-si-retry>重试</button>';
        if(grid)grid.textContent="";
      }
      paintQuotaStatus();
      return;
    }
    const active=boostOn();
    paintedWeeklyOnly=prefs.codexWeeklyOnly===true;
    if(mini&&(pageChanged||mini.snapshot!==quotaData||mini.boost!==active)){mini.innerHTML=quotaMini(quotaData);mini.snapshot=quotaData;mini.boost=active;}
    if(grid&&(pageChanged||grid.snapshot!==quotaData||grid.boost!==active)){grid.innerHTML=quotaDetails(quotaData);grid.snapshot=quotaData;grid.boost=active;const options=document.getElementById("si-provider-options");
      if(options)options.innerHTML=quotaData.providers.map(s=>`<option value="${esc(s)}"></option>`).join("");}
    paintQuotaStatus();
    tickForecast();
  }
  window.addEventListener("boost-sample",e=>{
    if(!boostOn())previousPercents.clear();
    QuotaPace.observe(e.detail,boostOn());
    if(!document.hidden&&document.querySelector("[data-si-mini],[data-si-grid]"))paintQuota();
  });
  function scheduleQuotaExpiry(){
    clearTimeout(quotaExpiry);
    const now=Date.now(),next=quotaData.windows.reduce((soonest,row)=>{
      const reset=windowExpiry(row)*1000;
      const staleAt=(row.observedAt+900)*1000;
      if(row.provider==="Codex"&&staleAt>now)soonest=Math.min(soonest,staleAt);
      return reset>now?Math.min(soonest,reset):soonest;
    },Infinity);
    if(Number.isFinite(next))quotaExpiry=setTimeout(()=>{
      paintQuota(true);
      scheduleQuotaExpiry();
    },Math.min(2147483647,next-now+25));
  }
  function acceptQuota(data){
    quotaData=data;quotaRead=Date.now();quotaIssue=data.warning||"";
    scheduleQuotaExpiry();
    paintQuota();
    window.InfiniteDesktop?.update();
  }
  async function loadQuota(force=false,poll=false) {
    paintQuota();
    if(quotaRequest&&(!force||quotaRequest.force))return;
    if(!force&&!poll&&quotaData&&Date.now()-quotaRead<30000)return;
    // A click supersedes a background read, but neither may undo a manual edit.
    const request=quotaRequest={force,write:quotaWrite};
    paintQuotaStatus();
    try{
      const data=await get(force?"/api/quotas?refresh=1":"/api/quotas");
      if(quotaRequest===request&&quotaWrite===request.write)acceptQuota(data);
    }catch{
      if(quotaRequest===request&&quotaWrite===request.write)quotaIssue="刷新额度失败。";
    }finally{
      if(quotaRequest===request){quotaRequest=null;paintQuota();}
    }
  }
  function loadHabits(el) { HabitReport.mount(el, settings().habitsEnabled); }
  const colorFields={
    themeBg:{label:"页面底色",role:"bg"},
    themePanel:{label:"卡片底色",role:"panel"},
    themeAccent:{label:"强调色",role:"accent"}
  };
  let editedField="";
  function previewStyles(s){
    return Object.entries(palette(s,modePreview)).map(([name,value])=>"--"+name+":"+value).join(";");
  }
  function previewMarkup(s){
    return `<section class="panel panel-inner theme-preview"><div class="panel-header"><h2>配色预览</h2>
      <div class="preview-modes" role="group" aria-label="预览模式"><button type="button" data-preview-mode="daily" aria-pressed="${!modePreview}">日常</button><button type="button" data-preview-mode="boost" aria-pressed="${modePreview}">Boost</button></div></div>
      <div class="theme-sample" data-mode="${modePreview?"boost":"daily"}" data-highlight="${editedField}" style="${previewStyles(s)}">
      <div class="sample-rail" aria-hidden="true"><img src="/assets/brand.svg" alt=""><i></i><i></i><i></i></div>
      <div class="sample-content"><div class="sample-heading"><b>用量总览</b><small>示例数据</small></div>
      <div class="sample-card"><small>当日Token</small><strong>128,460</strong>
      <svg aria-hidden="true" viewBox="0 0 240 28" preserveAspectRatio="none"><path d="${smoothChartPath([[1,25],[22,21],[46,22],[66,15],[88,18],[111,11],[136,13],[157,7],[180,11],[207,3],[228,6],[239,1]])}" vector-effect="non-scaling-stroke"/></svg>
      </div></div></div></section>`;
  }
  function paintPreview(s){
    const sample=document.querySelector(".theme-sample");
    if(!sample)return;
    sample.style.cssText=previewStyles(s);
    sample.dataset.mode=modePreview?"boost":"daily";
    sample.dataset.highlight=editedField;
    for(const button of document.querySelectorAll("[data-preview-mode]")){
      button.setAttribute("aria-pressed",String(button.dataset.previewMode===sample.dataset.mode));
    }
  }
  function updateColors(s){
    for(const input of document.querySelectorAll("[data-si-color]")){
      const color=s[colorFields[input.dataset.siColor].role];
      if(input.value!==color)input.value=color;
      input.closest("label").querySelector("small").textContent=color.toUpperCase();
    }
    for(const button of document.querySelectorAll("[data-si-theme]")){
      const theme=themes[Number(button.dataset.siTheme)];
      button.setAttribute("aria-pressed",String(["bg","panel","accent"].every(key=>s[key]===theme[key])));
    }
    paintPreview(s);
  }
  function commitColors(update){
    previewTheme=null;
    savePreference(update);
    apply();
    updateColors(settings());
  }
  function settingPage(){
    const s=settings();
    const palettes=themes.map((p,i)=>`<button data-si-theme="${i}" type="button" aria-pressed="${["bg","panel","accent"].every(k=>p[k]===s[k])}"><i style="background:${p.accent}"></i>${esc(p.name)}</button>`).join("");
    const colors=Object.entries(colorFields).map(([key,{label,role}])=>`<div class="theme-field"><label>
      <input type="color" data-si-color="${key}" aria-label="${label}" value="${s[role]}">
      <span>${label}</span><small>${s[role].toUpperCase()}</small></label>
      <button type="button" class="link-btn" data-color-reset="${key}" aria-label="还原${label}">还原</button></div>`).join("");
    const toggle=(id,name,note,on)=>`<div class="si-option"><div><b>${name}</b><p>${note}</p></div><button type="button" role="switch" aria-checked="${on}" aria-label="${name}" data-si-toggle="${id}"><i></i></button></div>`;
    return `<div class="si-settings"><section class="panel panel-inner theme-edit"><div class="panel-header"><h2>主题配色</h2><button type="button" class="link-btn" data-color-reset="all">全部恢复默认</button></div><div class="si-presets">${palettes}</div><div class="theme-fields">${colors}</div></section>${previewMarkup(s)}<section class="panel panel-inner si-preferences"><h2>使用偏好</h2>${toggle("habitsEnabled","统计使用习惯","按所选周期查看活跃时段、常用模型和个人目标。",s.habitsEnabled)}${toggle("reduceMotion","减少动态效果",media.matches?"系统已启用减少动态效果。":"让Boost边光保持静止，减少界面转场。",s.reduceMotion||media.matches)}<div class="si-option"><div><b>日常扫描间隔</b><p>Boost单独按秒汇总新增计量。</p></div><select aria-label="日常扫描间隔" data-si-scan><option value="1" ${s.scanMinutes===1?"selected":""}>1分钟</option><option value="3" ${s.scanMinutes===3?"selected":""}>3分钟</option></select></div><div class="si-option"><b>软件更新</b><button type="button" data-show-changes aria-haspopup="dialog">查看本次更新</button></div></section></div>`;
  }
  const settingSections=[
    ["settings-theme","主题配色"],["desktop-options","桌面悬浮窗"],["desktop-signals","提醒与声音"],
    ["desktop-system","停靠位置"],["desktop-startup","窗口与启动"],["settings-preferences","使用偏好"]
  ];
  let directory=null,pendingSection="";
  // Only the sections the host has actually mounted belong in the directory.
  // An ordinary browser may never receive the desktop handshake.
  function settingsNav(){
    const box=document.querySelector("[data-si-settings]");
    const desktop=box?.querySelector("#desktop-options");
    if(directory&&directory.box===box&&directory.desktop===desktop)return;
    directory?.dispose();
    directory=null;
    if(!box){
      if(typeof state!=="undefined"&&state.view!=="settings")pendingSection="";
      return;
    }
    box.querySelector(".theme-edit").id="settings-theme";
    box.querySelector(".si-preferences").id="settings-preferences";
    const sections=settingSections.filter(([id])=>box.querySelector("#"+id));
    const nav=document.createElement("nav");
    nav.className="si-directory";
    nav.setAttribute("aria-label","设置目录");
    nav.innerHTML='<span aria-hidden="true">设置目录</span>'+sections.map(([id,title])=>
      `<button type="button" class="si-jump" data-si-jump="${id}" aria-controls="${id}">${title}</button>`).join("");
    box.prepend(nav);
    const buttons=Array.from(nav.querySelectorAll("button"));
    const areas=sections.map(([id])=>box.querySelector("#"+id));
    let current=-1,frame=0,pickedAt=null,offset=0;
    function mark(index){
      if(index===current)return;
      buttons[current]?.removeAttribute("aria-current");
      areas[current]?.removeAttribute("data-si-current");
      current=index;
      buttons[index].setAttribute("aria-current","location");
      areas[index].setAttribute("data-si-current","");
    }
    function locate(){
      frame=0;
      const gap=nav.offsetHeight+8;
      if(offset!==gap){
        offset=gap;
        box.style.setProperty("--si-nav-gap",gap+"px");
      }
      // Explicit choices win when multiple final sections share a row or
      // cannot scroll any farther up. Release the choice on manual scrolling.
      if(pickedAt===window.scrollY)return;
      pickedAt=null;
      const tops=areas.map(area=>area.getBoundingClientRect().top);
      mark(sectionAt(tops,gap+Math.min(96,window.innerHeight*.16),
        window.scrollY>0&&window.scrollY+window.innerHeight>=document.documentElement.scrollHeight-1));
    }
    function schedule(){if(!frame)frame=requestAnimationFrame(locate);}
    function choose(index){
      pickedAt=window.scrollY;
      mark(index);
    }
    function jump(id){
      const index=areas.findIndex(area=>area.id===id);
      if(index<0)return;
      const area=areas[index],heading=area.querySelector("h2")||area;
      heading.tabIndex=-1;
      heading.focus({preventScroll:true});
      area.scrollIntoView({block:"start",behavior:"instant"});
      choose(index);
    }
    function identify(event){
      // Nested controls (alerts, startup) own the focus over their parent.
      const index=areas.findLastIndex(area=>area.contains(event.target));
      if(index>=0)choose(index);
      else if(event.target.closest(".theme-preview"))choose(0);
    }
    nav.addEventListener("click",e=>jump(e.target.dataset.siJump));
    nav.addEventListener("keydown",e=>{
      const i=buttons.indexOf(e.target),n=buttons.length;
      const next={ArrowLeft:(i+n-1)%n,ArrowRight:(i+1)%n,Home:0,End:n-1}[e.key];
      if(Number.isInteger(next)){e.preventDefault();buttons[next].focus({preventScroll:true});}
    });
    const resize=new ResizeObserver(schedule);
    resize.observe(box);resize.observe(nav);
    box.addEventListener("focusin",identify);
    box.addEventListener("pointerdown",identify);
    window.addEventListener("scroll",schedule,{passive:true});
    window.addEventListener("resize",schedule);
    directory={box,desktop,jump,dispose(){
      if(frame)cancelAnimationFrame(frame);
      resize.disconnect();
      box.removeEventListener("focusin",identify);
      box.removeEventListener("pointerdown",identify);
      window.removeEventListener("scroll",schedule);
      window.removeEventListener("resize",schedule);
      areas[current]?.removeAttribute("data-si-current");
      nav.remove();
    }};
    locate();
    if(pendingSection&&desktop){jump(pendingSection);pendingSection="";}
  }
  function sectionAt(tops,anchor,end){
    // At wide widths preferences and docking start on the same row.
    let current=0;
    for(let i=1;i<tops.length;i++)
      if((end||tops[i]<=anchor)&&tops[i]>tops[current])current=i;
    return current;
  }
  function focusSettings(id){
    // The tray can open settings while the first ledger request is in flight.
    if(directory?.desktop)directory.jump(id);
    else if(typeof state!=="undefined"&&state.view==="settings")pendingSection=id;
  }
  function page(key) {
    if(key==="settings")return '<div data-si-settings></div>';
    if(key==="habits")return '<div data-si-habits>正在读取统计…</div>';
    return '<div class="stack"><div class="panel-header si-quota-head"><span>额度快照 · 北京时间</span><span class="si-quota-status" role="status" data-si-status></span><button class="tiny" type="button" data-si-refresh data-si-retry>刷新快照</button></div><div data-si-grid class="si-providers">正在读取订阅额度…</div>'+manualForm()+'</div>';
  }
  function mount(){
    const box=document.querySelector("[data-si-settings]");
    if(!box)cancelPreview();
    if(box&&!box.firstElementChild)box.innerHTML=settingPage();
    if(box)window.InfiniteDesktop?.mount();
    settingsNav();
    const habits=document.querySelector("[data-si-habits]");if(habits)loadHabits(habits);
    if(document.querySelector("[data-si-mini],[data-si-grid]"))loadQuota();
  }
  function changePrefs(update){
    savePreference(update);apply();
    // Preserve scroll position, focus, and the desktop editor while toggling.
    const s=settings();
    for(const button of document.querySelectorAll("[data-si-toggle]")){
      const key=button.dataset.siToggle;
      button.setAttribute("aria-checked",String(s[key]||(key==="reduceMotion"&&media.matches)));
    }
  }
  document.addEventListener("click",e=>{
    const target=e.target.closest("button");if(!target)return;
    const d=target.dataset;
    if(d.siTheme!==undefined || d.colorReset==="all"){
      const t=themes[Number(d.siTheme??0)];editedField="";
      commitColors({themeBg:t.bg,themePanel:t.panel,themeAccent:t.accent});
    }
    else if(d.colorReset){
      const field=colorFields[d.colorReset];editedField=field.role;
      commitColors({[d.colorReset]:themes[0][field.role]});
    }
    else if(d.siToggle){if(d.siToggle==="reduceMotion"&&media.matches){toast("已跟随系统减少动态效果");return;}changePrefs({[d.siToggle]:!settings()[d.siToggle]});}
    else if(d.siNav){detailProvider="";selectView(d.siNav);}
    else if(d.siProvider){detailProvider=d.siProvider;listCursors.delete("subscriptions");selectView("quotas");requestAnimationFrame(()=>document.querySelector(".si-chosen")?.scrollIntoView({block:"nearest"}));}
    else if(d.previewMode){modePreview=d.previewMode==="boost";paintPreview(settings());}
    else if(d.siCell){document.querySelector(".si-heat-note").textContent=d.siCell;}
    else if(d.siRetry!==undefined){if(state.view==="habits")mount();else loadQuota(true);}
    else if(d.siEnterAg!==undefined)enterAgQuota();
    else if(d.siImportAg!==undefined)window.InfiniteDesktop?.importQuota?.();
    else if(d.siQueryAg!==undefined&&!queryingAg){
      queryingAg=true;
      target.textContent="查询中…";
      saveSnapshot({action:"antigravity-cli"},target).finally(()=>{
        queryingAg=false;paintQuota(true);
      });
    }
    else if(d.siRemove){saveSnapshot({provider:d.siRemove,window:d.siLabel,remove:true},target);}
  });
  document.addEventListener("change",e=>{
    const d=e.target.dataset;
    if(d.siWeekly!==undefined){
      savePreference({codexWeeklyOnly:e.target.checked});
      paintQuota(true);
      document.querySelector("[data-si-weekly]")?.focus({preventScroll:true});
      window.InfiniteDesktop?.update();
    }
    if(d.siColor){editedField=colorFields[d.siColor].role;commitColors({[d.siColor]:e.target.value});}
    if(d.siScan!==undefined)changePrefs({scanMinutes:Number(e.target.value)});
  });
  function previewColor(e){
    const field=colorFields[e.target.dataset?.siColor];
    if(!field)return;
    editedField=field.role;
    const s={...settings(),[field.role]:e.target.value};
    updateColors(s);
    if(e.type==="input"){
      previewTheme=s[field.role]===settings()[field.role]?null:s;
      window.InfiniteDesktop?.update(previewTheme?desktopTheme():undefined);
    }
  }
  function cancelPreview(){
    if(!previewTheme)return;
    previewTheme=null;
    updateColors(settings());
    window.InfiniteDesktop?.update();
  }
  document.addEventListener("focusin",previewColor);
  document.addEventListener("input",previewColor);
  document.addEventListener("cancel",cancelPreview,true);
  document.addEventListener("keydown",e=>{if(e.key==="Escape")cancelPreview();});
  document.addEventListener("focusout",e=>{if(e.target.dataset?.siColor&&e.relatedTarget)cancelPreview();});
  document.addEventListener("submit",e=>{
    const form=e.target;if(!form.matches("[data-si-form]"))return;e.preventDefault();
    const f=new FormData(form);
    saveSnapshot({provider:f.get("provider").trim(),window:f.get("window").trim(),unit:f.get("unit"),
      remaining:Number(f.get("remaining")),resetAt:f.get("reset")?new Date(f.get("reset")).getTime()/1000:null},form.querySelector('button[type="submit"]'));
  });
  async function saveSnapshot(values,button){
    button.disabled=true;const out=button.form?.querySelector("output");
    try{
      const res=await fetch("/api/quotas",{method:"POST",headers:{"Content-Type":"application/json","X-Infinite-Token":"1"},body:JSON.stringify(values)});
      const data=await res.json();if(!res.ok)throw Error(data.error||"保存失败");
      quotaWrite+=1;acceptQuota(data);
      if(out)out.textContent="已保存额度快照";
      else toast(values.action==="antigravity-cli"?"已更新Antigravity CLI额度":"已移除手动快照");
    }catch(error){if(out)out.textContent=error.message;else toast(error.message);}finally{button.disabled=false;}
  }
  setInterval(()=>{if(!document.hidden&&document.querySelector("[data-si-mini],[data-si-grid]"))loadQuota(false,true);},30000);
  return {page,mini:()=>'<section class="panel panel-inner si-mini" data-si-mini aria-label="订阅额度">正在读取订阅额度…</section>',mount,apply,settings,settingsNav,focusSettings,paintQuota,desktopQuota,desktopTools,desktopTheme,confirmAgImage,loadQuota};
})();
