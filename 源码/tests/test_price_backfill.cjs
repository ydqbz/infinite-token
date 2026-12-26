"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");

const read=name=>fs.readFileSync(path.join(__dirname,"../web",name+".js"),"utf8");
function part(file,start,end){
  const src=read(file),a=src.indexOf(start),b=src.indexOf(end,a);
  assert.ok(a>=0&&b>a);
  return src.slice(a,b);
}
function ui(){
  const nodes={};
  const ctx=vm.createContext({document:{addEventListener(){},getElementById:key=>nodes[key]},
    nodes,URL,URLSearchParams,customElements:{define(){}},HTMLElement:class {}});
  vm.runInContext(part("app","const $ =","function toast(")
    +part("app","function header(","function modelTable(")
    +part("app","function sessionGroups(","function sessionTable(")
    +part("app","function unitRate(","function focusKey(")
    +part("app","function receiptEvidence(","async function receipt(")
    +part("pages","function heroCoverage(","function showUnpriced(")
    +read("price-catalog")+read("chart-path")+read("workbench")
    +"\nglobalThis.state=state;globalThis.amount=amount;",ctx);
  return ctx;
}
const proof={evidenceState:"inferred",observedBefore:"2026-12-20",observedAfter:"2026-12-24",
  effectiveFrom:"2026-12-21",effectiveTo:"2026-12-23",checked:null,priceSource:"前后核价一致，按相同费率补算"};
const known={events:1,tokens:80,pricedTokens:80,cost:2};
const inferred={...known,cost:4,inferredTokens:80};
const pending={...known,pricedTokens:0,cost:0};

test("mark inferred costs, but split the line at missing rates and absent usage",()=>{
  const ctx=ui();
  ctx.state.trend=[known,inferred,inferred,inferred,known,pending,known].map((r,i)=>({...r,date:"2026-12-"+(20+i)}));
  const html=ctx.dailyTrend();
  assert.equal((html.match(/class="trend-line"/g)||[]).length,2);
  assert.equal((html.match(/class="trend-day measured inferred /g)||[]).length,3);
  assert.match(html,/2026-12-21 · ≈\$4\.00 · 前后核价一致/);
  assert.match(html,/区间峰值<strong>≈\$4\.00/);
  assert.match(html,/2026-12-25 · 待计价/);
  assert.doesNotMatch(html,/\$0\.00/);
  ctx.state.metric="tokens";
  assert.doesNotMatch(ctx.dailyTrend(),/≈|待计价|补算/);
  ctx.state.metric="cost";
  ctx.state.trend=[{...pending,date:"2026-12-20"},{events:0,tokens:0,date:"2026-12-21"}];
  assert.match(ctx.dailyTrend(),/已记录用量，费用待计价/);
  assert.match(ctx.dailyTrend(),/2026-12-21 · 无记录/);
  assert.doesNotMatch(ctx.dailyTrend(),/class="trend-line"/);
});

test("mixed summaries and grouped sessions preserve the inferred token count",()=>{
  const ctx=ui();
  const [mixed]=ctx.sessionGroups([known,inferred,pending].map(r=>({...r,source:"Codex",session:"same"})));
  assert.equal(mixed.inferredTokens,80);
  assert.equal(ctx.amount(known),"$2.00");
  assert.equal(ctx.amount(mixed),"≈$6.00");
  assert.equal(ctx.amount(pending),"待计价");
  assert.match(ctx.heroCoverage(mixed),/含补算[\s\S]*80Token待计价/);
  assert.match(ctx.heroCoverage(inferred),/前后同价补算/);
  assert.doesNotMatch(ctx.heroCoverage(known),/补算/);
});

test("price table and receipt identify both observations without inventing a daily check",()=>{
  const ctx=ui();
  const row={...proof,applicable:true,model:"gpt-6.3-astra",company:"OpenAI",usedTokens:80,pricedTokens:80};
  assert.equal(ctx.dayPriceStatus(row),"已补算");
  assert.equal(ctx.dayPriceStatus({...row,pricedTokens:0}),"待计价");
  for(const html of [ctx.priceDetail(row,"2026-12-22",false),ctx.receiptEvidence({evidence:[proof]},1,"x")]){
    assert.match(html,/2026-12-20.+2026-12-24/);
    assert.match(html,/补算日期.+2026-12-21 至 2026-12-23/);
    assert.doesNotMatch(html,/当日已核实|核价 未知/);
  }
});

test("single request estimator can switch from bridged rates to actual or missing rates",async()=>{
  const ctx=ui(),cost=ctx.nodes["estimate-cost"]={},note=ctx.nodes["estimate-note"]={};
  ctx.nodes["price-estimate"]={dataset:{date:"2026-12-22",model:"x"},isConnected:true,querySelectorAll:()=>[]};
  ctx.get=async()=>({...proof,band:"标准档",cost:1});
  await ctx.updateEstimate();
  assert.equal(cost.textContent,"≈$1.00");
  assert.match(note.textContent,/前后同价补算/);
  ctx.get=async()=>({band:"标准档",cost:1});
  await ctx.updateEstimate();
  assert.equal(cost.textContent,"$1.00");
  assert.doesNotMatch(note.textContent,/补算/);
  ctx.get=async()=>({...proof,cost:null,note:"分项不完整"});
  await ctx.updateEstimate();
  assert.equal(cost.textContent,"待计价");
  assert.equal(note.textContent,"分项不完整");
});
