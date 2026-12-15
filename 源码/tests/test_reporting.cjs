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

test("price notice shows Beijing check time and retry, then clears it on recovery",()=>{
  const context={list:a=>a||[],esc:String};
  const {refreshNotice}=functions("price-catalog.js","const manualPriceRefresh=","async function refreshPrices(",context);
  const status={autoRefresh:true,attempted:"2026-12-15T00:00:01+08:00",verifiedCount:54,totalModels:55,
    state:"partial",failedSources:["DeepSeek"],nextCheck:"2026-12-15T00:02:01+08:00"};
  const pending=refreshNotice(status);
  assert.match(pending,/2026-12-15 00:00:01/);
  assert.match(pending,/DeepSeek.*00:02:01自动重试/);
  const complete=refreshNotice({...status,state:"ok",verifiedCount:55,failedSources:[]});
  assert.match(complete,/55\/55.*零点自动核价/);
  assert.doesNotMatch(complete,/重试/);
  assert.doesNotMatch(refreshNotice({...status,autoRefresh:false}),/自动重试|自动核价/);
});

test("normal polling follows midnight or retry and restores a stale page without changing the selected date",()=>{
  const now=Date.parse("2026-12-14T23:59:59+08:00");
  const state={date:"2026-11-05",data:{today:"2026-12-14",priceStatus:{nextCheck:"2026-12-15T00:00:00+08:00"}}};
  let loads=0;
  const {ledgerPollDelay,refreshAfterRestore}=functions("app.js","function ledgerPollDelay(","document.addEventListener(\"visibilitychange\"",{
    Date:{parse:Date.parse,now:()=>now},state,document:{hidden:false},loading:false,
    localDate:()=>"2026-12-15",load:()=>loads++
  });
  assert.equal(ledgerPollDelay(state.data),2200);
  assert.equal(ledgerPollDelay({priceStatus:{refreshing:true}}),1800);
  assert.equal(ledgerPollDelay({}),30000);
  refreshAfterRestore();
  assert.equal(loads,1);
  assert.equal(state.date,"2026-11-05");
});

test("price catalog sorts all pages by release, keeps selection and explains local IDs",()=>{
  const panels={priceModel:"",priceScope:"",search:""};
  const context=vm.createContext({panels,document:{addEventListener(){}},URL,estimatePanel:()=>""});
  const app=fs.readFileSync(path.join(__dirname,"../web/app.js"),"utf8");
  vm.runInContext(app.slice(0,app.indexOf("function expense("))+
    app.slice(app.indexOf("function options("),app.indexOf("function modelRefresh("))+
    app.slice(app.indexOf("function unitRate("),app.indexOf("function focusKey(")),context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../web/price-catalog.js"),"utf8"),context);
  const rows=Array.from({length:11},(_,i)=>({company:"OpenAI",model:"gpt-"+(11-i),
    releasedOn:"2026-03-"+String(11-i).padStart(2,"0"),usedTokens:i*10,applicable:true}));
  rows.unshift({model:"local",company:"未知",evidenceState:"unpriced",usedTokens:1e7,checked:"2027-01-01"});
  rows.push({...rows[1],model:"gpt-11-a",usedTokens:1e6});
  const data={date:"2026-12-14",prices:rows,priceStatus:{attempted:"2026-12-14",verifiedCount:12,totalModels:12,addedModels:["gpt-1"]}};
  const ids=html=>[...html.matchAll(/data-price="([^"]+)"/g)].map(m=>m[1]);
  const first=context.prices(data);
  assert.deepEqual(ids(first),["gpt-11","gpt-11-a","gpt-10","gpt-9","gpt-8","gpt-7","gpt-6","gpt-5","gpt-4","gpt-3"]);
  assert.equal(rows[0].model,"local");
  assert.match(first,/12\/12.*另有1个仅在本机识别/);
  panels.priceModel="gpt-3";
  rows.reverse();
  assert.deepEqual(ids(context.prices(data)),ids(first));
  rows.push({...rows[0],model:"gpt-12",releasedOn:"2026-04-01"});
  const second=context.prices(data);
  assert.deepEqual(ids(second),["gpt-3","gpt-2","gpt-1","local"]);
  assert.match(second,/<option value="gpt-3" selected>gpt-3 · 2026-03-03/);
  assert.match(second,/<h2>gpt-3<\/h2>/);
  assert.match(second,/日期待核实/);
  panels.priceScope="local";
  assert.deepEqual(ids(context.prices(data)),["local"]);
  panels.priceScope="added";
  assert.deepEqual(ids(context.prices(data)),["gpt-1"]);
  panels.priceScope="";panels.search="GPT-1";
  assert.deepEqual(ids(context.prices(data)),["gpt-12","gpt-11","gpt-11-a","gpt-10","gpt-1"]);
});
