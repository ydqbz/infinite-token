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

async function load(windows,prefs={},extras={}){
  const providers = [...new Set(windows.map(w=>w.provider))];
  const document = {querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}};
  const window = {addEventListener(){},InfiniteBoost:{active:true}};
  const context = {prefs,document,window,matchMedia:()=>({addEventListener(){}}),
    get:async()=>({providers,windows}),setInterval(){},setTimeout(){},clearTimeout(){},...extras};
  const api = runInNewContext([script("quota-pace"),script("insights"),"StudioInsights;"].join("\n"),context);
  await api.loadQuota(true);
  return api;
}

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
