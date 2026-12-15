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
  return {...api,box,sample,sent,click,handlers};
}

test("dual preview links each ring to its period, independently of the caption and metric",()=>{
  const options={tool:"Codex",peer:"Antigravity",dualLeftPeriod:"five",dualRightPeriod:"week",
    dualLeftCaption:"custom",dualLeftText:"开发",dualRightCaption:"reset"};
  const {sample,paintLayout,box}=settings(options);
  assert.match(sample.innerHTML,/stroke-dasharray="45 100".*>45%<.*Codex · 开发/s);
  assert.match(sample.innerHTML,/stroke-dasharray="82 100".*>82%<.*4天/s);
  Object.assign(options,{dualLeft:"tokens",dualRightCaption:"name",dualLeftText:"深度代码审查"});
  paintLayout(box);
  assert.match(sample.innerHTML,/stroke-dasharray="45 100".*>1.6亿<.*>深度代码审查</s);
  assert.match(sample.innerHTML,/>Gemini</);
});

test("custom captions commit Unicode once after IME, accept colons and can be cleared",()=>{
  const {box,handlers,sent,sample}=settings({tool:"Codex",peer:"Antigravity",dualLeftCaption:"custom"});
  const target={dataset:{captionText:"dualLeftText"},value:"开发",nextElementSibling:{},closest:()=>box};
  handlers.input({target,isComposing:true});
  assert.deepEqual(sent,[]);
  target.value="开发:\u200b主力😀X";
  handlers.compositionend({target});
  handlers.input({target});
  assert.equal(target.value,"开发:主力😀");
  assert.equal(target.nextElementSibling.textContent,"6/6");
  assert.match(sample.innerHTML,/开发:主力😀/);
  target.value="";
  handlers.input({target});
  assert.deepEqual(sent,["desktop:dualLeftText:开发:主力😀","desktop:dualLeftText:"]);
  assert.match(sample.innerHTML,/>Codex</);
});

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

test("tone selections, muted previews and a zero quota threshold are independent of the sound switch",()=>{
  const {handlers,sent}=settings({signalSound:false});
  const choose=(name,value)=>handlers.change({target:{dataset:{name},value,selectedOptions:[{disabled:false}],matches:()=>true}});
  const play=(previewTone,disabled=false)=>handlers.click({target:{closest:s=>s==="button[data-preview-tone]"?
    {dataset:{previewTone},disabled}:null}});
  choose("askTone","chime");play("askTone");
  choose("doneTone","silent");play("doneTone",true);
  choose("doneTone","wood");play("doneTone");
  choose("lowQuota","0");choose("lowQuota","10");
  assert.deepEqual(sent,["desktop:askTone:chime","desktop:previewTone:ask","desktop:doneTone:silent",
    "desktop:doneTone:wood","desktop:previewTone:done","desktop:lowQuota:0","desktop:lowQuota:10"]);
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
