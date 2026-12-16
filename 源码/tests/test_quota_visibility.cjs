// node --test tests/test_quota_visibility.cjs
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const script = name => readFileSync(join(__dirname, "../web/"+name+".js"),"utf8");
const now = Math.floor(Date.now()/1000);
const daily = {provider:"Codex", unit:"%", window:"5小时额度", observedAt:now-200, origin:"local",
  resetAt:now+200, remaining:72};
const weekly = {...daily,window:"7天额度",remaining:92,resetAt:now+86400};
const ag = {...daily,provider:"Antigravity",origin:"ag-app",window:"Gemini · 5小时额度",
  sharedGroup:"Gemini",remaining:100,resetAt:null};

async function load(windows,prefs={},extras={},activity=null){
  const providers = [...new Set(windows.map(w=>w.provider))];
  const document = {querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}};
  const window = {addEventListener(){},InfiniteBoost:{active:true}};
  const context = {prefs,document,window,matchMedia:()=>({addEventListener(){}}),
    get:async()=>({providers,windows}),setInterval(){},setTimeout(){},clearTimeout(){},...extras};
  const api = runInNewContext([script("quota-pace"),script("insights"),
    "if(activity)QuotaPace.observe(activity); StudioInsights;"].join("\n"),{...context,activity});
  await api.loadQuota(true);
  return api;
}

test("the strip flags an old Codex snapshot without claiming the latest log scan refreshed it",async()=>{
  const api=await load([{...weekly,remaining:55,observedAt:now-39660},ag]);
  const row=api.desktopQuota("Codex");
  assert.equal(row.quota,"55.00%");
  assert.equal(row.windows[0].stale,true);
  assert.match(row.provider,/旧快照/);
  assert.equal(api.desktopQuota("Antigravity").windows[0].stale,false);
});

test("the clock uses the reading time in Beijing, including the prior day, and clears after a new sample",async()=>{
  const stamp=Date.parse("2026-12-16T00:30:00+08:00")/1000;
  const clock=class extends Date{static now(){return stamp*1000;}};
  const lines=[{...weekly,observedAt:stamp-3600,resetAt:stamp+86400},
    {...daily,observedAt:stamp-901,resetAt:stamp+7200}];
  const api=await load(lines,{},{Date:clock});
  const rows=api.desktopQuota("Codex","week").windows;
  assert.equal(rows[0].syncTime,"12/15 23:30");
  assert.equal(rows[1].syncTime,"00:14");
  const fresh=await load([{...lines[0],observedAt:stamp-900}],{},{Date:clock});
  const current=fresh.desktopQuota("Codex").windows[0];
  assert.equal(current.stale,false);
  assert.equal(current.syncTime,"");
});

test("warning freshness is per quota period, including Antigravity and a real zero",async()=>{
  const clock=class extends Date{static now(){return now*1000;}};
  const api=await load([{...ag,observedAt:now-900,remaining:0},
    {...ag,window:"Gemini · 7天额度",observedAt:now-901,remaining:7}],{},{Date:clock});
  const five=api.desktopQuota("Antigravity","five").windows[0];
  const week=api.desktopQuota("Antigravity","week").windows[0];
  assert.equal(five.value,"0.00%");
  assert.equal(five.aged,false);
  assert.equal(week.aged,true);
});

test("Codex plan reading starts a new weekly cycle and never guesses a missing reset",async()=>{
  const panel={...weekly,origin:"codex-app",remaining:100,resetAt:null,observedAt:now-1};
  const row=(await load([panel])).desktopQuota("Codex");
  assert.equal(row.windows[0].stale,false);
  assert.equal(row.quota,"100.00%");
  assert.equal(row.windows[0].reset,"");
  assert.match(row.freshness,/桌面/);
  const expired=(await load([{...panel,observedAt:now-604801}])).desktopQuota("Codex");
  assert.equal(expired.quota,"—");
  const reset=(await load([{...panel,resetAt:now-1}])).desktopQuota("Codex");
  assert.equal(reset.quota,"—");
});

test("obsolete local Codex short windows disappear without hiding other subscriptions",async()=>{
  const rows = Object.freeze([{...daily,resetAt:now-1},weekly,ag]);
  const api = await load(rows);
  assert.deepEqual(Array.from(api.desktopTools()),["Codex","Antigravity"]);
  const codex = api.desktopQuota("Codex");
  assert.equal(codex.windows.length,1);
  assert.equal(codex.quota,"92.00%");
  assert.equal(codex.windows[0].period,"7天");
  const gemini = api.desktopQuota("Antigravity");
  assert.equal(gemini.windows.length,1);
  assert.equal(gemini.windows[0].sharedGroup,"Gemini");
  assert.equal(gemini.windows[0].value,"100.00%");
  assert.equal(gemini.windows[0].reset,"");
  assert.equal(rows.length,3);
});

test("per-ledger weekly preference affects Codex alone and can be turned off",async()=>{
  const pref = {codexWeeklyOnly:true};
  const api = await load([weekly,daily,ag,{...daily,provider:"Claude Code"}],pref);
  assert.equal(api.desktopQuota("Codex").quota,"92.00%");
  assert.equal(api.desktopQuota("Codex").windows.length,1);
  assert.equal(api.desktopQuota("Claude Code").quota,"72.00%");
  assert.equal(api.desktopQuota("Antigravity").quota,"100.00%");
  pref.codexWeeklyOnly=false;
  assert.equal(api.desktopQuota("Codex").windows.length,2);
  assert.equal(api.desktopQuota("Codex").quota,"72.00%");
});

test("explicit cycles select by period before truncation, preserving each record's date and source",async()=>{
  const rows=Object.freeze([{...weekly,origin:"codex-app",observedAt:now-1800},
    {...daily,remaining:0},{...daily,remaining:3,window:"消费额度"}]);
  const api=await load(rows);
  const week=api.desktopQuota("Codex","week");
  assert.equal(week.quota,"92.00%");
  assert.equal(week.provider,"Codex · 7天 · 旧快照");
  assert.match(week.freshness,/桌面.*较早/);
  assert.equal(week.windows[0].stale,true);
  assert.match(week.windows[0].reset,/1天/);
  assert.equal(week.windows[1].value,"0.00%");
  const five=api.desktopQuota("Codex","five");
  assert.equal(five.quota,"0.00%");
  assert.equal(five.provider,"Codex · 5小时");
  assert.match(five.freshness,/快照/);
  assert.equal(five.windows[0].stale,false);
  assert.match(five.windows[0].reset,/4分/);
  assert.equal(five.windows[1].value,"92.00%");
  assert.deepEqual(api.desktopQuota("Codex","auto"),api.desktopQuota("Codex"));
  assert.equal(api.desktopQuota("Codex").quota,"0.00%");
});

test("hidden, expired and absent cycles stay missing and never inherit percentage, reset or freshness",async()=>{
  const hidden=await load([weekly,daily,ag],{codexWeeklyOnly:true});
  const expired=await load([weekly,{...daily,resetAt:now-1,remaining:1},ag]);
  const absent=await load([weekly,ag]);
  for(const api of [hidden,expired,absent]){
    const data=api.desktopQuota("Codex","five");
    assert.equal(data.quota,"—");
    assert.equal(data.provider,"Codex · 5小时");
    assert.equal(data.freshness,"暂无额度快照");
    assert.deepEqual({...data.windows[0]},{period:"5小时",value:"—",reset:"",sharedGroup:"",missing:true,stale:false});
    assert.equal(data.windows[1].value,"92.00%");
    const none=api.desktopQuota("Claude Code","week");
    assert.equal(none.windows.length,1);
    assert.equal(none.windows[0].missing,true);
    assert.equal(none.quota,"—");
  }
});

test("fixed cycle stays within the active Antigravity pool even if only the other pool reports it",async()=>{
  const active=[{source:"Antigravity",model:"gemini-4-hydrogen"}];
  const extras={window:{addEventListener(){},InfiniteBoost:{active:true,desktopModels:()=>active}}};
  const claude={...ag,window:"Claude与GPT · 7天额度",sharedGroup:"Claude与GPT",remaining:31};
  const api=await load([ag,claude],{},extras);
  const missing=api.desktopQuota("Antigravity","week");
  assert.equal(missing.windows[0].missing,true);
  assert.equal(missing.windows[0].sharedGroup,"Gemini");
  assert.equal(missing.windows[1].value,"100.00%");
  const unavailable=(await load([claude],{},extras)).desktopQuota("Antigravity","week");
  assert.equal(unavailable.quota,"—");
  assert.equal(unavailable.windows.length,1);
  const manual=await load([{...claude,origin:"manual",sharedGroup:undefined}],{},extras);
  assert.equal(manual.desktopQuota("Antigravity","week").quota,"—");
  active[0].model="claude-sonnet-4-6";
  assert.equal(manual.desktopQuota("Antigravity","week").quota,"31.00%");
  const matching=api.desktopQuota("Antigravity","week");
  assert.equal(matching.quota,"31.00%");
  assert.equal(matching.windows[0].period,"Claude与GPT · 7天");
  assert.equal(matching.windows.length,1);
  active.length=0;
  assert.equal(api.desktopQuota("Antigravity","five").windows.length,1);
});

test("fixed weekly aliases preserve the correct Boost estimate rather than the limiting balance",async()=>{
  const activity={started:now-1,sources:["Codex"],second:now-1,
    points:[{second:now-1,models:[{source:"Codex",tokens:9}]}]};
  const api=await load([daily,{...weekly,window:"每周限额",ratePerSecond:.04}],{}, {},activity);
  assert.equal(api.desktopQuota("Codex","week").quota,"≈91.96%");
  assert.equal(api.desktopQuota("Codex","five").quota,"≈71.99%");
  assert.equal(api.desktopQuota("Codex","week").quota,"≈91.96%");
});

test("when no weekly reading exists, Codex never borrows another provider's value",async()=>{
  const api=await load([daily,ag],{codexWeeklyOnly:true});
  assert.equal(api.desktopQuota("Codex").quota,"—");
  assert.equal(api.desktopQuota("auto").sourceName,"Antigravity");
});

test("an undated Gemini snapshot cannot outlive its window when refresh is offline",async()=>{
  const stale={...ag,origin:"ag-image",observedAt:now-18001};
  const api=await load([stale,{...stale,window:"Gemini · 7天额度"}]);
  const windows=api.desktopQuota("Antigravity").windows;
  assert.equal(windows.length,1);
  assert.equal(windows[0].period,"Gemini · 7天");
  assert.equal(windows[0].reset,"");
});

test("shared App and imported group snapshots cannot drift from unrelated local usage",async()=>{
  const pace=runInNewContext(script("quota-pace")+"\nQuotaPace;");
  const second=now-1;
  pace.observe({started:second,sources:["Antigravity"],points:[{second,models:[{source:"Antigravity", tokens:100}]}],second});
  for(const origin of ["ag-app","ag-image"]){
    const row={...ag,origin,ratePerSecond:2};
    assert.equal(pace.percent(row,now).value,100);
    assert.equal(pace.estimate(row,now).seconds,null);
  }
});

test("OCR preview requires confirmation, never displays incidental text, and submits once",async()=>{
  const dialog={showModal(){this.open=true;},close(){this.open=false;this.onclose();}};
  const cancel={},save={},status={},readings={replaceChildren(){this.innerHTML="";}};
  const fields={"si-ag-import":dialog,"si-ag-cancel":cancel,"si-ag-save":save,
    "si-ag-response":status,"si-ag-readings":readings};
  const document={getElementById:id=>fields[id],querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}};
  const rows=[{...ag,origin:"ag-image",window:"Gemini · 7天额度",remaining:96,resetAt:now+604800,resetEstimated:true},
    {...ag,origin:"ag-image"}];
  const requests=[];
  const fetch=async(url,request)=>{
    requests.push({url,...request});
    assert.equal(request.method,"POST");
    assert.equal(request.headers["X-Infinite-Token"],"1");
    if(JSON.parse(request.body).text==="incomplete")return {ok:false,json:()=>({error:"识别不完整"})};
    return {ok:true,json:()=>url.endsWith("/preview")?{rows}:{providers:["Antigravity"],windows:rows}};
  };
  const api=await load([],{}, {document,fetch,AbortSignal,esc:String,toast(){}});
  await api.confirmAgImage("incomplete",now);
  assert.equal(save.disabled,true);
  assert.equal(status.textContent,"识别不完整");
  cancel.onclick();
  await api.confirmAgImage("unrelated private input",now);
  assert(!readings.innerHTML.includes("private"));
  assert.match(readings.innerHTML,/剩余 96%/);
  assert.match(readings.innerHTML,/未显示重置时间/);
  cancel.onclick();
  assert.equal(api.desktopQuota("Antigravity").windows.length,0);
  await api.confirmAgImage("second",now);
  await Promise.all([save.onclick(),save.onclick()]);
  assert.deepEqual(requests.map(r=>r.url),[...Array(3).fill("/api/quotas/image/preview"),"/api/quotas/image"]);
  assert.equal(requests[2].body,requests[3].body);
  assert.equal(dialog.open,false);
  assert.equal(api.desktopQuota("Antigravity").windows.length,2);
});

test("multi-pool Antigravity snapshots follow the active model family and allow four-window screenshot import",async()=>{
  const claude={...ag,window:"Claude与GPT · 5小时额度",sharedGroup:"Claude与GPT",remaining:25};
  const claudeWeekly={...ag,window:"Claude与GPT · 7天额度",sharedGroup:"Claude与GPT",remaining:80};
  const active=[{source:"Antigravity",model:"gemini-4-hydrogen",second:now}];
  const api=await load([claude,claudeWeekly,ag,{...ag,window:"Gemini · 7天额度",remaining:95}],{},{
    window:{addEventListener(){},InfiniteBoost:{active:true,desktopModels:()=>active}}
  });
  const chosen=api.desktopQuota("Antigravity");
  assert.equal(chosen.windows.length,2);
  assert.equal(chosen.windows[0].sharedGroup,"Gemini");
  active[0]={source:"Antigravity",model:"claude-sonnet-4-6",second:now};
  assert.equal(api.desktopQuota("Antigravity").windows[0].sharedGroup,"Claude与GPT");
  assert.equal(api.desktopQuota("Antigravity").quota,"25.00%");
});
