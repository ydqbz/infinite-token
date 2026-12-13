"use strict";
const dayString=d=>d.toISOString().slice(0,10);
function shiftDay(s,n){const d=new Date(s+"T12:00:00Z");d.setUTCDate(d.getUTCDate()+n);return dayString(d);}
let month="",calendarFocus="",prefs={},closing=false,closeTimer,rootRequest=0;
function updateDateMeta(d){
 const actual=d.today||localDate(),t=d.todayTotals||(actual===d.date?d.totals:null);
 $("open-calendar").textContent=d.date.replaceAll("-"," / ");
 $("next-date").disabled=d.date>=actual;$("today").disabled=state.followToday;
 $("today-summary").innerHTML=`<div><b>今日累计</b><time>${esc(actual.slice(5).replace("-"," / "))}</time></div><div><span>用量</span><strong>${t?shortValue(t.tokens):"—"}</strong></div><div><span>${t&&partial(t)?"已计价小计":"API折算"}</span><strong>${t?esc(displayCost(t)):"—"}</strong></div>`;
 if(!$("calendar").hidden)paintCalendar();
}
function paintCalendar(){
 const focus=focusKey(document.activeElement),restore=$("calendar").contains(document.activeElement);
 const d=new Date(month+"-01T12:00Z"),start=shiftDay(month+"-01",-((d.getUTCDay()+6)%7));
 const recordSet=new Set(list(state.data?.history).map(r=>r.date)),today=state.data?.today||localDate();
 const dayButtons=Array.from({length:42},(_,i)=>{
  const s=shiftDay(start,i),tag=s===state.date?"已选日期":"",rec=recordSet.has(s);
  return `<button type="button" data-calendar-day="${s}" class="${s.slice(0,7)!==month?"outside ":""}${s===today?"now ":""}${rec?"record ":""}${s===state.date?"chosen":""}" ${s>today?"disabled":""} aria-label="${s} ${rec?"有用量记录":""}${tag}" aria-pressed="${s===state.date}">${Number(s.slice(8))}</button>`;
 }).join("");
 $("calendar").innerHTML=`<div class="cal-head">${btn("‹",'data-month-step="-1" aria-label="上个月"',"tiny")}<label><span class="sr-only">跳转年月</span><input type="month" id="cal-month" min="0001-01" max="${today.slice(0,7)}" value="${month}"></label>${btn("›",`data-month-step="1" aria-label="下个月" ${month>=today.slice(0,7)?"disabled":""}`,"tiny")}</div><div class="cal-grid">${"一二三四五六日".split("").map(x=>`<small>${x}</small>`).join("")}${dayButtons}</div><div class="cal-foot"><span>● 有用量记录</span>${btn("回到今天",'data-action="cal-today"')}</div>`;
 if(restore&&focus)$("calendar").querySelector(focus)?.focus({preventScroll:true});
}
function calendar(open){
 $("calendar").hidden=!open;$("open-calendar").setAttribute("aria-expanded",String(open));
 if(open){month=(state.date||localDate()).slice(0,7);paintCalendar();$("calendar").querySelector(".chosen")?.focus();}
}
function closeCal(focus=true){if(!$("calendar").hidden){calendar(false);if(focus)$("open-calendar").focus();}}
function savePreference(update,{keepalive=false}={}){
 Object.assign(prefs,update);
 prefWriteQueue=prefWriteQueue.catch(()=>{}).then(()=>get("/api/preferences",{method:"POST",keepalive,headers:{"Content-Type":"application/json","X-Infinite-Token":"1"},body:JSON.stringify(update)})).catch(()=>toast("偏好保存失败"));
}
let prefWriteQueue=Promise.resolve();
let prefsReady;
function setDrawerSize(w,h){
 const drawer=$("drawer");
 drawer.style.setProperty("--drawer-width",`${Math.round(Math.min(innerWidth-16,Math.max(Math.min(innerWidth-16,340),w)))}px`);
 drawer.style.setProperty("--drawer-height",`${Math.round(Math.min(innerHeight-16,Math.max(Math.min(innerHeight-16,240),h)))}px`);
}
function redrawSize(){setDrawerSize(Number(prefs.drawerWidth)||594,Number(prefs.drawerHeight)||Math.max(450,innerHeight*.79));}
function closeDrawer(){
 const d=$("drawer");if(!d.open||closing)return;
 closing=true;d.classList.add("closing");
 closeTimer=setTimeout(()=>{if(d.open)d.close();},matchMedia("(prefers-reduced-motion: reduce)").matches?0:150);
}
// WebView can focus the first link when a native window is restored. Only
// offer the skip link during keyboard traversal, including reverse Tab.
function initSkipLink(){
 const skip=document.querySelector("a.skip");
 if(!skip)return;
 document.addEventListener("keydown",e=>{
  if(e.key!=="Tab"||e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||document.querySelector("dialog[open]"))return;
  const start=e.target===document.body||e.target===document.documentElement;
  const back=e.shiftKey&&e.target===document.querySelector("#navigation button:not(:disabled)");
  if(!(start&&!e.shiftKey)&&!back)return;
  e.preventDefault();
  skip.hidden=false;
  skip.focus({preventScroll:true});
 });
 const hide=()=>{skip.hidden=true;};
 skip.addEventListener("blur",hide);
 window.addEventListener("blur",hide);
 skip.addEventListener("click",e=>{
  e.preventDefault();
  $("main").focus({preventScroll:true});
 });
}
function initControls(){
 initSkipLink();
 const dialog=$("drawer"),handle=$("resize-drawer");
 redrawSize();
 get("/assets/source-icons.json").then(icons=>{extraIcons=icons||{};if(state.view==="sources"||state.view==="flow")render();}).catch(()=>{});
 prefsReady=get("/api/preferences").then(data=>{const valid=Object.fromEntries(Object.entries(data).filter(([k])=>!(k in prefs)));Object.assign(prefs,valid);
 if([14,28,56].includes(prefs.pageSize))panels.pageSize=prefs.pageSize;StudioInsights.apply();redrawSize();if(state.data)render();
 }).catch(()=>{});
 $("open-calendar").onclick=()=>calendar($("calendar").hidden);
 $("previous-date").onclick=()=>{closeCal(false);pickDate(shiftDay(state.date,-1),true);};
 $("next-date").onclick=()=>{closeCal(false);pickDate(shiftDay(state.date,1),true);};
 $("today").onclick=()=>{closeCal(false);pickDate(state.data?.today||localDate(),true);};
 dialog.addEventListener("cancel",e=>{e.preventDefault();closeDrawer();});
 $("close-drawer").onclick=closeDrawer;
 dialog.addEventListener("close",()=>{clearTimeout(closeTimer);closing=false;rootRequest++;dialog.classList.remove("closing");});
 dialog.addEventListener("click",e=>{if(e.target!==dialog)return;const box=dialog.getBoundingClientRect();if(e.clientX<box.left||e.clientX>box.right||e.clientY<box.top||e.clientY>box.bottom)closeDrawer();});
 $("maximize-drawer").onclick=()=>{const on=dialog.classList.toggle("maximized");$("maximize-drawer").setAttribute("aria-label",on?"还原窗口":"最大化详情");$("maximize-drawer").title=on?"还原窗口":"最大化详情";};
 handle.addEventListener("pointerdown",e=>{
  if(e.button!==0||dialog.classList.contains("maximized"))return;
  const box=dialog.getBoundingClientRect(),x=e.clientX,y=e.clientY;
  handle.setPointerCapture(e.pointerId);
  const move=ev=>setDrawerSize(box.width+x-ev.clientX,box.height+ev.clientY-y);
  function end(){handle.removeEventListener("pointermove",move);handle.removeEventListener("lostpointercapture",end);const rect=dialog.getBoundingClientRect();savePreference({drawerWidth:Math.round(rect.width),drawerHeight:Math.round(rect.height)});}
  handle.addEventListener("pointermove",move);handle.addEventListener("lostpointercapture",end);
 });
 handle.addEventListener("keydown",e=>{if(!["ArrowLeft","ArrowRight","ArrowDown","ArrowUp"].includes(e.key)||dialog.classList.contains("maximized"))return;e.preventDefault();const r=dialog.getBoundingClientRect();
 setDrawerSize(r.width+(e.key==="ArrowLeft"?20:e.key==="ArrowRight"?-20:0),r.height+(e.key==="ArrowDown"?20:e.key==="ArrowUp"?-20:0));const b=dialog.getBoundingClientRect();savePreference({drawerWidth:Math.round(b.width),drawerHeight:Math.round(b.height)});});
 window.addEventListener("resize",redrawSize);
 document.addEventListener("pointerdown",e=>{if(!e.target.closest(".date-control"))closeCal(false);});
 document.addEventListener("keydown",e=>{if($("calendar").hidden)return;if(e.key==="Escape"){e.preventDefault();closeCal();return;}
 const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7}[e.key],day=e.target.dataset.calendarDay;
 if(delta&&day){e.preventDefault();const next=shiftDay(day,delta);if(next>($("date").max||localDate()))return;month=next.slice(0,7);paintCalendar();$("calendar").querySelector(`[data-calendar-day="${next}"]`)?.focus();}
 });
 document.addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;const k=b.dataset;
  if(k.calendarDay||k.action==="cal-today"){closeCal();pickDate(k.calendarDay||state.data?.today||localDate(),true);return;}
  if(k.monthStep){const d=new Date(month+"-01T12:00Z");d.setUTCMonth(d.getUTCMonth()+Number(k.monthStep));month=dayString(d).slice(0,7);paintCalendar();return;}
  if("rootEditor" in k){editRoots(k.rootEditor);return;}
  if(k.action==="save-roots"){saveRoots(b);return;}
  if(k.historyPage!==undefined)panels.page=Number(k.historyPage);
  else if(k.tool!==undefined)panels.source=k.tool;
  else if(k.price!==undefined)panels.priceModel=k.price;
  else if(k.flowBy)panels.flowBy=k.flowBy;
  else if("flowBack" in k){
   const row=document.querySelector('.flow-list [aria-pressed="true"].projectrow');
   row?.focus({preventScroll:true});row?.scrollIntoView({block:"center"});return;
  }
  else if("flowProject" in k||"flowTopModel" in k){
   if("flowProject" in k){panels.flowProject=k.flowProject;panels.flowModel=null;}
   else panels.flowTopModel=k.flowTopModel;
   render();
   const detail=$("flow-detail");
   if(detail?.querySelector(".flow-back")?.getClientRects().length){
    detail.focus({preventScroll:true});detail.scrollIntoView({block:"start"});
   }else if(detail?.getBoundingClientRect().top<0)detail.scrollIntoView({block:"start"});
   return;
  }
  else if(k.flowModel!==undefined)panels.flowModel=k.flowModel;
  else if(k.action==="flow-retry")flowState.snapshot=null;
  else return;render();
 });
 document.addEventListener("change",e=>{
 const v=e.target.value;
 if(e.target.id==="cal-month"){if(/^\d{4}-\d{2}$/.test(v)&&v<=($("date").max||localDate()).slice(0,7)){month=v;paintCalendar();}return;}
 if(e.target.id==="page-size"){panels.pageSize=Number(v);panels.page=0;savePreference({pageSize:panels.pageSize});}
 else if(e.target.id==="price-company"){panels.vendor=v;panels.family="";panels.priceModel="";}
 else if(e.target.id==="price-family"){panels.family=v;panels.priceModel="";}
 else if(e.target.id==="price-model")panels.priceModel=v;
 else if(e.target.id==="flow-days"){panels.flowDays=Number(v);panels.flowProject=panels.flowTopModel=panels.flowModel=null;}
 else return;render();
 });
 document.addEventListener("input",e=>{if(e.target.id==="price-search"){panels.search=e.target.value;panels.priceModel="";render();}});
}
async function editRoots(source){
 const request=++rootRequest;
 drawer("来源目录",'<p class="empty">正在读取目录…</p>');
 try{
 const data=await get("/api/source-roots");if(request!==rootRequest||!$("drawer").open)return;
 drawer("来源目录",`${source?`<h3>${esc(source)}</h3>`:'<label>工具名称 <input id="new-source-name" maxlength="100" placeholder="输入工具名称"></label>'}<p class="subtext">每行填写一个本机绝对路径。留空可恢复自动发现。</p><label for="source-paths">附加目录</label><textarea id="source-paths" rows="6" spellcheck="false"></textarea><p id="roots-error" role="status"></p>${btn("保存并重新扫描",`data-action="save-roots" data-root-source="${esc(source)}"`,"tiny")}`);$("source-paths").value=list(data.roots?.[source]).join("\n");
 }catch(err){if(request===rootRequest&&$("drawer").open)drawer("来源目录",`<p class="empty">${esc(err.message)}</p>`);}
}
async function saveRoots(b){
 const source=b.dataset.rootSource||$("new-source-name")?.value.trim(),paths=$("source-paths").value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
 if(!source||(!b.dataset.rootSource&&!paths.length)){$("roots-error").textContent="请填写工具名称和至少一个现有目录。";return;}
 b.disabled=true;
 try{await get("/api/source-roots",{method:"POST",headers:{"Content-Type":"application/json","X-Infinite-Token":"1"},body:JSON.stringify({source,paths})});closeDrawer();toast("已保存来源目录并安排扫描");load();}
 catch(err){b.disabled=false;if($("roots-error"))$("roots-error").textContent="保存失败，请检查路径与来源。"+err.message;}
}
