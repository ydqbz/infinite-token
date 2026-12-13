// Only the trusted WebView2 host answers the handshake. Browser mode stays unchanged.
(()=>{
  "use strict";
  const bridge=window.chrome?.webview;
  if(!bridge?.postMessage || !bridge.addEventListener)return;
  const send=command=>bridge.postMessage("desktop:"+command);
  let host=null, lastReading="", lastQuota=0;
  const icon=`<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">
    <path d="M8 19H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h15a2 2 0 0 1 2 2v2"/>
    <rect x="11" y="11" width="11" height="9" rx="2"/><path d="m5.5 7.5 2.8 2.8m0-2.1v2.1H6.2"/></svg>`;

  function createButton(){
    const button=document.createElement("button");
    button.type="button";
    button.id="desktop-toggle";
    button.innerHTML=icon+"<span>悬浮窗</span>";
    button.addEventListener("click",()=>send("toggle"));
    document.querySelector(".studio-toggle").before(button);
    return button;
  }

  const toggle=(key,title,caption)=>`<div class="si-option">
    <div><b>${title}</b><p>${caption}</p></div>
    <button type="button" data-desk="${key}" role="switch" aria-label="${title}" aria-checked="false"><i></i></button></div>`;
  const shortcut=(key,label)=>`<span>${label}<kbd>Ctrl</kbd><kbd>Alt</kbd><kbd>${key}</kbd></span>`;
  const anchors={"top-left":"左上角",top:"顶部居中","top-right":"右上角",left:"左侧居中",right:"右侧居中","bottom-left":"左下角",bottom:"底部居中","bottom-right":"右下角"};
  const sizes={scale:100,opacity:96};
  const slider=(key,label,min,max,step)=>`<label class="si-option desktop-opacity"><b>${label}</b><input type="range" min="${min}" max="${max}" step="${step}" aria-label="${label}" data-desk="${key}"><output></output></label>`;
  const fields={quota:"剩余额度",second:"另一周期额度",reset:"距重置",tokens:"主工具今日Token",cost:"主工具今日API折算",rate:"总速率"};
  const menus={
    tool:["主工具",{auto:"自动选择",Codex:"Codex","Claude Code":"Claude Code",Antigravity:"Antigravity","TRAE CN":"TRAE CN"}],
    peer:["第二个工具",{auto:"自动显示同时使用的工具",none:"只显示主工具",Codex:"Codex","Claude Code":"Claude Code",Antigravity:"Antigravity","TRAE CN":"TRAE CN"}],
    first:["左侧信息",fields],
    last:["右侧信息",{smart:"自动搭配",...fields}],
    face:["悬浮窗外观",{auto:"跟随主窗口",light:"浅色底",dark:"深色底"}]
  };
  const pick=key=>`<label class="si-option desktop-field"><b>${menus[key][0]}</b><select data-name="${key}">${Object.entries(menus[key][1]).map(([v,title])=>`<option value="${esc(v)}">${esc(title)}</option>`).join("")}</select></label>`;
  function settings(){
    return `<section class="panel panel-inner desktop-panel" id="desktop-options">
      <header class="panel-header"><h2>桌面悬浮窗</h2></header>
      ${toggle("floating","显示悬浮窗","拖动横条可移动，点击图标切换工具，双击数字打开主窗口。")}
      ${toggle("locked","锁定并让鼠标穿透","锁定后，点横条最右侧的锁即可解锁。")}
      ${toggle("pinned","始终置顶","在其他窗口上方显示。")}
      ${toggle("compact","悬停时展开","停留片刻看详情，移开即收起。关闭后常驻详情。")}
      <header class="panel-header desktop-subhead"><h2>常驻内容</h2></header>
      ${pick("tool")}${pick("peer")}
      <p class="desktop-help">自动模式会并排显示近60秒内有入账的两个工具。优先显示剩余最少的周期，悬停可看详情。</p>
      ${pick("first")}${pick("last")}
      <p class="desktop-help">单工具时按左右两栏显示。自动搭配优先显示另一个有效周期，其次显示重置时间。总速率包含所有工具，今日用量和折算费用只统计主工具。</p>
      ${pick("face")}
      ${slider("scale","悬浮窗大小",85,130,5)}
      ${slider("opacity","不透明度",50,100,1)}
    </section>
    <section class="panel panel-inner desktop-panel" id="desktop-system">
      <header class="panel-header"><h2>停靠位置</h2><button type="button" class="link-btn" data-desk="position">重置位置</button></header>
      <div class="si-option desktop-placement">
        <div><b id="desktop-anchor" aria-live="polite"></b><p>点右侧圆点，停靠到当前屏幕对应位置。</p></div>
        <div role="group" aria-label="悬浮窗预设位置" class="desktop-map">${Object.entries(anchors).map(([key,label])=>`<button type="button" aria-label="${label}" data-preset="${key}" aria-pressed="false"></button>`).join("")}</div>
      </div>
      ${toggle("snap","拖动时自动吸附","靠近屏幕边缘或边缘中点时自动对齐。")}
      <header class="panel-header desktop-subhead"><h2>窗口与启动</h2></header>
      ${toggle("closeToTray","关闭时收起到托盘","单击托盘图标恢复窗口，右键可退出程序。")}
      ${toggle("startup","登录Windows时启动",host.canStart?"静默启动到托盘，保留悬浮窗显示偏好。":"仅使用默认账本的Windows便携版可设置。")}
      ${toggle("hotkeys","全局快捷键","开启后，在其他应用中也能控制Infinite Token。")}
      <div class="desktop-keys">${shortcut("I","唤起或收起主窗口")}${shortcut("T","显示或隐藏悬浮窗")}${shortcut("B","切换Boost")}</div>
      <p class="desktop-conflict" role="status"></p>
    </section>`;
  }

  function mount(){
    if(!host)return;
    const box=document.querySelector(".si-settings");
    if(!box)return;
    if(!box.querySelector("#desktop-options")){
      box.querySelector(".si-preferences").insertAdjacentHTML("beforebegin",settings());
    }
    for(const button of box.querySelectorAll("button[role=switch][data-desk]")){
      const key=button.dataset.desk;
      button.setAttribute("aria-checked", String(key==="startup"?host.startup:host.options[key]));
      if(key==="startup")button.disabled=!host.canStart;
      if(key==="compact")button.disabled=!!host.options.locked;
    }
    for(const [key,fallback] of Object.entries(sizes)){
      const control=box.querySelector(`input[data-desk="${key}"]`);
      if(document.activeElement!==control)control.value=host.options[key]??fallback;
      control.nextElementSibling.textContent=control.value+"%";
    }
    for(const [key,[,options]] of Object.entries(menus)){
      const select=box.querySelector('#desktop-options select[data-name="'+key+'"]');
      select.value=host.options[key]||Object.keys(options)[0];
      if(key==="tool"||key==="peer"){
        const other=host.options[key==="tool"?"peer":"tool"];
        for(const opt of select.options)opt.disabled=opt.value!=="auto"&&opt.value===other;
      }
      if(key==="last")for(const opt of select.options)opt.disabled=opt.value===host.options.first;
    }
    const selected=host.options.preset||"top-right";
    $("desktop-anchor").textContent=anchors[selected]||"自定义位置";
    for(const el of box.querySelectorAll(".desktop-map button"))el.setAttribute("aria-pressed",String(el.dataset.preset===selected));
    const conflict=box.querySelector(".desktop-conflict");
    conflict.textContent=host.keyConflict?host.keyConflict+"已被占用，其他可用快捷键仍然生效。":"";
  }

  // A tiny ledger roll-up keyed by tool & revision. The date in the main
  // window can be historical; this view must always follow today's activity.
  let cache=null,pending=false,retryAt=0,refreshId=0;
  function activity({sourceName:source,windows,peerName}){
    const {floating,locked,first="quota",last="smart"}=host.options;
    if(!floating)return null;
    const day=localDate(), change=state.data?.status?.changeId;
    const current=cache?.source===source&&cache.day===day?cache:null;
    // Locked strips cannot expand. Skip the ledger when no daily field is visible.
    const totals=[first,last].some(field=>field==="tokens"||field==="cost");
    const period=windows[0];
    const smartQuota=period&&period.value!=="—"&&
      (first!=="quota"||period.reset||(windows[1]&&windows[1].value!=="—"));
    const showDaily=totals||(last==="smart"&&!smartQuota);
    if(locked&&(peerName||!showDaily))return current?.data;
    const now=Date.now();
    const stale=!current||(current.change!==change&&(showDaily||now-current.stamp>=5000));
    if(stale&&!pending&&now>=retryAt){
      pending=true;
      const id=refreshId;
      get("/api/desktop-activity?source="+encodeURIComponent(source))
        .then(data=>{if(id===refreshId)cache={source,day,change,stamp:now,data};})
        .catch(()=>{if(id===refreshId){retryAt=Date.now()+15000;cache=null;}})
        .finally(()=>{pending=false;update();});
    }
    return current?.data;
  }

  let stableMain="",stablePeer="";
  function desktopPair(){
    const requested=host.options.tool||"auto", other=host.options.peer||"auto";
    const active=InfiniteBoost.desktopModels().filter(x=>Object.hasOwn(menus.tool[1],x.source));
    const names=[...new Set(active.map(x=>x.source))];
    const preferred=StudioInsights.desktopQuota(requested);
    let main=preferred.sourceName;
    if(requested==="auto"){
      const choices=names.filter(x=>x!==other);
      main=choices.includes(stableMain)?stableMain:choices.includes(main)?main:
        choices[0]||(main!==other?main:other==="Codex"?"Antigravity":"Codex");
    }
    stableMain=main;
    const sub=main===preferred.sourceName?preferred:StudioInsights.desktopQuota(main);
    const candidates=names.filter(name=>name!==main);
    const next=other==="auto"?(candidates.includes(stablePeer)?stablePeer:candidates[0]):other;
    const peer=next&&next!=="none"&&next!==main?StudioInsights.desktopQuota(next):null;
    stablePeer=peer?.sourceName||"";
    // Both strips keep their original windows. The first row is the
    // limiting balance, the second is still available on expansion.
    const alt=peer?.windows[0];
    const models=active.filter(x=>x.source===main);
    const shared=!peer&&other!=="none"&&models.length>1&&!!sub.windows[0]&&
      (main==="Codex"||main==="Claude Code"||main==="Antigravity"&&models.every(x=>/^gemini/i.test(x.model)));
    const safe=record=>record&&/^[\p{L}\p{N} ._()+-]{1,100}$/u.test(record.model)?record.model.slice(0,40):"";
    return {...sub,peerName:stablePeer,peerWindows:peer?.windows||[],peerFreshness:peer?.freshness||"",
      peerQuota:alt?.value||"—",peerReset:alt?.reset||"",
      peerPeriod:alt?.period||"",mainModel:safe(models[0]),shared,
      peerModel:safe(peer?active.find(x=>x.source===stablePeer):shared?models[1]:null)};
  }

  function update(){
    if(!host)return;
    const d=state.data;
    const t=d?.todayTotals??(d?.date===localDate()?d?.totals:null);
    const sub=desktopPair();
    const theme=StudioInsights.desktopTheme();
    const explicit=host.options.face;
    const panel=explicit==="light"?"#f9f8fb":explicit==="dark"?"#252229":theme.panel;
    const bg=explicit==="light"?"#f2f1f6":explicit==="dark"?"#19171d":theme.bg;
    const info=activity(sub), today=info?.today;
    const reading=JSON.stringify({
      ...InfiniteBoost.desktopReading(),...sub,
      bg,panel,accent:theme.accent,
      toolTokens:today?shortValue(today.tokens):"—",
      toolCost:today?(partial(today)?"小计 ":"")+displayCost(today):"—",
      week:info?.week||[], weekSum:info?shortValue(info.week.reduce((sum,v)=>sum+v,0)):"—",
      recent:(info?.recent||[]).map(s=>({model:s.model.replace(/[\u0000-\u001f\u007f]/g,"").slice(0,40)||"未知模型",time:s.time,tokens:shortValue(s.tokens)})),
      today:t?shortValue(t.tokens):"—",
      cost:t?(partial(t)?"小计 ":"")+displayCost(t):"—",
      boost:InfiniteBoost.active,
      reduced:document.documentElement.dataset.motion==="off"
    });
    if(reading===lastReading)return;
    lastReading=reading;
    bridge.postMessage("reading:"+reading);
  }

  function sync(message){
    const reloadQuota=!host||host.options.floating!==message.options.floating||host.hidden!==message.hidden;
    host=message;
    window.TokenStartup?.desktop(host.hidden);
    const toggleButton=$("desktop-toggle")||createButton();
    const show=host.options.floating;
    const action=show?"隐藏悬浮窗":"显示悬浮窗";
    toggleButton.setAttribute("aria-pressed",String(show));
    toggleButton.setAttribute("aria-label",action);
    toggleButton.title=action+(host.options.hotkeys&&!host.keyConflict.includes("Ctrl+Alt+T")?"  Ctrl+Alt+T":"");
    InfiniteBoost.desktopMode(show,host.hidden);
    mount();
    if(reloadQuota){
      lastReading="";
      lastQuota=Date.now();
      StudioInsights.loadQuota();
    }
    update();
  }

  document.addEventListener("click",e=>{
    const anchor=e.target.closest(".desktop-map button");
    if(host&&anchor){send("preset:"+anchor.dataset.preset);return;}
    const el=e.target.closest("button[data-desk]");
    if(!host||!el)return;
    const key=el.dataset.desk;
    if(key==="position"){send("position");toast("悬浮窗已重置到屏幕右上方");return;}
    send(key==="floating"?"toggle":key+":"+(el.getAttribute("aria-checked")==="true"?"0":"1"));
  });
  document.addEventListener("input",e=>{
    if(Object.hasOwn(sizes,e.target.dataset.desk))e.target.nextElementSibling.textContent=e.target.value+"%";
  });
  document.addEventListener("change",e=>{
    if(e.target.matches("#desktop-options select[data-name]")&&!e.target.selectedOptions[0]?.disabled)
      send(e.target.dataset.name+":"+e.target.value);
    if(Object.hasOwn(sizes,e.target.dataset.desk))send(e.target.dataset.desk+":"+e.target.value);
  });
  window.addEventListener("focus",()=>{
    if(host&&Date.now()-lastQuota>1500){
      lastQuota=Date.now();
      StudioInsights.loadQuota(false,true);
    }
  });
  bridge.addEventListener("message",e=>{
    const msg=e.data;
    if(msg?.type==="desktop-boost" || msg?.type==="desktop-settings")window.TokenStartup?.finish();
    if(msg?.type==="desktop")sync(msg);
    else if(msg?.type==="desktop-ag-image")StudioInsights.confirmAgImage(msg.text,msg.observedAt);
    else if(msg?.type==="desktop-refresh"){
      refreshId++;cache=null;retryAt=0;lastQuota=Date.now();update();
      StudioInsights.loadQuota(true);
    }
    else if(msg?.type==="desktop-boost")InfiniteBoost.setActive(!InfiniteBoost.active);
    else if(msg?.type==="desktop-settings"){
      if($("drawer").open)closeDrawer();
      selectView("settings");
      requestAnimationFrame(()=>$("desktop-options")?.scrollIntoView({block:"nearest"}));
    }else if(msg?.type==="desktop-notice")toast(msg.text);
    else if(msg?.type==="desktop-tick" && host?.options.floating){
      InfiniteBoost.wake();
      update();
      if(Date.now()-lastQuota>=5000){
        lastQuota=Date.now();
        StudioInsights.loadQuota(false,true);
      }
    }
  });
  window.InfiniteDesktop={update,mount,importQuota:()=>send("import-quota")};
  send("ready");
})();
