// Run with node --test tests/test_boost_meter.cjs. No desktop or user files.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const script = name => readFileSync(join(__dirname, "../web/"+name+".js"),"utf8");
const start=1000000, sources=["Codex","Antigravity"];
const codex=(tokens,model="astra")=>({source:"Codex",model,tokens,sessions:1});
const gemini=tokens=>({source:"Antigravity",model:"gemini-test",tokens,sessions:1});
const point=(offset,models=[])=>({second:start+offset,models,tokens:models.reduce((sum,m)=>sum+m.tokens,0)});
const frame=(...points)=>({started:start,sources,points:points.slice(-60),second:points.at(-1).second});
const provider={provider:"Codex",window:"7天额度",origin:"local",observedAt:start,
  unit:"%",remaining:1,ratePerSecond:1/60,rateSpan:60,resetAt:start+86400};
const weekly={provider:"Antigravity",unit:"%",observedAt:start,origin:"ag-app",
  window:"Gemini · 7天额度",sharedGroup:"Gemini",remaining:96,resetAt:start+7200};
const hourly={...weekly,window:"Gemini · 5小时额度",remaining:0,resetAt:start+3600};

// Replace only the UI entrypoints in these private test realms. The sampled
// data, rate functions, desktop selectors and quota projections are production code.
function meter(){
  const api=runInNewContext(script("boost").replace("  init();",[
    "  return {desktopModels,desktopReading,contribution,",
    "    feed(data){updateRates(data);snapshot=data;return rates.get(data.second);},",
    "    at(second){return rates.get(second);}};"
  ].join("\n")),{document:{documentElement:{}},window:{}});
  return api;
}

test("cross-tool timing doesn't recalibrate the other tool's batches",()=>{
  const main=meter(),other=meter(),combined=meter(),delayed=meter();
  const a=[],b=[],both=[],later=[];
  for(let i=0;i<90;i++){
    const cod=i%15===0?[codex(100000),codex(50000,"sol")]:[];
    const ag=i%15===1?[gemini(100)]:[];
    a.push(point(i,cod));
    b.push(point(i,ag));
    both.push(point(i,i%15===0?[...cod,gemini(100)]:[]));
    later.push(point(i,[...cod,...ag]));
    const expected=main.feed(frame(...a)).rate+other.feed(frame(...b)).rate;
    const together=combined.feed(frame(...both));
    const separate=delayed.feed(frame(...later));
    assert.ok(Math.abs(expected-separate.rate)<1e-8);
    if(i===14){
      assert.ok(separate.rate>9000);
      assert.equal(Math.round(together.rate),Math.round(separate.rate));
    }
    assert.equal(delayed.feed(frame(...later)).rate,separate.rate);
  }
  for(const samples of [both,later])
    assert.equal(samples.reduce((total,p)=>total+p.tokens,0),900600);
});

test("idle and gaps don't create actual arrivals or make lost readings zero",()=>{
  const m=meter(), points=[point(0,[codex(500)])];
  assert.ok(m.feed(frame(...points)).calibrating);
  for(let i=1;i<=26;i++)points.push(point(i));
  const idle=m.feed(frame(...points));
  assert.equal(idle.rate,0);
  assert.ok(idle.idle);
  const frameWithGap=frame(point(0,[codex(200)]),point(10,[gemini(50)]));
  assert.ok(m.feed(frameWithGap).rate>0);
  assert.equal(m.at(start+8).gap,8);
  assert.equal(m.at(start+9),undefined);
  assert.equal(m.contribution(frameWithGap.points,start,start+10,start+1).samples,0);
});

test("strip uses one shared sample per second, distinguishing idle from gaps",()=>{
  const m=meter();
  assert.equal(m.desktopReading(true).rateHistory,undefined);
  const rows=Array.from({length:40},(_,i)=>point(i));
  rows[36]=point(36,[codex(258),gemini(61)]);
  rows[37].partial=true;
  rows.splice(38,1);
  const latest=m.feed(frame(...rows));
  const read=m.desktopReading(true);
  assert.equal(m.desktopReading().rateHistory,undefined);
  assert.equal(read.rateHistory.length,30);
  assert.equal(read.rateHistory[0],0);
  assert.ok(read.rateHistory[26]>0);
  assert.equal(read.rateHistory[27],null);
  assert.equal(read.rateHistory[28],null);
  assert.equal(read.rateHistory[29],+latest.rate.toFixed(3));
  m.feed(frame(...rows));
  assert.deepEqual(m.desktopReading(true),read);
  m.feed({...frame(point(42)),started:start+42});
  assert.deepEqual([...m.desktopReading(true).rateHistory],[0]);
});

test("the default contribution sums 60 seconds by tool and model while inspection counts a single second",()=>{
  const m=meter();
  const points=[point(0,[codex(7000)]),point(1,[codex(100),codex(12,"sol")]),
    point(2,[codex(20),{...gemini(25),model:"astra"}]),point(60)];
  points[2].partial=true;
  const before=JSON.stringify(points);
  const recent=m.contribution(points,start+1,start+60,null);
  assert.equal(recent.total,157);
  assert.ok(recent.partial);
  assert.deepEqual(Array.from(recent.rows,x=>[x.source,x.model,x.tokens,x.sessions]),[
    ["Codex","astra",120,0],["Antigravity","astra",25,0],["Codex","sol",12,0]]);
  const selected=m.contribution(points,start+1,start+60,start+1);
  assert.equal(selected.total,112);
  assert.equal(selected.rows[0].sessions,1);
  assert.equal(selected.rows.length,2);
  const empty=m.contribution(points,start+1,start+60,start+60);
  assert.equal(empty.samples,1);
  assert.equal(empty.total,0);
  assert.equal(empty.rows.length,0);
  assert.equal(JSON.stringify(points),before);
});

test("one idle minute or traffic from another tool cannot consume the last percent",()=>{
  const pace=runInNewContext(script("quota-pace")+"\nQuotaPace;");
  const points=[];
  for(let i=0;i<=65;i++){
    points.push(point(i,i%3===0?[gemini(800)]:[]));
    pace.observe(frame(...points));
    const eta=pace.estimate(provider,start+i);
    assert.equal(eta.seconds,60);
    assert.ok(eta.idle);
    assert.equal(pace.percent(provider,start+i).value,1);
  }
  points.push(point(66,[codex(10),codex(100,"sol")]));
  pace.observe(frame(...points));
  assert.equal(pace.estimate(provider,start+66).seconds,59);
  assert.equal(pace.percent(provider,start+66).value.toFixed(2),"0.98");
  assert.equal(pace.estimate(provider,start+120).seconds,59);
  pace.observe(null,true);
  assert.ok(pace.estimate(provider,start+121).idle);
  assert.equal(pace.estimate(provider,start+121).seconds,59);
});

test("only a reported zero can confirm exhaustion of a percentage window",()=>{
  const pace=runInNewContext(script("quota-pace")+"\nQuotaPace;");
  pace.observe(frame(point(1,[codex(10)])));
  const low={...provider,remaining:0.01,ratePerSecond:0.1};
  assert.equal(pace.estimate(low,start+1).seconds,null);
  assert.ok(pace.percent(low,start+1).value>0);
  assert.equal(pace.estimate({...low,remaining:0},start+2).seconds,0);
});

test("hidden strip requests only the revision rollup and catches up when restored",async()=>{
  const calls=[],sent=[];
  const bridge={addEventListener(){},postMessage(msg){sent.push(JSON.parse(msg.slice(8)));}};
  const api={desktopMode(){},desktopModels:()=>[],desktopReading:show=>({rate:"4",rateHistory:show?[4]:undefined})};
  const buttons={setAttribute(){}};
  let loads=0;
  const context={
    document:{querySelector:()=>null,addEventListener(){},documentElement:{dataset:{}}},
    window:{chrome:{webview:bridge},addEventListener(){}},InfiniteBoost:api,
    StudioInsights:{desktopTheme:()=>({}),desktopQuota:sourceName=>({sourceName,windows:[]}),loadQuota(){}},
    $:()=>buttons,localDate:()=>"2026-01-02",load:()=>loads++,
    shortValue:String,partial:()=>false,displayCost:()=>"0",
    state:{data:{today:"2026-01-02",todayTotals:{tokens:2},status:{changeId:2}}},
    get:async path=>{calls.push(path);return {today:{tokens:20},todayTotals:{tokens:33},week:[20]};}
  };
  const strip=runInNewContext(script("desktop").replace('  send("ready");','  return {sync,deferUsage,update};'),context);
  const options={tool:"Codex",peer:"none",floating:true,first:"rate",last:"tokens"};
  strip.sync({hidden:true,options});
  await new Promise(setImmediate);
  assert.equal(strip.deferUsage(3),true);
  strip.update();
  await new Promise(setImmediate);
  assert.equal(loads,0);
  assert.equal(calls.length,2);
  assert.ok(calls.every(path=>path==="/api/desktop-activity?source=Codex&totals=1"));
  assert.equal(sent.at(-1).today,"33");
  assert.equal(sent.at(-1).toolTokens,"20");
  assert.deepEqual(sent.at(-1).rateHistory,[4]);
  strip.sync({hidden:false,options:{...options,peer:"Antigravity"}});
  assert.equal(loads,1);
  assert.deepEqual(sent.at(-1).rateHistory,[4]);
  strip.sync({hidden:false,options:{...options,peer:"Antigravity",dualRate:"number"}});
  assert.equal(sent.at(-1).rateHistory,undefined);
  assert.equal(strip.deferUsage(4),false);
});

test("dual stats follow the selected peer without leaking the last tool's counters",async()=>{
  const calls=[],sent=[];
  const bridge={addEventListener(){},postMessage:msg=>sent.push(JSON.parse(msg.slice(8)))};
  const context={
    document:{querySelector:()=>null,addEventListener(){},documentElement:{dataset:{}}},
    window:{chrome:{webview:bridge},addEventListener(){}},
    InfiniteBoost:{desktopMode(){},desktopModels:()=>[],desktopReading:on=>({rate:"75",rateHistory:on?[4,75]:undefined})},
    StudioInsights:{desktopTheme:()=>({}),desktopQuota:sourceName=>({sourceName,windows:[]}),loadQuota(){}},
    $:()=>({setAttribute(){}}),localDate:()=>"2026-01-02",
    shortValue:String,partial:v=>v.partial,displayCost:v=>"$"+v.cost,
    state:{data:{today:"2026-01-02",status:{changeId:2}}},
    get:async path=>{
      calls.push(path);
      const peerToday=path.includes("Antigravity")?{tokens:111,cost:4,partial:true}:{tokens:222,cost:8};
      return {today:{tokens:30,cost:1},peerToday,week:[30]};
    }
  };
  const strip=runInNewContext(script("desktop").replace('  send("ready");','  return {sync,update};'),context);
  const options={tool:"Codex",peer:"Antigravity",floating:true,locked:true,dualLeft:"tokens",dualRight:"cost",dualRate:"curve",singleRate:"number",first:"rate",last:"tokens"};
  const sync=changes=>strip.sync({hidden:false,options:{...options,...changes}});
  sync({});
  await new Promise(setImmediate);
  assert.equal(calls[0],"/api/desktop-activity?source=Codex&peer=Antigravity");
  assert.equal(sent.at(-1).peerCost,"小计 $4");
  assert.equal(sent.at(-1).toolTokens,"30");
  assert.deepEqual(sent.at(-1).rateHistory,[4,75]);
  sync({peer:"Claude Code",dualRight:"tokens"});
  assert.equal(sent.at(-1).peerTokens,"—");
  await new Promise(setImmediate);
  assert.equal(calls[1],"/api/desktop-activity?source=Codex&peer=Claude%20Code");
  assert.equal(sent.at(-1).peerTokens,"222");
  assert.equal(sent.at(-1).toolCost,"$1");
  sync({dualLeft:"reset",dualRight:"quota"});
  await new Promise(setImmediate);
  assert.equal(calls.length,2);
  assert.equal(sent.at(-1).peerCost,"—");
  sync({peer:"none"});
  assert.equal(sent.at(-1).rateHistory,undefined);
  await new Promise(setImmediate);
  assert.equal(calls[2],"/api/desktop-activity?source=Codex");
});

async function desktop(rows,active,signals={}){
  const window={addEventListener(){}, InfiniteBoost:{active:true},
    chrome:{webview:{postMessage(){},addEventListener(){}}}};
  const context={
    window,document:{querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}},
    prefs:{codexWeeklyOnly:true},matchMedia:()=>({addEventListener(){}}),
    get:async()=>({providers:sources,windows:rows}),setInterval(){},setTimeout(){},clearTimeout(){},
    Date:class extends Date{static now(){return start*1000;}},
    InfiniteBoost:{desktopModels:()=>active,desktopSignals:()=>signals}
  };
  const insights=runInNewContext([script("quota-pace"),script("insights"),"StudioInsights;"].join("\n"),context);
  await insights.loadQuota(true);
  return runInNewContext(script("desktop").replace('  send("ready");',
    '  return options=>{host={options};return desktopPair()};'),{...context,StudioInsights:insights});
}

test("activity follows the selected tools even before token arrival",async()=>{
  const signals={Codex:{running:1},Antigravity:{waiting:1,askId:"a"}};
  const pair=await desktop([provider,weekly],[],signals);
  let view=pair({tool:"Codex",peer:"auto"});
  assert.equal(view.activity.running,1);
  assert.equal(view.peerName,"Antigravity");
  assert.equal(view.peerActivity.askId,"a");
  view=pair({tool:"Antigravity",peer:"Codex"});
  assert.equal(view.activity.waiting,1);
  assert.equal(view.peerActivity.running,1);
  assert.equal(pair({tool:"Codex",peer:"auto",signals:false}).peerName,"");
  assert.equal(pair({tool:"Codex",peer:"none"}).peerActivity.askId,undefined);
});

test("dual captions follow selected periods and live statuses without altering the single layout",async()=>{
  const signals={Codex:{running:1},Antigravity:{waiting:1,running:1,details:["待授权  ·  10:20:30"]}};
  const pair=await desktop([provider,weekly,hourly],[],signals);
  const opts={tool:"Codex",peer:"Antigravity",dualLeftPeriod:"five",dualRightPeriod:"week"};
  let data=pair(opts);
  assert.equal(data.quota,"—");
  assert.equal(data.windows[0].missing,true);
  assert.equal(data.windows[1].value,"1.00%");
  assert.equal(data.peerQuota,"96.00%");
  assert.equal(data.leftLabel,"Codex · 5小时");
  assert.equal(data.rightLabel,"Gemini · 7天");
  data=pair({...opts,dualLeftCaption:"status",dualRightCaption:"status"});
  assert.match(data.leftLabel,/运行中$/);
  assert.match(data.rightLabel,/待授权$/);
  data=pair({...opts,dualLeftCaption:"custom",dualLeftText:"助手",dualRightCaption:"reset"});
  assert.equal(data.leftLabel,"Codex · 助手");
  assert.match(data.rightLabel,/2时$/);
  data=pair({...opts,peer:"none"});
  assert.equal(data.quota,"1.00%");
  assert.equal(data.leftLabel,"");
  assert.equal(data.rightLabel,"");
});

test("alternate metric respects the existing second window and keeps the chosen fixed cycle on return",async()=>{
  const pair=await desktop([weekly,hourly,provider],[]);
  const opts={tool:"Antigravity",peer:"Codex",dualLeftPeriod:"five"};
  const other=pair({...opts,dualLeft:"second"});
  assert.equal(other.leftLabel,"Gemini · 7天");
  assert.equal(other.windows[1].value,"96.00%");
  assert.equal(pair(opts).quota,"0.00%");
  assert.equal(pair(opts).leftLabel,"Gemini · 5小时");
});

test("automatic pairing replaces an idle recent tool without swapping the active sides",async()=>{
  const signals={Codex:{running:1},Antigravity:{running:1}};
  const pair=await desktop([provider,weekly],[codex(10),gemini(20)],signals);
  const options={tool:"auto",peer:"auto"};
  const a=pair(options);
  delete signals.Codex;
  const b=pair(options);
  assert.equal(a.sourceName,b.sourceName);
  assert.equal(a.peerName,b.peerName);
  signals["Claude Code"]={waiting:1};
  const c=pair({tool:"Antigravity",peer:"auto"});
  assert.equal(c.peerName,"Claude Code");
  assert.equal(c.peerActivity.waiting,1);
});

test("dual and single displays agree on exhausted periods and keep both tools' other periods",async()=>{
  const hidden={...provider,window:"5小时额度",remaining:0};
  const activity=[codex(10)];
  const pair=await desktop([provider,hidden,weekly,hourly],activity);
  const first=pair({tool:"auto",peer:"auto"});
  assert.equal(first.sourceName,"Codex");
  assert.equal(first.peerName,"");
  activity.push(gemini(20));
  const auto=pair({tool:"auto",peer:"auto"});
  assert.equal(auto.sourceName,"Codex");
  assert.equal(auto.windows.length,1);
  assert.equal(auto.peerQuota,"0.00%");
  assert.equal(auto.peerPeriod,"Gemini · 5小时");
  assert.deepEqual(Array.from(auto.peerWindows,r=>r.value),["0.00%","96.00%"]);
  assert.ok(auto.peerFreshness.includes("桌面"));
  const swapped=pair({tool:"Antigravity",peer:"Codex"});
  assert.equal(swapped.quota,"0.00%");
  assert.equal(swapped.windows.length,2);
  assert.equal(swapped.peerQuota,"1.00%");
  assert.equal(swapped.peerWindows.length,1);
  const solo=pair({tool:"Antigravity",peer:"none"});
  assert.equal(solo.quota,swapped.quota);
  assert.equal(solo.peerWindows.length,0);
});

test("undated tight limit wins over the weekly timer, expired balances never win",async()=>{
  for(const [resetAt,expected] of [[null,"4.00%"],[start-1,"96.00%"]]){
    const pair=await desktop([provider,weekly,{...hourly,remaining:4,resetAt}],[codex(100),gemini(100)]);
    const data=pair({tool:"Codex",peer:"Antigravity"});
    assert.equal(data.peerQuota,expected);
  }
});
