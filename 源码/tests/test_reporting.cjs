"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");

function functions(file,start,stop,context={}){
  const source=fs.readFileSync(path.join(__dirname,"../web",file),"utf8");
  const a=source.indexOf(start), b=source.indexOf(stop,a);
  assert.ok(a>=0 && b>a);
  vm.runInNewContext(source.slice(a,b),context);
  return context;
}

test("merge model lines per source and session before pagination",()=>{
  const {sessionGroups}=functions("app.js","function sessionGroups(","function sessionTable(");
  const row={session:"shared",source:"A",project:"p",model:"alpha",events:2,tokens:80,pricedTokens:80,cost:.2};
  const result=sessionGroups([row,{...row,model:"beta",tokens:100,pricedTokens:0,cost:0},
    {...row,source:"B"},{...row,session:"未知会话"},{...row,session:"未知会话"}]);
  assert.equal(result.length,4);
  assert.equal(result[0].lines.length,2);
  assert.deepEqual([result[0].tokens,result[0].pricedTokens,result[0].cost,result[0].events],[180,80,.2,4]);
  assert.equal(row.tokens,80);
});
test("keep partial usage in the pending catalog even with valid rates",()=>{
  const {hasPriceGap,dayPriceStatus,priceGap}=functions("price-catalog.js","function hasPriceGap(","function priceTiers(",
    {esc:String,fmt:n=>n.toLocaleString("en-US"),btn:(text,attrs)=>text+attrs});
  const partial={model:"some-model",usedTokens:1150845,pricedTokens:36277,applicable:true};
  assert.equal(hasPriceGap(partial),true);
  assert.equal(dayPriceStatus(partial),"部分计价");
  assert.match(priceGap(partial,"2026-05-26"),/3.15%[\s\S]*1,114,568Token[\s\S]*data-receipt-model="some-model"/);
  assert.equal(hasPriceGap({...partial,pricedTokens:1150845}),false);
  assert.equal(hasPriceGap({...partial,usedTokens:0,pricedTokens:0}),false);
  assert.equal(dayPriceStatus({...partial,pricedTokens:0}),"待计价");
});
test("count actual projects and preserve categories",()=>{
  const {flowCount}=functions("pages.js","function flowCount(","function flow(d)");
  const rows=["项目A","独立会话","未归属项目"].map(project=>({project}));
  assert.equal(flowCount(rows,false),"1个项目，另有2类会话");
  assert.equal(flowCount(rows,true),"3个模型");
  assert.equal(flowCount([],false),"0个项目");
});
