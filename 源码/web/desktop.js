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
    <div><b>${title}</b><p id="desktop-${key}-help">${caption}</p></div>
    <button type="button" data-desk="${key}" role="switch" aria-label="${title}" aria-describedby="desktop-${key}-help" aria-checked="false"><i></i></button></div>`;
  const shortcut=(key,label)=>`<span>${label}<kbd>Ctrl</kbd><kbd>Alt</kbd><kbd>${key}</kbd></span>`;
  const anchors={"top-left":"左上角",top:"顶部居中","top-right":"右上角",left:"左侧居中",right:"右侧居中","bottom-left":"左下角",bottom:"底部居中","bottom-right":"右下角"};
  const sizes={scale:100,opacity:96};
  const slider=(key,label,min,max,step)=>`<label class="si-option desktop-opacity"><b>${label}</b><input type="range" min="${min}" max="${max}" step="${step}" aria-label="${label}" data-desk="${key}"><output></output></label>`;
  const metrics={quota:"剩余额度",second:"另一周期额度",reset:"距重置",tokens:"今日Token",cost:"今日API折算"};
  const periods={auto:"自动",week:"7天",five:"5小时"};
  const captions={auto:"跟随指标",reset:"距重置",status:"运行状态",name:"只显示工具名",custom:"自定义文字"};
  const tones={system:"系统提示音",chime:"清脆双音",wood:"木琴",drop:"水滴",bell:"风铃",silent:"静音"};
  const fields={...metrics,rate:"总速率"};
  const modes={both:"曲线和数字",curve:"仅曲线",number:"仅数字"};
  const tools={Codex:"codex","Claude Code":"claude",Antigravity:"antigravity","TRAE CN":"trae"};
  const names=Object.fromEntries(Object.keys(tools).map(key=>[key,key]));
  const menus={
    tool:["主工具",{auto:"自动选择",...names}],
    peer:["第二个工具",{auto:"自动识别并行工具",none:"只显示主工具",...names}],
    first:["主要信息",fields],
    last:["搭配信息",{smart:"自动搭配",...fields}],
    dualLeft:["左侧指标",metrics],
    dualRight:["右侧指标",metrics],
    dualLeftPeriod:["左侧额度周期",periods],
    dualRightPeriod:["右侧额度周期",periods],
    dualLeftCaption:["左侧副标题",captions],
    dualRightCaption:["右侧副标题",captions],
    askTone:["需要处理",tones],
    doneTone:["对话完成",tones],
    lowQuota:["低额度提醒",{0:"关闭",5:"剩余 ≤ 5%",10:"剩余 ≤ 10%",15:"剩余 ≤ 15%",20:"剩余 ≤ 20%"}],
    face:["悬浮窗外观",{auto:"跟随主窗口",light:"浅色底",dark:"深色底"}]
  };
  const pick=key=>`<label class="si-option desktop-field"><b>${menus[key][0]}</b><select data-name="${key}">${Object.entries(menus[key][1]).map(([v,title])=>`<option value="${esc(v)}">${esc(title)}</option>`).join("")}</select></label>`;
  const choice=(key,label,options)=>`<div class="desktop-choice" role="group" aria-label="${label}">${Object.entries(options).map(([value,title])=>
    `<button type="button" data-choice="${key}" value="${value}" aria-pressed="false">${title}</button>`).join("")}</div>`;
  const sideFields=(key,side)=>`<div class="desktop-side">
    ${pick(key)}${pick(key+"Period")}${pick(key+"Caption")}
    <label class="desktop-text" hidden><input type="text" data-caption-text="${key}Text"
      aria-label="${side}侧自定义文字" placeholder="输入短文字" autocomplete="off" spellcheck="false"><span></span></label>
  </div>`;
  function layoutPanel(){
    return `<div class="desktop-layout">
      <div class="desktop-pair">${pick("tool")}${pick("peer")}</div>
      <p class="desktop-help" id="desktop-pair-hint"></p>
      <div class="desktop-layout-head">
        ${choice("view","预览和编辑布局",{single:"单工具",dual:"双工具"})}
        <span>预览 · 示例数据</span>
      </div>
      <div id="desktop-preview"></div>
      <div data-view-fields="single">
        <div class="desktop-pair">${pick("first")}${pick("last")}</div>
        <div class="desktop-rate"><b>总速率</b>${choice("singleRate","单工具总速率显示方式",modes)}</div>
      </div>
      <div data-view-fields="dual" hidden>
        <div class="desktop-pair">${sideFields("dualLeft","左")}${sideFields("dualRight","右")}</div>
        <div class="desktop-rate"><b>中间总速率</b>${choice("dualRate","双工具总速率显示方式",modes)}</div>
      </div>
      <p class="desktop-help" id="desktop-layout-hint"></p>
    </div>`;
  }
  const signalBadge=waiting=>`<g stroke="#1f1a27" stroke-linecap="round" stroke-linejoin="round">
    <circle r="6.4" stroke-width="1.1" fill="${waiting?"#ffc154":"#5ee3af"}"/>
    <path d="${waiting?"M0-3.2V.4 M0 3v.25":"M-3 0l2.2 2.2L3-2.1"}" stroke-width="1.65" fill="none"/></g>`;
  const tonePicker=key=>`<div class="desktop-tone">
    ${pick(key)}
    <button type="button" data-preview-tone="${key}" aria-label="试听${menus[key][0]}提示音">
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="currentColor"><path d="M4 3.6a1 1 0 0 1 1.54-.84l6.85 4.4a1 1 0 0 1 0 1.68l-6.85 4.4A1 1 0 0 1 4 12.4Z"/></svg>试听</button>
  </div>`;
  function settings(){
    return `<section class="panel panel-inner desktop-panel" id="desktop-options">
      <header class="panel-header"><h2>桌面悬浮窗</h2></header>
      <div class="desktop-config">
      ${layoutPanel()}
      <div class="desktop-behavior">
      ${toggle("floating","显示悬浮窗","拖动横条可移动，点击图标切换工具，双击数字打开主窗口。")}
      ${toggle("locked","锁定并让鼠标穿透","锁定后，点横条最右侧的锁即可解锁。")}
      ${toggle("pinned","始终置顶","在其他窗口上方显示。")}
      ${toggle("compact","悬停时展开","停留片刻看详情，移开即收起。关闭后常驻详情。")}
      ${pick("face")}
      ${slider("scale","悬浮窗大小",85,130,5)}
      ${slider("opacity","不透明度",50,100,1)}
      </div></div>
      <div class="desktop-signals" id="desktop-signals" role="group" aria-labelledby="desktop-signals-title">
        <header class="panel-header"><h2 id="desktop-signals-title">提醒与声音</h2></header>
        <div class="desktop-config"><div>
          ${toggle("signals","运行提醒","在悬浮窗标记工具状态，展开“运行状态”查看详情。")}
          <div class="desktop-signal-key">
            <span><i aria-hidden="true"></i>正在运行或刚有用量</span>
            <span><svg viewBox="-7.5 -7.5 15 15" aria-hidden="true">${signalBadge(false)}</svg>有对话完成</span>
            <span><svg viewBox="-7.5 -7.5 15 15" aria-hidden="true">${signalBadge(true)}</svg>等你处理</span>
          </div>
          ${toggle("signalMotion","提醒动效","运行时图标带呼吸光。关闭动效后，保留静态标记。")}
        </div><div>
          ${toggle("signalSound","提示音","悬浮窗显示时播放。关闭后仍可试听。")}
          ${tonePicker("askTone")}${tonePicker("doneTone")}
        </div></div>
        <div class="desktop-balance">
          <div><span class="desktop-low-ring" aria-hidden="true"></span><p id="desktop-low-help">红色内圈表示额度偏低，外圈仍显示运行状态。旧快照不触发。</p></div>
          ${pick("lowQuota")}
        </div>
      </div>
    </section>
    <section class="panel panel-inner desktop-panel" id="desktop-system">
      <header class="panel-header"><h2>停靠位置</h2><button type="button" class="link-btn" data-desk="position">重置位置</button></header>
      <div class="si-option desktop-placement">
        <div><b id="desktop-anchor" aria-live="polite"></b><p>点右侧圆点，停靠到当前屏幕对应位置。</p></div>
        <div role="group" aria-label="悬浮窗预设位置" class="desktop-map">${Object.entries(anchors).map(([key,label])=>`<button type="button" aria-label="${label}" data-preset="${key}" aria-pressed="false"></button>`).join("")}</div>
      </div>
      ${toggle("snap","拖动时自动吸附","靠近屏幕边缘或边缘中点时自动对齐。")}
      <div id="desktop-startup"><header class="panel-header desktop-subhead"><h2>窗口与启动</h2></header>
      ${toggle("closeToTray","关闭时收起到托盘","单击托盘图标恢复窗口，右键可退出程序。")}
      ${toggle("startup","登录Windows时启动",host.canStart?"静默启动到托盘，保留悬浮窗显示偏好。":"仅使用默认账本的Windows便携版可设置。")}
      ${toggle("hotkeys","全局快捷键","开启后，在其他应用中也能控制Infinite Token。")}
      <div class="desktop-keys">${shortcut("I","唤起或收起主窗口")}${shortcut("T","显示或隐藏悬浮窗")}${shortcut("B","切换Boost")}</div>
      <p class="desktop-conflict" role="status"></p></div>
    </section>`;
  }

  const shortText=value=>Array.from(String(value||"").replace(/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/gu,"")).slice(0,6).join("");
  const cycleFor=(o,key)=>o[key]==="second"?"auto":o[key+"Period"]||"auto";
  // Leave room for the curve and lock. With a long caption the icon alone
  // identifies the tool, so the six user characters still fit in full.
  const captionWidth=s=>Array.from(s).reduce((w,c)=>w+
    (/[ .·]/.test(c) ? .3 : /\p{Extended_Pictographic}/u.test(c) ? 1.45 :
      /[mMwW]/.test(c) ? 1 : /[a-z0-9]/.test(c) ? .56 : /[A-Z]/.test(c) ? .75 : 1),0);
  const weeklyOnly=()=>typeof prefs!=="undefined"&&prefs.codexWeeklyOnly===true;
  function sideCaption(o,key,source,row,signal){
    const metric=o[key]||"quota", mode=o[key+"Caption"]||"auto";
    const group=row?.sharedGroup||row?.period||"";
    const name=source==="Claude Code"?"Claude":source!=="Antigravity"?source:
      group.includes("Gemini")?"Gemini":group.includes("Claude")?"Claude/GPT":source;
    let tag;
    if(mode==="name")return name;
    if(mode==="custom")tag=shortText(o[key+"Text"]).trim();
    else if(mode==="status"){
      tag=signal?.waiting?(signal.details?.some(s=>s.startsWith("待授权"))?"待授权":"待回复"):
        signal?.running?"运行中":signal?.completed?"已完成":"空闲";
    }else if(mode==="reset")tag=row?.reset?.includes("重置时间")?"未知":row?.reset?.replace(/后重置$/,"").replace("小时","时")||"暂无";
    else if(metric==="tokens"||metric==="cost")tag="今日";
    else if(metric==="reset")tag="重置";
    else tag=row?.period?.split("·").pop().trim()||(metric==="second"?"次期":"额度");
    if(!tag)return name;
    const label=name+" · "+tag;
    if(captionWidth(label)<=7.5)return label;
    return mode==="auto"?name+" "+tag:tag;
  }

  // Preview data is local to Settings. Changing the preview never changes the
  // active source, starts a sampler or writes a choice to the native host.
  let layoutView="";
  function sampleStrip(o,dual){
    const signals=o.signals!==false;
    const main=Object.hasOwn(tools,o.tool)?o.tool:o.peer==="Codex"?"Antigravity":"Codex";
    const other=Object.hasOwn(tools,o.peer)?o.peer:main==="Codex"?"Antigravity":"Codex";
    const mode=(dual?o.dualRate:o.singleRate)||"both";
    const first=o.first||"quota", last=!o.last||o.last==="smart"?(first==="quota"?"reset":"quota"):o.last;
    const rate=first==="rate"||last==="rate";
    const text=(x,y,size,label,muted=false,align="start")=>`<text x="${x}" y="${y}" font-size="${size}" font-weight="${muted?400:600}" text-anchor="${align}" fill="${muted?"var(--meter-muted)":"var(--meter-ink)"}">${esc(label)}</text>`;
    const mark=(x,name,part)=>`<g transform="translate(${x} 0)">
      ${signals&&!x?`<circle class="desktop-halo${o.signalMotion===false?"":" breathing"}" cx="25" cy="23" r="19.5" fill="url(#desktop-halo)"/>`:""}
      ${part==null?"":`<circle cx="25" cy="23" r="14" fill="none" stroke="var(--meter-line)" stroke-width="1.6"/>
      <circle cx="25" cy="23" r="14" fill="none" stroke="currentColor" stroke-width="1.6" pathLength="100" stroke-dasharray="${part} 100" stroke-linecap="round" transform="rotate(-90 25 23)"/>`}
      <image href="/assets/${tools[name]}.png" x="15" y="13" width="20" height="20"/>
      ${signals&&dual?`<g transform="translate(35 33)">${signalBadge(x>0)}</g>`:""}</g>`;
    const trace="M0 33 C12 33 14 17 23 21 S38 32 50 22 S63 12 74 20 S89 27 100 22 S114 9 124 12 S142 31 151 23 S161 8 168 12 S175 19 180 17";
    const wave=(a,b)=>`<g transform="translate(${a} 0) scale(${(b-a)/180} 1)">
      <path d="${trace} V37 H0 Z" fill="url(#desktop-fade)"/>
      <path d="${trace}" fill="none" stroke="currentColor" stroke-width="1.8"/></g>
      <circle cx="${b}" cy="17" r="4.5" fill="currentColor" opacity=".2"/><circle cx="${b}" cy="17" r="2.2" fill="currentColor"/>`;
    const metric=(key,right=false)=>{
      const labels={
        quota:[right?"64%":"75.98%",right?"5小时":"7天"],
        second:[right?"82%":"45%",right?"7天":"5小时"],
        tokens:[right?"327万":"1.6亿","今日"],cost:[right?"$4.27":"$42.08","今日"],
        reset:[right?"3小时":"5天15小时","重置"],rate:["7,600","总速率 Token/s"]
      };
      return labels[key]||labels.quota;
    };
    const dualSide=(x,source,key,right)=>{
      const kind=o[key]||"quota",cycle=cycleFor(o,key);
      const onlyWeek=source==="Codex"&&weeklyOnly();
      const weekly=cycle==="auto"?(kind==="second"?right&&!onlyWeek:!right||onlyWeek):cycle==="week";
      const missing=onlyWeek&&!weekly;
      const part=missing?null:weekly?(right?82:75.98):(right?64:45);
      const reset=missing?"":weekly?(right?"4天":"5天15小时"):(right?"3小时":"1小时");
      const row={period:weekly?"7天":"5小时",reset,sharedGroup:source==="Antigravity"?"Gemini":""};
      const value=kind==="tokens"||kind==="cost"?metric(kind,right)[0]:missing?"暂无":kind==="reset"?reset:part+"%";
      const title=sideCaption(o,key,source,row,right?{waiting:1}:{running:1,completed:1});
      return mark(x,source,part)+text(x+44,20,kind==="reset"?13:16,value)+
        text(x+44,36,Math.min(11,69/captionWidth(title)),title,true);
    };
    const column=(x,key)=>{
      const [value,tag]=metric(key);
      const label=key==="rate"?tag:key==="reset"?"距重置":key==="tokens"?"今日Token":key==="cost"?"今日折算":tag+"剩余";
      return text(x,20,16,value,false,"middle")+text(x,37,12,label,true,"middle");
    };
    let body="";
    if(dual){
      body=dualSide(0,main,"dualLeft",false)+dualSide(304,other,"dualRight",true);
      if(mode!=="number")body+=wave(122,mode==="curve"?296:223);
      if(mode==="number")body+=column(209,"rate");
      if(mode==="both")body+=text(234,20,16,"7,600")+text(234,36,10,"总速率 Token/s",true);
    }else{
      const focus=first==="rate"&&mode!=="number";
      const name=main==="Claude Code"?"Claude":main;
      body=mark(0,main,76)+text(47,focus?20:28,name==="Antigravity"?12:14,name);
      if(!rate||mode==="number")body+=column(190,first)+column(344,last);
      else{
        const [value,tag]=metric(last);
        body+=focus?text(47,36,12,tag+" "+value,true):column(154,first);
        body+=wave(focus?140:198,mode==="curve"?406:328);
        if(mode==="both")body+=text(341,21,18,"7,600")+text(341,36,11,"总速率 Token/s",true);
      }
    }
    if(o.locked)body+=' <path d="M429 21v-3a4 4 0 0 1 8 0v3" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="427" y="20" width="12" height="10" rx="2" fill="currentColor"/>';
    const state=signals?(dual?"，主工具正在运行且有对话完成，第二个工具等待回复":"，主工具正在运行"):"";
    return `<svg viewBox="0 0 454 46" role="img" aria-label="${dual?"双工具":"单工具"}悬浮窗布局示例${state}">
      <defs><linearGradient id="desktop-fade" x2="0" y2="1">
        <stop stop-color="currentColor" stop-opacity=".46"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient>
        <radialGradient id="desktop-halo">
          <stop stop-color="currentColor" stop-opacity=".15"/><stop offset=".73" stop-color="currentColor" stop-opacity=".76"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/>
        </radialGradient></defs>
      <rect x="2" y="2" width="450" height="42" rx="21" fill="var(--meter-panel)" stroke="var(--meter-line)"/>${body}</svg>`;
  }

  function paintLayout(box){
    const o=host.options;
    if(!layoutView)layoutView=Object.hasOwn(tools,o.peer)?"dual":"single";
    const dual=layoutView==="dual",rate=o.first==="rate"||o.last==="rate";
    for(const group of box.querySelectorAll("[data-view-fields]"))group.hidden=group.dataset.viewFields!==layoutView;
    for(const input of box.querySelectorAll("input[data-caption-text]")){
      const key=input.dataset.captionText;
      input.parentElement.hidden=o[key.replace(/Text$/,"Caption")]!=="custom";
      if(document.activeElement!==input)input.value=shortText(o[key]);
      input.nextElementSibling.textContent=Array.from(input.value).length+"/6";
    }
    box.querySelector('[data-view-fields="single"] .desktop-rate').hidden=!rate;
    for(const button of box.querySelectorAll("button[data-choice]")){
      const key=button.dataset.choice;
      button.setAttribute("aria-pressed",String(button.value===(key==="view"?layoutView:o[key]||"both")));
    }
    const sample=box.querySelector("#desktop-preview");
    sample.dataset.face=o.face||"auto";
    sample.innerHTML=sampleStrip(o,dual);
    // A fallback font can make even a short label wider than the side slot.
    if(dual)for(const label of box.querySelectorAll('#desktop-preview text[y="36"]')){
      if(label.getComputedTextLength()>70){
        label.setAttribute("textLength","70");
        label.setAttribute("lengthAdjust","spacingAndGlyphs");
      }
    }
    box.querySelector("#desktop-pair-hint").textContent=o.peer==="none"
      ?"当前仅显示主工具。把第二个工具改为自动识别或指定工具，即可并排显示。"
      :o.peer==="auto"?"近60秒内有两个工具入账时自动并排显示。":"已指定第二个工具，悬浮窗将始终并排显示。";
    const hint=box.querySelector("#desktop-layout-hint");
    if(!dual)hint.textContent=rate?"总速率汇总所有工具，今日用量和费用只统计主工具。":"将任一项设为总速率，即可选择曲线或数字。";
    else if([o.dualLeft,o.dualRight].includes("second"))
      hint.textContent="“另一周期额度”自动显示第二个周期。要指定7天或5小时，请先改选“剩余额度”。";
    else if(weeklyOnly()&&((o.tool==="Codex"&&o.dualLeftPeriod==="five")||(o.peer==="Codex"&&o.dualRightPeriod==="five")))
      hint.textContent="Codex已开启“仅看周额度”。如需查看5小时额度，请先在“订阅额度”中取消勾选。";
    else hint.textContent="额度周期决定圆环、剩余额度和重置时间。没有对应额度时显示“暂无”。";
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
      const on=key==="startup"?host.startup:host.options[key]??(key==="signals"||key==="signalMotion");
      button.setAttribute("aria-checked",String(!!on));
      if(key==="signalMotion"||key==="signalSound")button.disabled=host.options.signals===false;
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
      select.value=host.options[key]??(key==="lowQuota"?10:Object.keys(options)[0]);
      if(key==="lowQuota")select.setAttribute("aria-describedby","desktop-low-help");
      if(key.endsWith("Period")){
        select.disabled=host.options[key.slice(0,-6)]==="second";
        if(select.disabled)select.value="auto";
      }
      if(key==="tool"||key==="peer"){
        const other=host.options[key==="tool"?"peer":"tool"];
        for(const opt of select.options)opt.disabled=opt.value!=="auto"&&opt.value===other;
      }
      if(key==="last")for(const opt of select.options)opt.disabled=opt.value===host.options.first;
    }
    for(const button of box.querySelectorAll("[data-preview-tone]"))
      button.disabled=host.options[button.dataset.previewTone]==="silent";
    box.querySelector(".desktop-low-ring").classList.toggle("off",Number(host.options.lowQuota)===0);
    const soundHint=box.querySelector("#desktop-signalSound-help");
    soundHint.textContent=host.options.signals===false?"开启运行提醒后可自动播放。现在也可以试听。":
      host.options.askTone==="silent"&&host.options.doneTone==="silent"?"两种提醒都已设为静音。":
      "悬浮窗显示时播放。关闭后仍可试听。";
    paintLayout(box);
    const selected=host.options.preset||"top-right";
    $("desktop-anchor").textContent=anchors[selected]||"自定义位置";
    for(const el of box.querySelectorAll(".desktop-map button"))el.setAttribute("aria-pressed",String(el.dataset.preset===selected));
    const conflict=box.querySelector(".desktop-conflict");
    conflict.textContent=host.keyConflict?host.keyConflict+"已被占用，其他可用快捷键仍然生效。":"";
    if(typeof StudioInsights!=="undefined")StudioInsights.settingsNav?.();
  }

  // A tiny ledger roll-up keyed by tool & revision. The date in the main
  // window can be historical; this view must always follow today's activity.
  let cache=null,pending=false,retryAt=0,refreshId=0;
  // While minimized, keep the strip and tray current without downloading and
  // re-rendering the entire dashboard on every committed metering batch.
  let deferredChange=0;
  function deferUsage(change){
    if(!host?.hidden || !host.options.floating)return false;
    deferredChange=Math.max(deferredChange,change);
    return true;
  }
  function activity({sourceName:source,windows,peerName}){
    const {floating,locked,first="quota",last="smart",dualLeft,dualRight}=host.options;
    if(!floating)return null;
    const day=localDate(), change=Math.max(deferredChange,state.data?.status?.changeId||0);
    const daily=key=>key==="tokens"||key==="cost";
    const peer=peerName&&daily(dualRight)?peerName:"";
    const current=cache?.source===source&&cache.day===day&&cache.peer===peer?cache:null;
    // Locked strips cannot expand. Skip the ledger when no daily field is visible.
    const period=windows[0];
    const smartQuota=period&&period.value!=="—"&&
      (first!=="quota"||period.reset||(windows[1]&&windows[1].value!=="—"));
    const showDaily=peerName?daily(dualLeft)||!!peer:daily(first)||daily(last)||(last==="smart"&&!smartQuota);
    if(!host.hidden&&locked&&!showDaily)return current?.data;
    const now=Date.now();
    const stale=!current||(current.change!==change&&(host.hidden||showDaily||now-current.stamp>=5000));
    if(stale&&!pending&&now>=retryAt){
      pending=true;
      const id=refreshId;
      get("/api/desktop-activity?source="+encodeURIComponent(source)+(peer?"&peer="+encodeURIComponent(peer):"")+(host.hidden?"&totals=1":""))
        .then(data=>{if(id===refreshId)cache={source,peer,day,change,stamp:now,data};})
        .catch(()=>{if(id===refreshId){retryAt=Date.now()+15000;cache=null;}})
        .finally(()=>{pending=false;update();});
    }
    return current?.data;
  }

  let stableMain="",stablePeer="";
  function desktopPair(){
    const requested=host.options.tool||"auto", other=host.options.peer||"auto";
    const active=InfiniteBoost.desktopModels().filter(x=>Object.hasOwn(menus.tool[1],x.source));
    const signals=InfiniteBoost.desktopSignals?.()||{};
    const engaged=host.options.signals===false?[]:Object.keys(signals).filter(x=>Object.hasOwn(menus.tool[1],x));
    const names=[...new Set([...engaged,...active.map(x=>x.source)])];
    // Keep the sides stable while both are active. An idle tool that still
    // contributes to the 60s history should not hide a new live conversation.
    const choicesFor=exclude=>{
      const busy=engaged.filter(x=>x!==exclude);
      return busy.length?busy:names.filter(x=>x!==exclude);
    };
    const preferred=StudioInsights.desktopQuota(requested);
    let main=preferred.sourceName;
    if(requested==="auto"){
      const choices=other==="auto"&&engaged.length<2?names:choicesFor(other);
      main=choices.includes(stableMain)?stableMain:choices.includes(main)?main:
        choices[0]||(main!==other?main:other==="Codex"?"Antigravity":"Codex");
    }
    stableMain=main;
    const candidates=choicesFor(main);
    const next=other==="auto"?(candidates.includes(stablePeer)?stablePeer:candidates[0]):other;
    const o=host.options;
    const peer=next&&next!=="none"&&next!==main?StudioInsights.desktopQuota(next,cycleFor(o,"dualRight")):null;
    // Apply side-specific cycles only once a second source is actually visible.
    const cycle=peer?cycleFor(o,"dualLeft"):"auto";
    const sub=main===preferred.sourceName&&cycle==="auto"?preferred:StudioInsights.desktopQuota(main,cycle);
    stablePeer=peer?.sourceName||"";
    const label=(key,data)=>peer?sideCaption(o,key,data.sourceName,data.windows[o[key]==="second"?1:0],signals[data.sourceName]):"";
    const alt=peer?.windows[0];
    const models=active.filter(x=>x.source===main);
    const shared=!peer&&other!=="none"&&models.length>1&&!!sub.windows[0]&&
      (main==="Codex"||main==="Claude Code"||main==="Antigravity"&&(models.every(x=>/^gemini/i.test(x.model))||models.every(x=>/^(?:claude|gpt)/i.test(x.model))));
    const safe=record=>record&&/^[\p{L}\p{N} ._()+-]{1,100}$/u.test(record.model)?record.model.slice(0,40):"";
    return {...sub,peerName:stablePeer,peerWindows:peer?.windows||[],peerFreshness:peer?.freshness||"",
      leftLabel:label("dualLeft",sub),rightLabel:label("dualRight",peer),
      activity:signals[main]||{},peerActivity:signals[stablePeer]||{},
      peerQuota:alt?.value||"—",peerReset:alt?.reset||"",
      peerPeriod:alt?.period||"",mainModel:safe(models[0]),shared,
      peerModel:safe(peer?active.find(x=>x.source===stablePeer):shared?models[1]:null)};
  }

  let resumingUntil=0;
  function update(){
    if(!host)return;
    const d=state.data;
    const sub=desktopPair();
    const theme=StudioInsights.desktopTheme();
    const explicit=host.options.face;
    const panel=explicit==="light"?"#f9f8fb":explicit==="dark"?"#252229":theme.panel;
    const bg=explicit==="light"?"#f2f1f6":explicit==="dark"?"#19171d":theme.bg;
    const info=activity(sub), today=info?.today, peerToday=info?.peerToday;
    // Keep the last native reading visible until the new dashboard has caught up.
    if(resumingUntil&&host.options.floating&&Date.now()<resumingUntil&&
       (!InfiniteBoost.sampled||!info||!d||!quotaReady))return;
    resumingUntil=0;
    const t=(host.hidden&&cache?.change>=(d?.status?.changeId??-1)?info?.todayTotals:null)
      ?? d?.todayTotals ?? (d?.date===localDate()?d?.totals:null);
    const {floating,first,last,singleRate,dualRate}=host.options;
    const showRate=floating&&(sub.peerName?dualRate!=="number":
      singleRate!=="number"&&(first==="rate"||last==="rate"));
    const reading=JSON.stringify({
      ...InfiniteBoost.desktopReading(showRate),...sub,
      bg,panel,accent:theme.accent,
      toolTokens:today?shortValue(today.tokens):"—",
      toolCost:today?(partial(today)?"小计 ":"")+displayCost(today):"—",
      peerTokens:peerToday?shortValue(peerToday.tokens):"—",
      peerCost:peerToday?(partial(peerToday)?"小计 ":"")+displayCost(peerToday):"—",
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

  // A dialog or unsubmitted edit is more valuable than reclaiming the page.
  // Keep all return state in the native window only, never on disk.
  const viewFields=["followToday","date","windowEnd","days","metric","period","company","source","model"];
  function prepareSleep(){
    if(!host?.hidden||document.querySelector("dialog[open]:not(#whats-new)"))return null;
    for(const field of document.querySelectorAll("textarea,input:not([type=checkbox]):not([type=range]):not([type=hidden])")){
      if(field.id!=="date"&&!field.dataset.captionText&&field.dataset.edited==="1"&&field.value!==field.defaultValue)return null;
    }
    const fields=Object.fromEntries(viewFields.map(k=>[k,state[k]]));
    const context=JSON.stringify({fields,y:window.scrollY,top:$("main").scrollTop});
    if(context.length>1600)return null;
    return {view:state.view,context,monitor:InfiniteBoost.handoff()};
  }
  function resumeView(saved){
    stableMain=saved.main||"";stablePeer=saved.peer||"";
    resumingUntil=Date.now()+4000;
    if(!saved.context)return;
    const {fields,y,top}=JSON.parse(saved.context);
    for(const key of viewFields)if(typeof fields[key]===typeof state[key])state[key]=fields[key];
    if(state.followToday)state.date=state.windowEnd=localDate();
    const view=state.view;
    load().then(()=>requestAnimationFrame(()=>{
      if(state.view===view){if(top)$("main").scrollTop=top;if(y)window.scrollTo(0,y);}
    }));
  }
  let quotaReady=false;
  function sync(message){
    const reloadQuota=!host||host.options.floating!==message.options.floating||host.hidden!==message.hidden;
    const restored=host?.hidden&&!message.hidden;
    host=message;
    if(message.resume)resumeView(message.resume);
    if(restored){
      if(deferredChange>(state.data?.status?.changeId??0)||state.data?.today!==localDate())load();
      deferredChange=0;
    }
    window.TokenStartup?.desktop(host.hidden);
    const toggleButton=$("desktop-toggle")||createButton();
    const show=host.options.floating;
    const action=show?"隐藏悬浮窗":"显示悬浮窗";
    toggleButton.setAttribute("aria-pressed",String(show));
    toggleButton.setAttribute("aria-label",action);
    toggleButton.title=action+(host.options.hotkeys&&!host.keyConflict.includes("Ctrl+Alt+T")?"  Ctrl+Alt+T":"");
    InfiniteBoost.desktopMode(show,host.hidden,message.monitor);
    if(message.resume&&message.boost)InfiniteBoost.setActive(true,true);
    mount();
    if(reloadQuota){
      lastReading="";
      lastQuota=Date.now();
      const request=StudioInsights.loadQuota();
      if(message.resume)Promise.resolve(request).finally(()=>{quotaReady=true;update();});
    }
    update();
  }

  document.addEventListener("click",e=>{
    const choiceButton=e.target.closest("#desktop-options button[data-choice]");
    if(host&&choiceButton){
      const key=choiceButton.dataset.choice;
      if(key==="view"){
        layoutView=choiceButton.value;
        paintLayout(choiceButton.closest("#desktop-options"));
      }else if(choiceButton.getAttribute("aria-pressed")!=="true")send(key+":"+choiceButton.value);
      return;
    }
    const preview=e.target.closest("button[data-preview-tone]");
    if(host&&preview&&!preview.disabled){
      send("previewTone:"+(preview.dataset.previewTone==="askTone"?"ask":"done"));
      return;
    }
    const anchor=e.target.closest(".desktop-map button");
    if(host&&anchor){send("preset:"+anchor.dataset.preset);return;}
    const el=e.target.closest("button[data-desk]");
    if(!host||!el)return;
    const key=el.dataset.desk;
    if(key==="position"){send("position");toast("悬浮窗已重置到屏幕右上方");return;}
    send(key==="floating"?"toggle":key+":"+(el.getAttribute("aria-checked")==="true"?"0":"1"));
  });
  function editCaption(e){
    const input=e.target,key=input.dataset?.captionText;
    if(!host||e.isComposing||!["dualLeftText","dualRightText"].includes(key))return;
    const value=shortText(input.value);
    if(input.value!==value)input.value=value;
    input.nextElementSibling.textContent=Array.from(value).length+"/6";
    if(value.trim()===(host.options[key]||""))return;
    host.options[key]=value.trim();
    paintLayout(input.closest("#desktop-options"));
    send(key+":"+value.trim());
  }
  document.addEventListener("compositionend",editCaption);
  document.addEventListener("input",e=>{
    if(e.isTrusted&&e.target.dataset)e.target.dataset.edited="1";
    editCaption(e);
    if(Object.hasOwn(sizes,e.target.dataset.desk))e.target.nextElementSibling.textContent=e.target.value+"%";
  });
  document.addEventListener("change",e=>{
    if(e.target.matches("#desktop-options select[data-name]")&&!e.target.selectedOptions[0]?.disabled){
      if(e.target.dataset.name==="peer"&&e.target.value!=="auto")layoutView=e.target.value==="none"?"single":"dual";
      send(e.target.dataset.name+":"+e.target.value);
    }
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
      requestAnimationFrame(()=>StudioInsights.focusSettings("desktop-options"));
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
  window.InfiniteDesktop={update,mount,deferUsage,prepareSleep,get hidden(){return !!host?.hidden;},importQuota:()=>send("import-quota")};
  send("ready");
})();
