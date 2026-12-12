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
  function legible(c,on){
    let a=c,target=ink(on);
    for(let i=1;contrast(a,on)<4.5&&i<=10;i++) a=mix(c,target,i/10);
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
      "bg-ink":ink(bg),"bg-muted":legible(mix(bg,ink(bg),.56),bg),tint:mix(panel,s.accent,.17)};
  }
  function apply(){
    const s=settings(),root=document.documentElement;
    const vars=palette(s,root.classList.contains("studio-active"));
    for(const [name,value] of Object.entries(vars)) root.style.setProperty("--"+name,value);
    root.style.colorScheme=luminance(vars.bg)>.28?"light":"dark";
    window.chrome?.webview?.postMessage?.(`caption:${vars.bg}:${vars["bg-ink"]}`);
    root.dataset.reducedMotion=String(s.reduceMotion||media.matches);
    root.dataset.motion=root.dataset.reducedMotion==="true"?"off":"on";
    window.dispatchEvent(new CustomEvent("studio-preferences",{detail:s}));
  }
  media.addEventListener("change",apply);
  const numberFmt=new Intl.NumberFormat("zh-CN",{maximumFractionDigits:3});
  const fmtCount=n=>numberFmt.format(n);
  const displayTime=(ts,seconds=false)=>new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",...(seconds?{second:"2-digit"}:{}),hourCycle:"h23"}).format(ts*1000);
  let quotaData=null,quotaRequest=null,quotaRead=0,quotaWrite=0,quotaIssue="",quotaExpiry;
  let detailProvider="",modePreview=false;
  function sortedProviders(data) {
    const now=Date.now()/1000;
    const expired=r=>r.resetAt!=null&&r.resetAt<=now;
    function byReset(a,b){return Number(expired(a))-Number(expired(b))||(a.resetAt>now?a.resetAt:Infinity)-(b.resetAt>now?b.resetAt:Infinity)||b.observedAt-a.observedAt;}
    return data.providers.map(name=>({name,rows:data.windows.filter(r=>r.provider===name).sort(byReset)}))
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
  function freshness(row) {
    const old=Date.now()/1000-row.observedAt>3600;
    const expired=row.resetAt!=null&&row.resetAt<=Date.now()/1000;
    const actual=boostOn()&&row.unit==="%"?(expired?"上期快照":"快照")+fmtCount(row.remaining)+"%":"";
    return [actual,row.origin==="manual"?"手动记录":"本地日志",displayTime(row.observedAt,true),old?"较早快照":""].filter(Boolean).join(" · ");
  }
  const boostOn=()=>Boolean(window.InfiniteBoost?.active);
  function quotaHeadline(row,mini=false){
    const raw=remaining(row),percent=boostOn()&&row.unit==="%"&&raw!=="待同步";
    const tag=mini?"b":"strong";
    const label=percent?'<span data-quota-kind> · 快照剩余</span>':mini?"":" · 快照剩余";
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
    if(value.dataset.basis!==basis){
      value.dataset.basis=basis;
      const kind=container.querySelector("[data-quota-kind]");
      kind.textContent=basis==="snapshot"?" · 快照剩余":basis==="rate"?" · 估算剩余":" · 粗估剩余";
      kind.title=basis==="snapshot"?"来源记录的剩余额度":basis==="rate"?
        "按此窗口近期消耗速度和同一工具有新增用量的秒数估算":
        "暂无可用速率。同一工具有新增用量的每秒粗估消耗0.01个百分点，累计最多0.25个百分点。";
    }
    if(value.dataset.reading===text)return;
    value.dataset.reading=text;
    const bar=container.querySelector(".si-meter i");
    if(bar)bar.style.width=text;
    // Roll only the changed digits, aligned from the decimal point. The old
    // glyph is decorative so assistive tools read just the new percentage.
    const animate=prior&&prior!==text&&!document.hidden&&document.documentElement.dataset.motion==="on"&&
      !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    value.innerHTML=[...text].map((digit,i)=>{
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
      windowCounts.set(row.provider,(windowCounts.get(row.provider)||0)+1);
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
      const reset=row.resetAt?(row.resetAt>now?QuotaPace.duration(row.resetAt-now):"已到重置时间"):"未知";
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
      const row=rows[0];
      if(boostOn() && row){
        const windows=rows.slice(0,3).map(w=>`<span class="si-mini-window">${quotaHeadline(w,true)}${meter(w)}${forecast(w)}<small>${esc(freshness(w))}</small></span>`).join("");
        return `<button type="button" class="si-summary" data-si-provider="${esc(name)}">${identity(name)}${windows}${rows.length>3?`<small>查看全部${rows.length}个窗口 ↗</small>`:""}</button>`;
      }
      return `<button type="button" class="si-summary" data-si-provider="${esc(name)}"><span class="si-line">${identity(name)}<b class="si-value">${esc(remaining(row))}</b></span>${meter(row)}<small>${row?esc(row.window+" · "+until(row.resetAt)):"缺少可读额度快照"}</small>${row?`<small>${esc(freshness(row))}</small>`:""}</button>`;
    }).join("");
    return `<header class="panel-header"><h2>订阅额度</h2><button class="link-btn" type="button" data-si-nav="quotas">查看全部 ↗</button></header><div role="status" class="si-quota-status" data-si-status></div>${rows}`;
  }
  function quotaWindow(row){
    const reset=row.resetAt ? `<time>${esc(displayTime(row.resetAt))}</time>` : "";
    const remove=row.origin==="manual" ? `<button type="button" class="link-btn si-remove" data-si-remove="${esc(row.provider)}" data-si-label="${esc(row.window)}">移除手动记录</button>` : "";
    return `<section class="si-window">${quotaHeadline(row)}${meter(row)}${boostOn()?forecast(row):""}<p>${esc(until(row.resetAt))}${reset}</p><small>${esc(freshness(row))}</small>${remove}</section>`;
  }
  function quotaDetails(data){
    const providers=listPage("subscriptions","providers",sortedProviders(data),"订阅来源");
    const cards=providers.rows.map(({name,rows},index)=>{
      const windows=listPage("quota-windows-"+index,name,rows,"额度窗口");
      const body=windows.rows.map(quotaWindow).join("") || '<div class="si-window"><strong>余额未知</strong><p>暂未读到此来源的订阅余额及重置记录。</p></div>';
      return `<article class="panel si-provider ${detailProvider===name?"si-chosen":""}"><h2>${identity(name)}</h2>${body}${windows.footer}</article>`;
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
        checked&&!el.closest("[data-si-mini]")?"上次检查 "+displayTime(checked,true):"";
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
    if(mini&&(pageChanged||mini.snapshot!==quotaData||mini.boost!==active)){mini.innerHTML=quotaMini(quotaData);mini.snapshot=quotaData;mini.boost=active;}
    if(grid&&(pageChanged||grid.snapshot!==quotaData||grid.boost!==active)){grid.innerHTML=quotaDetails(quotaData);grid.snapshot=quotaData;grid.boost=active;const options=document.getElementById("si-provider-options");
      if(options)options.innerHTML=quotaData.providers.map(s=>`<option value="${esc(s)}"></option>`).join("");}
    paintQuotaStatus();
    tickForecast();
  }
  window.addEventListener("boost-sample",e=>{
    if(!boostOn())previousPercents.clear();
    QuotaPace.observe(e.detail,boostOn());
    if(document.querySelector("[data-si-mini],[data-si-grid]"))paintQuota();
  });
  function scheduleQuotaExpiry(){
    clearTimeout(quotaExpiry);
    const now=Date.now(),next=quotaData.windows.reduce((soonest,row)=>{
      const reset=row.resetAt*1000;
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
  function page(key) {
    if(key==="settings")return '<div data-si-settings></div>';
    if(key==="habits")return '<div data-si-habits>正在读取统计…</div>';
    return '<div class="stack"><div class="panel-header si-quota-head"><span>额度快照 · 北京时间</span><span class="si-quota-status" role="status" data-si-status></span><button class="tiny" type="button" data-si-refresh data-si-retry>刷新快照</button></div><div data-si-grid class="si-providers">正在读取订阅额度…</div>'+manualForm()+'</div>';
  }
  function mount(){
    const box=document.querySelector("[data-si-settings]");
    if(box&&!box.firstElementChild)box.innerHTML=settingPage();
    const habits=document.querySelector("[data-si-habits]");if(habits)loadHabits(habits);
    if(document.querySelector("[data-si-mini],[data-si-grid]"))loadQuota();
  }
  function changePrefs(update){
    savePreference(update);apply();
    const box=document.querySelector("[data-si-settings]");
    if(box)box.innerHTML=settingPage();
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
    else if(d.siRemove){saveSnapshot({provider:d.siRemove,window:d.siLabel,remove:true},target);}
  });
  document.addEventListener("change",e=>{
    const d=e.target.dataset;
    if(d.siColor){editedField=colorFields[d.siColor].role;commitColors({[d.siColor]:e.target.value});}
    if(d.siScan!==undefined)changePrefs({scanMinutes:Number(e.target.value)});
  });
  function previewColor(e){
    const field=colorFields[e.target.dataset?.siColor];
    if(!field)return;
    editedField=field.role;
    const s={...settings(),[field.role]:e.target.value};
    updateColors(s);
  }
  document.addEventListener("focusin",previewColor);
  document.addEventListener("input",previewColor);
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
      quotaWrite+=1;acceptQuota(data);if(out)out.textContent="已保存额度快照";else toast("已移除手动快照");
    }catch(error){if(out)out.textContent=error.message;else toast(error.message);}finally{button.disabled=false;}
  }
  setInterval(()=>{if(!document.hidden&&document.querySelector("[data-si-mini],[data-si-grid]"))loadQuota(false,true);},30000);
  return {page,mini:()=>'<section class="panel panel-inner si-mini" data-si-mini aria-label="订阅额度">正在读取订阅额度…</section>',mount,apply,settings,paintQuota};
})();
