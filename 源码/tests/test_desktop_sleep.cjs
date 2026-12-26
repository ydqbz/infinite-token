const test=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const source=require("node:fs").readFileSync(require.resolve("../web/desktop.js"),"utf8");

function page(){
  const ctx={host:{hidden:true},input:[],dialog:false,window:{scrollY:90},
    state:{view:"models",followToday:false,date:"2026-12-17",days:14,company:"OpenAI",data:{title:"private"}},
    document:{querySelector:()=>ctx.dialog,querySelectorAll:()=>ctx.input},
    InfiniteBoost:{handoff:()=>"a".repeat(32)},$:()=>ctx.main,main:{scrollTop:12},
    load:()=>Promise.resolve(),requestAnimationFrame:f=>f(),localDate:()=>"2026-12-20",
    stableMain:"",stablePeer:"",resumingUntil:0};
  ctx.window.scrollTo=(_,y)=>ctx.window.scrollY=y;
  vm.runInNewContext(source.slice(source.indexOf("const viewFields="),source.indexOf("let quotaReady=")),ctx);
  return ctx;
}

test("do not unload an open drawer, draft or visible window",()=>{
  const p=page();
  p.dialog=true;
  assert.equal(p.prepareSleep(),null);
  p.dialog=false;
  p.input.push({id:"note",dataset:{edited:"1"},value:"edited",defaultValue:""});
  assert.equal(p.prepareSleep(),null);
  p.input[0].value="";
  assert.ok(p.prepareSleep());
  p.host.hidden=false;
  assert.equal(p.prepareSleep(),null);
});

test("resume filters, historical date and scroll position without serializing ledger data",async()=>{
  const p=page(),saved=p.prepareSleep();
  assert.equal(saved.view,"models");
  assert.equal(saved.monitor,"a".repeat(32));
  assert.ok(!saved.context.includes("private"));
  Object.assign(p.state,{company:"",date:"2026-12-20",days:7});
  p.main.scrollTop=p.window.scrollY=0;
  p.resumeView(saved);
  await Promise.resolve();
  assert.equal(p.state.date,"2026-12-17");
  assert.equal(p.state.company,"OpenAI");
  assert.equal(p.state.days,14);
  assert.equal(p.main.scrollTop,12);
  assert.equal(p.window.scrollY,90);
  p.state.followToday=true;
  p.resumeView(p.prepareSleep());
  assert.equal(p.state.date,"2026-12-20");
});
