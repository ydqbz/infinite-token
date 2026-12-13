// Run with node tests/test_quota_display.cjs. Uses only synthetic samples.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const {test} = require("node:test");

function meter() {
  return runInNewContext(readFileSync(join(__dirname, "../web/quota-pace.js"), "utf8") + "\nQuotaPace;");
}
const row = Object.freeze({provider:"Codex", window:"7天额度", origin:"local", observedAt:100,
  resetAt:5000, unit:"%", remaining:63});
const model = (source="Codex", tokens=10) => ({source,tokens});
const point = (second,...models) => ({second, models});
const frame = (...points) => ({started:101, sources:["Codex","Claude Code"], points, second:points.at(-1).second});
const pct = (pace, snapshot=row, now=200) => pace.percent(snapshot, now)?.value.toFixed(2);

test("Antigravity App activity never decrements CLI account snapshots", () => {
  const pace=meter(), provider="Antigravity";
  const entry={...row,provider,origin:"agy",ratePerSecond:.04};
  pace.observe({...frame(point(101,model(provider))),sources:[provider]});
  assert.equal(pct(pace,entry),"63.00");
  assert.equal(pace.estimate(entry,200).seconds,null);
  assert.equal(pct(pace,entry,5000),undefined);
});

test("one estimate per active provider second, no movement on idle, replay, partial or disconnection", () => {
  const pace=meter();
  const first=point(101,model(),model());
  pace.observe(frame(first));
  assert.equal(pct(pace), "62.99");
  const other={...row,provider:"Claude Code"};
  assert.equal(pct(pace,other), "63.00");
  pace.observe(frame(first,point(102,model("Claude Code")),point(103,model("Codex",0)),
    {...point(104,model()),partial:true},point(105)));
  assert.equal(pct(pace), "62.99");
  assert.equal(pct(pace,other), "62.99");
  pace.observe(null,true);
  assert.equal(pct(pace), "62.99");
  assert.equal(pace.estimate(row,200).seconds,null);
  pace.observe(null);
  assert.equal(pct(pace), "63.00");
});

test("a repeated integer keeps progress, new balances, precise and manual snapshots recalibrate", () => {
  const pace=meter();
  pace.observe(frame(point(101,model())));
  const manual={...row,origin:"manual"}, precise={...row,remaining:63.38};
  assert.equal(pct(pace,manual),"62.99");
  assert.equal(pct(pace,{...manual,observedAt:102}),"63.00");
  assert.equal(pct(pace,precise),"63.37");
  assert.equal(pct(pace,{...precise,observedAt:102}),"63.38");
  assert.equal(pct(pace),"62.99");
  assert.equal(pct(pace,{...row,observedAt:102}),"62.99");
  pace.observe(frame(point(101,model()),point(103,model())));
  assert.equal(pct(pace,{...row,observedAt:103.1}),"62.98");
  assert.equal(pct(pace,{...row,observedAt:104,remaining:62}),"62.00");
  assert.equal(pct(pace,{...row,observedAt:105,resetAt:6000}),"63.00");
});

test("fallback is bounded and does not imply exhaustion or fabricate a historical rate", () => {
  const pace=meter();
  pace.observe(frame(...Array.from({length:60},(_,i)=>point(101+i,model()))));
  assert.equal(pct(pace),"62.75");
  assert.equal(pace.percent(row,200).basis,"activity");
  assert.equal(pct(pace,{...row,remaining:.10}),"0.01");
  assert.equal(pct(pace,{...row,remaining:0}),"0.00");
  assert.equal(pace.estimate(row,200).seconds,null);
  assert.equal(row.remaining,63);
});

test("independent windows use their own rates and skip old, expired or future data", () => {
  const pace=meter();
  pace.observe(frame(point(101,model()),point(102),point(103,model())));
  const known={...row,ratePerSecond:.037,rateSpan:120};
  assert.equal(pct(pace,known),"62.93");
  assert.equal(pace.percent(known,200).basis,"rate");
  assert.equal(pct(pace,{...known,window:"5小时额度",ratePerSecond:.02}),"62.96");
  assert.equal(pct(pace,known,1001),"63.00");
  assert.equal(pct(pace,known,5000),undefined);
  assert.equal(pct(pace,{...known,unit:"Token"}),undefined);
  assert.equal(pct(pace,{...known,observedAt:201}),"63.00");
});

test("real Token pace stays separate from percentage hints", () => {
  const pace=meter();
  pace.observe(frame(...Array.from({length:20},(_,i)=>point(101+i,model(),model("Claude Code",100)))));
  const tokens={...row,unit:"Token",observedAt:110,remaining:900};
  assert.equal(pace.estimate(tokens,120).seconds,80);
  assert.equal(pace.estimate(row,120).seconds,null);
  assert.equal(pct(pace,row,120),"62.80");
  pace.observe({...frame(point(130)),started:130});
  assert.equal(pct(pace,row,130),"63.00");
});
