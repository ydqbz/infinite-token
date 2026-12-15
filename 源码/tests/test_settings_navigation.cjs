const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const {runInNewContext}=require("node:vm");
const source=readFileSync(join(__dirname,"../web/insights.js"),"utf8");

function settings(){
  const prefs={},events={},toggle={dataset:{siToggle:"habitsEnabled"},setAttribute(k,v){this[k]=v;}};
  const root={style:{setProperty(){}},classList:{contains:()=>false},dataset:{}};
  const api=runInNewContext(source.replace("  return {page,mini:", "  return {sectionAt,changePrefs,page,mini:" )+"\nStudioInsights;",{
    window:{addEventListener(){},dispatchEvent(){}},prefs,CustomEvent:class {},
    savePreference:update=>Object.assign(prefs,update),
    document:{documentElement:root,addEventListener:(name,cb)=>events[name]=cb,
      querySelector:()=>null,querySelectorAll:key=>key==="[data-si-toggle]"?[toggle]:[]},
    matchMedia:()=>({matches:false,addEventListener(){}}),setInterval(){}
  });
  return {api,prefs,toggle};
}

test("settings scroll follows the visible section, not column order",()=>{
  const {sectionAt}=settings().api;
  assert.equal(sectionAt([160,520,1200,1550,1800,1550],110,false),0);
  assert.equal(sectionAt([-400,20,770,1100,1300,1100],110,false),1);
  assert.equal(sectionAt([-1210,-720,20,350,550,350],110,false),2);
  assert.equal(sectionAt([-1460,-970,-230,100,300,100],110,false),3);
  assert.equal(sectionAt([-1460,-970,-230,100,300,100],110,true),4);
  assert.equal(sectionAt([-1630,-1140,-400,-70,130,440],110,true),5);
  assert.equal(sectionAt([120,450],110,false),0);
  assert.equal(sectionAt([-50,280],110,true),1);
});

test("preference changes update live controls in place, including if desktop navigation is absent",()=>{
  const {api,toggle,prefs}=settings();
  api.changePrefs({habitsEnabled:false});
  assert.equal(toggle["aria-checked"],"false");
  api.changePrefs({scanMinutes:1});
  assert.equal(prefs.scanMinutes,1);
  api.changePrefs({habitsEnabled:true});
  assert.equal(toggle["aria-checked"],"true");
  api.settingsNav();
  api.focusSettings("desktop-options");
});
