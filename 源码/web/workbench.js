function trendTokenLabel(value) {
  const units = [[1e8, "亿"], [1e7, "千万"], [1e4, "万"]];
  const index = units.findIndex(([scale]) => value >= scale);
  if (index < 0) return fmt(value);
  const [scale, unit] = units[index];
  const rounded = Number((value / scale).toFixed(2));
  const larger = units[index - 1];
  return larger && rounded * scale >= larger[0] ? "1" + larger[1] : rounded + unit;
}

// Labels have a fixed font size while day columns resize with the window and sidebar.
customElements.define("trend-points", class extends HTMLElement {
  constructor() {
    super();
    const showDetail = day => {
      const detail = this.closest(".daily-trend")?.querySelector(".trend-detail");
      if (detail) {
        detail.hidden = !day;
        detail.textContent = day?.title || "";
      }
    };
    const showTarget = e => showDetail(e.target.closest(".trend-day"));
    this.addEventListener("pointerover", showTarget);
    this.addEventListener("pointerleave", () => showDetail(this.querySelector(".trend-day:focus")));
    this.addEventListener("focusin", showTarget);
    this.addEventListener("focusout", () => queueMicrotask(() =>
      showDetail(this.querySelector(".trend-day:focus") || this.querySelector(".trend-day:hover"))));
    this.observer = new ResizeObserver(() => this.placeLabels());
  }

  connectedCallback() {
    this.observer.observe(this);
    document.fonts.ready.then(() => { if (this.isConnected) this.placeLabels(); });
  }

  disconnectedCallback() { this.observer.disconnect(); }

  placeLabels() {
    const width = this.clientWidth, height = this.clientHeight;
    if (!width || !height) return;
    const used = [];
    const items = Array.from(this.querySelectorAll(".trend-value"), label => {
      const day = label.parentElement;
      return { label, priority: Number(label.dataset.priority), width: label.offsetWidth,
        height: label.offsetHeight, start: day.offsetLeft, center: day.offsetLeft + day.offsetWidth / 2,
        y: day.querySelector("i").offsetTop };
    });
    for (const item of items.sort((a, b) => a.priority - b.priority)) {
      const left = Math.max(0, Math.min(width - item.width, item.center - item.width / 2));
      const top = [item.y - item.height - 5, item.y + 6].find(y =>
        y >= 0 && y + item.height <= height && !used.some(box =>
          left < box.right + 5 && left + item.width + 5 > box.left &&
          y < box.bottom + 2 && y + item.height + 2 > box.top));
      item.label.style.visibility = top === undefined || item.width > width ? "hidden" : "visible";
      if (item.label.style.visibility === "hidden") continue;
      item.label.style.left = (left - item.start) + "px";
      item.label.style.top = top + "px";
      used.push({left, top, right: left + item.width, bottom: top + item.height});
    }
  }
});

function dailyTrend() {
  const rows=state.trend, fees=state.metric==="cost";
  const raw=r=>r[state.metric];
  const known=r=>r.events>0&&Number.isFinite(raw(r))&&raw(r)>=0&&(!fees||covered(r));
  const inferred=r=>fees&&known(r)&&r.inferredTokens>0;
  const pending=r=>fees&&r.events>0&&r.tokens>0&&!known(r);
  const label=r=>!r.events?"无记录":!known(r)?(fees?"待计价":"缺少用量"):(fees?amount(r):fmt(raw(r))+" Token");
  const max=Math.max(1,...rows.filter(known).map(raw));
  const {ceiling}=chartAxis(max,fees);
  const count=Math.max(1,rows.length);
  const x=i=>(i+.5)*1000/count, y=v=>145-138*v/ceiling;
  const segments=[];
  let run=[];
  rows.forEach((r,i)=>{
    if(known(r)){
      run.push([x(i),y(raw(r))]);
    }else if(run.length){
      segments.push(run);
      run=[];
    }
  });
  if(run.length)segments.push(run);
  const paths=segments.map(seg=>'<path class="trend-line" d="'+smoothChartPath(seg)+'"/>').join("");
  const controls='<div class="chart-tools"><select id="metric" aria-label="趋势指标">'+
    ["tokens","cost"].map(v=>'<option value="'+v+'" '+(v===state.metric?'selected':'')+'>'+(v==="cost"?"费用":"Token")+'</option>').join("")+
    '</select><select id="days" aria-label="趋势范围">'+[7,30].map(n=>'<option value="'+n+'" '+(n===state.days?'selected':'')+'>近'+n+'天</option>').join("")+'</select></div>';
  const axis=n=>fees?unitRate(n):shortValue(n);
  const summary=rows.filter(known);
  const peak=summary.length?summary.reduce((a,b)=>raw(a)>raw(b)?a:b):null;
  const columns=rows.map((r,i)=>{
    const selected=r.date===state.date, pos=known(r)?(100*y(raw(r))/150):97;
    const marked=i===0||i===count-1||selected||i%7===0;
    const showValue=(known(r)||pending(r))&&(count<=10||r===peak||marked);
    const priority=selected?0:r===peak?1:2;
    const detail=[r.date,label(r),inferred(r)?"前后核价一致，按相同费率补算":"",fees&&partial(r)?"已计价小计":""].filter(Boolean).join(" · ");
    const pointLabel=showValue?'<span class="trend-value" data-priority="'+priority+'" aria-hidden="true">'+esc(fees?label(r):trendTokenLabel(raw(r)))+'</span>':'';
    const status=inferred(r)?"measured inferred ":known(r)?"measured ":pending(r)?"pending ":"";
    return '<button type="button" data-day="'+esc(r.date)+'" class="trend-day '+status+(i===0||i===count-1?'end ':'')+(marked?'marked':'')+'" style="--point:'+pos+'%" aria-pressed="'+selected+'" aria-label="'+esc(detail)+'" title="'+esc(detail)+'"><i></i>'+pointLabel+'<small>'+esc(r.date.slice(5).replace("-","/"))+'</small></button>';
  }).join("");
  const summaryText=peak?'区间峰值<strong>'+esc(label(peak))+'</strong> · '+esc(peak.date):
    rows.some(pending)?'已记录用量，费用待计价':'当前区间暂无可绘制的记录';
  const notes=[];
  if(rows.some(inferred))notes.push("≈ 前后同价补算");
  if(peak&&rows.some(pending))notes.push(rows.filter(pending).length+"天待计价");
  if(fees&&rows.some(partial))notes.push("部分日期仅含已计价小计");
  return '<section class="panel panel-inner daily-trend">'+header("用量趋势",controls)+
    '<div class="trend-graph"><div class="trend-y"><span>'+esc(axis(ceiling))+'</span><span>'+esc(axis(ceiling/2))+'</span><span>0</span></div><div class="trend-body '+(count>10?'dense':'')+'"><svg viewBox="0 0 1000 150" preserveAspectRatio="none" aria-hidden="true"><path class="trend-grid" d="M0 7H1000 M0 76H1000 M0 145H1000"/>'+paths+'</svg><trend-points class="trend-targets">'+columns+'</trend-points></div></div>'+
    '<div class="trend-foot"><span class="trend-detail" hidden></span><span class="trend-summary">'+[summaryText,...notes].join(" · ")+'</span></div></section>';
}

const estimateCounts={input:"100000",cached:"0",output:"5000",write5:"0",write1h:"0",write30:"0",write12h:"0"};
let estimateTime="12:00",estimateRevision=0,estimateDelay;
function estimatePanel(p,day){
  const fields={input:"普通输入",cached:"缓存读取",output:"输出",write5:"缓存写入 · 5分钟",write30:"缓存写入 · 30分钟",write1h:"缓存写入 · 1小时",write12h:"缓存写入 · 12小时"};
  const inputs=Object.entries(fields).filter(([key])=>!key.startsWith("write")||p[key]!=null||p.long?.[key]!=null).map(([k,name])=>
    '<label>'+name+'<input type="number" inputmode="numeric" min="0" max="1000000000000" step="1" id="estimate-'+k+'" data-quantity="'+k+'" value="'+esc(estimateCounts[k])+'"></label>').join("");
  return '<section class="panel panel-inner price-estimate" id="price-estimate" data-date="'+esc(day)+'" data-model="'+esc(p.model)+'">'+header("单次请求试算","<small>单位 · Token</small>")+
    '<div class="estimate-inputs">'+inputs+(p.peak?'<label>北京时间<input type="time" id="estimate-time" value="'+esc(estimateTime)+'"></label>':'')+'</div>'+
    '<div class="estimate-result" aria-live="polite"><span>API折算费用</span><strong id="estimate-cost">—</strong><small id="estimate-note"></small></div></section>';
}
async function updateEstimate(){
  const section=$("price-estimate"),id=++estimateRevision;
  if(!section)return;
  const params=new URLSearchParams({date:section.dataset.date,model:section.dataset.model,time:estimateTime});
  const output=$("estimate-cost"),note=$("estimate-note");
  for(const field of section.querySelectorAll("[data-quantity]")){
    if(!field.validity.valid){output.textContent="—";note.textContent="请输入有效的非负整数。";return;}
    params.set(field.dataset.quantity,field.value||"0");
  }
  try{
    const quote=await get("/api/estimate?"+params);
    if(id!==estimateRevision||!section.isConnected)return;
    const inferred=quote.evidenceState==="inferred";
    output.textContent=quote.cost==null?"待计价":(inferred?"≈":"")+(quote.cost>0&&quote.cost<.01?unitRate(quote.cost):usd(quote.cost));
    note.textContent=quote.cost==null?quote.note:quote.band+" · "+section.dataset.date+(inferred?" · 前后同价补算":"");
  }catch{if(id===estimateRevision&&section.isConnected){output.textContent="—";note.textContent="暂时无法读取本地费率。";}}
}
document.addEventListener("input",e=>{
  if(!e.target.closest("#price-estimate"))return;
  if(e.target.dataset.quantity)estimateCounts[e.target.dataset.quantity]=e.target.value;
  if(e.target.id==="estimate-time")estimateTime=e.target.value;
  clearTimeout(estimateDelay);estimateRevision++;
  estimateDelay=setTimeout(updateEstimate,120);
});
