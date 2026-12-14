const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const {runInNewContext}=require("node:vm");
const js=readFileSync(join(__dirname,"../web/desktop.js"),"utf8");

function settings(options){
  const sent=[],handlers={};
  const bridge={postMessage:s=>sent.push(s),addEventListener(){}};
  const api=runInNewContext(js.replace('  send("ready");',
    '  host={options};return {sampleStrip,paintLayout};'),{
    window:{chrome:{webview:bridge},addEventListener(){}},
    document:{addEventListener:(name,cb)=>handlers[name]=cb},
    options,esc:String
  });
  const sample={dataset:{}};
  const box={
    querySelectorAll:()=>[],
    querySelector:key=>key==="#desktop-preview"?sample:{}
  };
  const click=(choice,value)=>handlers.click({target:{closest:()=>({
    dataset:{choice},value,closest:()=>box,getAttribute:()=>"false"
  })}});
  api.paintLayout(box);
  return {...api,box,sample,sent,click};
}

test("preview tabs never enable a second tool or dispatch layout edits",()=>{
  const options={tool:"Codex",peer:"none",first:"rate",last:"tokens"};
  const {click,sent,sample,box,paintLayout}=settings(options);
  assert.match(sample.innerHTML,/单工具悬浮窗/);
  click("view","dual");
  assert.match(sample.innerHTML,/双工具悬浮窗/);
  assert.match(sample.innerHTML,/codex\.png/);
  assert.match(sample.innerHTML,/antigravity\.png/);
  assert.equal(options.peer,"none");
  assert.deepEqual(sent,[]);
  Object.assign(options,{dualLeft:"cost",dualRight:"tokens",dualRate:"curve"});
  paintLayout(box);
  assert.match(sample.innerHTML,/\$42\.08/);
  assert.match(sample.innerHTML,/327万/);
  assert.doesNotMatch(sample.innerHTML,/7,600/);
  click("dualRate","number");
  click("view","single");
  assert.match(sample.innerHTML,/7,600/);
  click("singleRate","curve");
  assert.deepEqual(sent,["desktop:dualRate:number","desktop:singleRate:curve"]);
});

test("both preview layouts keep the same dimensions and independent rate modes",()=>{
  const {sampleStrip}=settings({});
  const modes=["both","number","curve"];
  for(const dual of [false,true])for(const singleRate of modes)for(const dualRate of modes){
    const mode=dual?dualRate:singleRate;
    const svg=sampleStrip({first:"quota",last:"rate",singleRate,dualRate,tool:"auto",peer:"Codex"},dual);
    assert.match(svg,/viewBox="0 0 454 46"/);
    assert.equal(svg.includes("7,600"),mode!=="curve");
    assert.equal(svg.includes("url(#desktop-fade)"),mode!=="number");
    assert.equal(svg.match(/<image /g).length,dual?2:1);
    assert.equal(svg.includes("codex.png"),dual);
  }
  assert.doesNotMatch(sampleStrip({first:"quota",last:"reset"},false),/7,600|url\(#desktop-fade\)/);
});
