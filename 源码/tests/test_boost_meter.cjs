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

async function desktop(rows,active){
  const window={addEventListener(){}, InfiniteBoost:{active:true},
    chrome:{webview:{postMessage(){},addEventListener(){}}}};
  const context={
    window,document:{querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}},
    prefs:{codexWeeklyOnly:true},matchMedia:()=>({addEventListener(){}}),
    get:async()=>({providers:sources,windows:rows}),setInterval(){},setTimeout(){},clearTimeout(){},
    Date:class extends Date{static now(){return start*1000;}},
    InfiniteBoost:{desktopModels:()=>active}
  };
  const insights=runInNewContext([script("quota-pace"),script("insights"),"StudioInsights;"].join("\n"),context);
  await insights.loadQuota(true);
  return runInNewContext(script("desktop").replace('  send("ready");',
    '  return options=>{host={options};return desktopPair()};'),{...context,StudioInsights:insights});
}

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
