/* Boost samples metering arrivals, independently of the persisted daily ledger. */
(() => {
  'use strict';
  const root = document.documentElement;
  const count = new Intl.NumberFormat('zh-CN');
  const clock = new Intl.DateTimeFormat('zh-CN', {hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:'Asia/Shanghai'});
  const time = stamp => clock.format(new Date(stamp*1000));
  const clamp = (value,min,max) => Math.max(min,Math.min(value,max));
  const escape = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let active = false, request = null, timer = 0, snapshot = null, failure = '', pinned = null, hover = null;
  let monitor = null, monitorId = null, toggle, frame, grip, storedWidth = 206, dragging = false;
  let rates = new Map(), displaySecond = 0, estimateTimer = 0;
  const maxEstimatedSeconds = 8;
  const rateReadout = {node: null, value: null, target: null, frame: 0};
  let veil, phaseTimer, sceneTimer;
  const enterMs=3000, leaveMs=1200;

  function sidebarWidth(preferred) {
    storedWidth = clamp(Math.round(preferred),68,320);
    const compact = innerWidth <= 610;
    const maxWidth = Math.max(68, Math.min(320, innerWidth - 520));
    const width = Math.min(storedWidth,maxWidth);
    root.style.setProperty('--studio-side', width+'px');
    root.classList.toggle('studio-icon-rail',!compact && width < 172);
    root.classList.toggle('studio-short-rail',!compact && width < 204);
    grip.setAttribute('aria-valuenow',width);
    grip.setAttribute('aria-valuemax',maxWidth);
  }

  function setupRail() {
    const sidebar = document.querySelector('.sidebar');
    grip = document.createElement('div');
    grip.className = 'studio-splitter';
    grip.setAttribute('role','separator');
    grip.setAttribute('aria-label','侧栏宽度');
    grip.setAttribute('aria-orientation','vertical');
    grip.setAttribute('aria-valuemin','68');
    grip.title = '拖动调整侧栏宽度，双击还原；方向键微调';
    grip.tabIndex = 0;
    sidebar.append(grip);
    const save = () => { if(typeof savePreference==='function') savePreference({sidebarWidth:storedWidth}); };
    grip.addEventListener('pointerdown', e => {
      if(e.button!==0)return;
      dragging=true;grip.setPointerCapture(e.pointerId);
      root.classList.add('studio-dragging');
    });
    grip.addEventListener('pointermove', e => {
      if(dragging && grip.hasPointerCapture(e.pointerId))sidebarWidth(clamp(e.clientX,68,Number(grip.getAttribute('aria-valuemax'))));
    });
    grip.addEventListener('lostpointercapture', () => {
      if(!dragging)return;
      dragging=false;root.classList.remove('studio-dragging');save();
    });
    grip.addEventListener('dblclick',()=>{sidebarWidth(206);save();});
    grip.addEventListener('keydown',e=>{
      const width = Number(grip.getAttribute('aria-valuenow'));
      const limit = Number(grip.getAttribute('aria-valuemax'));
      const values={ArrowLeft:width-12,ArrowRight:width+12,Home:68,End:limit,Enter:206};
      if(Object.hasOwn(values,e.key)){e.preventDefault();sidebarWidth(clamp(values[e.key],68,limit));save();}
    });
    sidebarWidth(storedWidth);
    window.addEventListener('resize',()=>sidebarWidth(storedWidth));
  }

  function setPerimeter() {
    veil=document.createElement('div');
    veil.className='studio-veil';
    veil.style.setProperty('--boost-exit-duration',leaveMs+'ms');
    veil.setAttribute('aria-hidden','true');
    veil.innerHTML=`<div class="studio-ignition">
      <svg class="ignition-symbol" viewBox="-1 14 98 64" aria-hidden="true"><g transform="rotate(-13 50 48)">
        <g class="ignition-pixels"><use href="/assets/brand.svg#brand-pixel-1"/><use href="/assets/brand.svg#brand-pixel-2"/><use href="/assets/brand.svg#brand-pixel-3"/></g>
        <use class="ignition-loop" href="/assets/brand.svg#brand-loop"/>
      </g></svg><span>Boost</span></div>`;
    document.body.append(veil);
    frame=document.createElement('div');
    frame.className='studio-frame';frame.setAttribute('aria-hidden','true');
    frame.innerHTML='<div class="studio-halo"></div><div class="studio-sideglow"></div>';
    document.body.append(frame);
  }

  const monitorMarkup = '<header class="studio-live-head"><div><h2>实时用量</h2><p>近60秒 · 估算速率</p></div><span class="studio-live-state">正在连接</span></header>'+
    '<div class="studio-readout"><strong>—</strong><span>Token / 秒</span><small></small></div>'+
    '<div class="studio-plotwrap"><div class="studio-ticks" aria-hidden="true"></div><div class="studio-plot" tabindex="0" role="group" aria-label="估算速率曲线。左右方向键查看每秒实际入账，End返回最新一秒。" aria-describedby="studio-raw-detail"><svg viewBox="0 0 590 110" preserveAspectRatio="none" aria-hidden="true"><path class="studio-area"></path><path class="studio-stroke"></path><path class="studio-bridge"></path><path class="studio-markers"></path><path class="studio-cross"></path></svg></div></div>'+
    '<div class="studio-times" aria-hidden="true"><span></span><span></span><span></span></div>'+
    '<div class="studio-raw-detail" id="studio-raw-detail"></div>'+
    '<div class="studio-model-head"><h3>模型贡献<span class="studio-model-time"></span></h3><button type="button" class="studio-latest" hidden>回到最新</button></div><div class="studio-rows"></div><div class="studio-feed-note"></div>';

  function attachMonitor() {
    const mount=document.getElementById('studio-trend');
    if(!mount || !root.classList.contains('studio-active')){monitor=null;return;}
    if(monitor && monitor.parentElement===mount)return;
    monitor=document.createElement('section');monitor.className='studio-live panel';
    monitor.innerHTML=monitorMarkup;mount.append(monitor);
    const plot=monitor.querySelector('.studio-plot');
    const atX=x=>{
      const rect=plot.getBoundingClientRect();
      return displaySecond-59+Math.round(clamp((x-rect.left)/Math.max(1,rect.width),0,1)*59);
    };
    plot.addEventListener('pointermove',e=>{
      if(e.pointerType==='touch'||!snapshot||pinned!==null)return;
      const second=atX(e.clientX);if(hover!==second){hover=second;paint();}
    });
    plot.addEventListener('pointerleave',()=>{if(hover!==null){hover=null;paint();}});
    plot.addEventListener('click',e=>{if(!snapshot)return;pinned=atX(e.clientX);hover=null;paint();});
    plot.addEventListener('keydown',e=>{
      if(!snapshot)return;
      const end=displaySecond,start=end-59,current=pinned??hover??end;
      if(!['ArrowLeft','ArrowRight','Home','End','Escape'].includes(e.key))return;
      e.preventDefault();hover=null;
      if(e.key==='End'||e.key==='Escape')pinned=null;
      else pinned=e.key==='Home'?start:clamp(current+(e.key==='ArrowLeft'?-1:1),start,end);
      paint();
    });
    monitor.querySelector('.studio-latest').onclick=()=>{pinned=null;hover=null;paint();plot.focus();};
    paint();
  }

  // Only the display uses an estimate. Keep the server's observation buckets
  // intact for the breakdown, the quota forecast and keyboard inspection.
  function nextRate(previous, second, tokens, incomplete) {
    const gap = incomplete ? (previous?.gap || 0) + 1 : 0;
    if (incomplete && (!previous || gap > maxEstimatedSeconds)) return null;
    const state = previous ? {...previous} : {
      since:second, last:null, mass:0, span:0, cadence:0, level:0, rate:0, idle:false
    };
    state.gap = gap;
    if (tokens > 0) {
      // Weight batches by elapsed time. A first report has no known interval.
      const first = state.last === null || state.idle;
      // Until the second report, use a 15 s batch as a conservative prior.
      // Its duration must not outweigh a real, possibly one-second interval.
      const interval = first ? 15 : second-state.last;
      const weight = first ? 0 : state.provisional ? Math.min(.2, interval/(4*state.span)) : Math.exp(-interval / 12);
      state.provisional = first;
      state.mass = state.mass * weight + tokens;
      state.span = state.span * weight + interval;
      state.cadence = first ? interval : interval + weight*(state.cadence-interval);
      state.last = second;
      state.idle = false;
    }
    const quiet = second - (state.last ?? state.since);
    const expected = clamp(Math.ceil(state.cadence)+1, 3, 20);
    const stop = Math.max(20, expected+9);
    if (quiet >= stop) {
      state.idle = true;
      state.level = state.rate = 0;
    } else if (state.last !== null) {
      // Allow the next batch to arrive before fading out an idle session.
      const target = state.mass / state.span;
      state.level += (target - state.level) * .38;
      const fade = clamp((quiet - expected) / (stop - expected), 0, 1);
      state.rate = state.level * (1 - .09 * Math.min(1,quiet/expected)) *
        (1 - fade*fade*(3 - 2*fade));
    }
    return state;
  }

  function updateRates(data) {
    const start = data.second - 59;
    const next = new Map();
    const points = new Map(data.points.map(point => [point.second, point]));
    // Recompute from one seed so repeated responses for a second cannot add twice.
    if (snapshot && snapshot.started === data.started && data.second >= snapshot.second && rates.has(start-1)) {
      next.set(start-1, rates.get(start-1));
    }
    for (let second = Math.max(start, data.started); second <= data.second; second++) {
      const point = points.get(second);
      const valid = Number.isFinite(point?.tokens) && point.tokens >= 0;
      const partial = point?.partial ?? (second === data.second && data.partial);
      const value = nextRate(next.get(second-1), second, valid ? point.tokens : 0, !valid || partial);
      if (value) next.set(second, value);
    }
    rates = next;
    displaySecond = data.second;
  }

  function formatRate(value) {
    if (value === null) return '—';
    if (value > 0 && value < .1) return '<0.1';
    return count.format(value < 10 ? Number(value.toFixed(1)) : Math.round(value));
  }

  function showRate(node, target) {
    const readout = rateReadout;
    const instant = root.dataset.motion === 'off' || document.hidden;
    if (readout.node === node && readout.target === target && !instant) return;
    cancelAnimationFrame(readout.frame);
    const from = readout.node === node ? readout.value : null;
    readout.node = node;
    readout.target = target;
    if (instant || from === null || target === null || from === target) {
      readout.value = target;
      node.textContent = formatRate(target);
      return;
    }
    const began = performance.now();
    const draw = now => {
      if (!active || !node.isConnected) return;
      const t = root.dataset.motion === 'off' ? 1 : clamp((now - began) / 300, 0, 1);
      readout.value = t === 1 ? target : target + (from - target) * (1 - t) ** 2;
      node.textContent = formatRate(readout.value);
      if (t < 1) readout.frame = requestAnimationFrame(draw);
    };
    readout.frame = requestAnimationFrame(draw);
  }

  function chartData(start,selected,ceiling,offset=0) {
    const lines=[],bridges=[],areas=[],dots=[];
    let run=[], prev=null, dashed=false;
    const flush=()=>{
      if(!run.length)return;
      const path=smoothChartPath(run);
      (dashed?bridges:lines).push(path);
      areas.push(path+'L'+run.at(-1)[0]+' 110L'+run[0][0]+' 110Z');
      if(run.length===1)dots.push('M'+(run[0][0]-.9)+' '+run[0][1]+'h1.8');
      run=[];
    };
    for(const [second,value] of rates){
      if(second < start - (offset ? 1 : 0))continue;
      if(prev!==null && second!==prev+1)flush();
      const bridge = value.gap>0 || (run.length>0 && rates.get(prev).gap>0);
      if (run.length>1 && dashed!==bridge) {
        const joint=run.at(-1);
        flush();
        run.push(joint);
      }
      dashed=bridge;
      const head = second===displaySecond;
      const rate = head && offset ? value.rate + offset*((rates.get(second-1)?.rate ?? value.rate)-value.rate) : value.rate;
      const x=10*(second-start+(head?0:offset)),y=+(108-rate/ceiling*105).toFixed(2);
      run.push([x,y]);prev=second;
      if(second===selected)dots.push('M'+(x-1.4)+' '+y+'h2.8');
    }
    flush();
    return {line:lines.join(''),bridge:bridges.join(''),area:areas.join(''),dots:dots.join('')};
  }

  function drawChart(start, selected, inspecting) {
    const plot=monitor.querySelector('.studio-plot');
    const max=Math.max(0,...[...rates].filter(([s])=>s>=start).map(([,v])=>v.rate));
    const unit=Math.pow(10,Math.floor(Math.log10(max||1)));
    const ceiling=max ? ([1,2,4,5,8,10].find(v=>v*unit>=max)||10)*unit : 1;
    const old=plot.lastCeiling, end=displaySecond;
    const slide=plot.lastEnd===end-1 && rates.has(end-1) && rates.has(end) &&
      !inspecting && root.dataset.motion!=='off' && !document.hidden;
    plot.lastCeiling=ceiling;
    plot.lastEnd=end;
    cancelAnimationFrame(plot.slideFrame);
    const paths=['stroke','bridge','area','markers'].map(name=>plot.querySelector('.studio-'+name));
    const draw=offset=>{
      const scale=ceiling+((old||ceiling)-ceiling)*offset;
      const chart=chartData(start,selected,scale,offset);
      paths[0].setAttribute('d',chart.line);
      paths[1].setAttribute('d',chart.bridge);
      paths[2].setAttribute('d',chart.area);
      paths[3].setAttribute('d',chart.dots);
    };
    // Ease the old samples left by one second while the new tip stays on the
    // time cursor. Inspecting a point always uses its exact, final position.
    if(slide){
      const began=performance.now();
      const step=now=>{
        if(!active || !plot.isConnected || end!==displaySecond)return;
        const t=root.dataset.motion==='off' ? 1 : clamp((now-began)/300,.001,1);
        draw((1-t)**2);
        if(t<1)plot.slideFrame=requestAnimationFrame(step);
      };
      step(began);
    }else draw(0);
    return ceiling;
  }

  function paint() {
    if(!monitor?.isConnected || !active)return;
    const find=s=>monitor.querySelector(s);
    const latest = snapshot && rates.get(displaySecond);
    const status = !snapshot ? '正在连接' : !latest ? '等待完整采样' :
      displaySecond>snapshot.second ? '等待采样 · 估算中' : latest.gap ? '部分来源 · 估算中' :
      latest.idle ? '暂无新增' : '每秒更新';
    find('.studio-live-state').textContent=failure||status;
    showRate(find('.studio-readout strong'), latest?.rate ?? null);
    if(!snapshot){
      find('.studio-rows').textContent=failure?'等待重新连接本地采集器。':'正在等候第一条采样。';
      return;
    }
    const end=displaySecond,start=end-59;
    if(pinned<start)pinned=null;
    if(hover<start)hover=null;
    const second=pinned??hover??end;
    const points=snapshot.points;
    const point=points.find(p=>p.second===second);
    const selected=point?.models||[];
    find('.studio-readout small').textContent=(failure||end>snapshot.second?'上次采样 ':'')+time(snapshot.second);
    const inspecting = pinned !== null || hover !== null;
    const rawDetail = find('.studio-raw-detail');
    const pointPartial = point?.partial ?? (second===snapshot.second && snapshot.partial);
    const estimate = rates.get(second);
    const reading = estimate ? ' · 约'+formatRate(estimate.rate)+' Token/秒' : '';
    rawDetail.textContent = inspecting ? time(second) + ' · ' + (Number.isFinite(point?.tokens)
      ? '本秒入账 ' + count.format(point.tokens) + ' Token' + (pointPartial?'（部分来源）':'')
      : second<snapshot.started?'尚未开启Boost':'缺少采样') + reading : '悬停或点选曲线可查看该秒实际入账';
    find('.studio-model-time').textContent = ' · ' + time(second) + (point?' 实际入账':'') + (pointPartial?'（部分来源）':'');
    find('.studio-latest').hidden=pinned===null;
    const ceiling=drawChart(start,second,inspecting);
    find('.studio-cross').setAttribute('d','M'+10*(second-start)+' 0v110');
    const label=n=>n>=1e6?+(n/1e6).toFixed(2)+'M':n>=1e3?+(n/1e3).toFixed(2)+'k':count.format(n);
    find('.studio-ticks').innerHTML='<span>'+label(ceiling)+'</span><span>'+label(ceiling/2)+'</span><span>0</span>';
    const ticks=find('.studio-times').children;[start,start+30,end].forEach((t,i)=>ticks[i].textContent=time(t));
    const rows=find('.studio-rows');
    const recent=new Map();
    for(const p of points){
      for(const m of p.models || [])recent.set(JSON.stringify([m.model,m.source]),{...m,tokens:0,sessions:0});
    }
    for(const m of selected) recent.set(JSON.stringify([m.model,m.source]),m);
    if(!point || !recent.size){
      rows.textContent=point?'本分钟暂无模型计量记录。':'此秒缺少采样。';
    }else{
      rows.innerHTML=[...recent.values()].sort((a,b)=>b.tokens-a.tokens||String(a.model).localeCompare(String(b.model))).map(m=>{
        const percent=point.tokens>0?clamp(m.tokens/point.tokens*100,0,100):0;
        return '<div class="studio-model"><div class="studio-model-name"><b>'+escape(m.model||'未标注模型')+'</b><small>'+escape(m.source)+(m.sessions?' · '+count.format(m.sessions)+'个会话':'')+'</small></div><div class="studio-track" aria-hidden="true"><i style="width:'+percent+'%"></i></div><strong>'+count.format(m.tokens)+'</strong></div>';
      }).join('');
    }
    find('.studio-feed-note').textContent='速率按日志入账量和上报间隔估算，含缓存Token。'+
      ([...rates].some(([s,v])=>s>=start && v.gap)?'虚线表示采样不完整时的估算。':'')+
      (snapshot.sources?.length?'正在监听'+snapshot.sources.join('、')+'。':'');
  }

  // A slow response may span several ticks. Only advance the visual estimate,
  // never the raw snapshot or the last successful sampling time.
  function advanceEstimate() {
    if (!active || document.hidden || !snapshot) return;
    const next = nextRate(rates.get(displaySecond), displaySecond+1, 0, true);
    if (next) rates.set(displaySecond+1, next);
    displaySecond++;
    paint();
    if (next) estimateTimer=setTimeout(advanceEstimate,1000);
  }

  function cancel() {
    clearTimeout(timer);timer=0;
    clearTimeout(estimateTimer);
    if(request){request.abort();request=null;}
  }

  async function poll() {
    if(!active||document.hidden||request)return;
    const controller=new AbortController();
    request=controller;
    const timeout=setTimeout(()=>controller.abort(),6000);
    const began=performance.now();
    try{
      const res=await fetch('/api/live?monitor='+monitorId+'&after='+(snapshot?.second??-1),{cache:'no-store',signal:controller.signal});
      if(!res.ok)throw Error();
      const data=await res.json();
      if(!Number.isFinite(data.second)||!Array.isArray(data.points))throw Error();
      if(!active||request!==controller)return;
      clearTimeout(estimateTimer);
      updateRates(data);
      snapshot=data;failure='';
      estimateTimer=setTimeout(advanceEstimate,1350);
      window.dispatchEvent(new CustomEvent('boost-sample',{detail:data}));
    }catch{
      if(active && request===controller){
        failure='采样中断 · 重连中';
        window.dispatchEvent(new CustomEvent('boost-sample'));
      }
    }finally{
      clearTimeout(timeout);
      if(request===controller){
        request=null;paint();
        if(active&&!document.hidden)timer=setTimeout(poll,failure?1000:Math.max(30,850-(performance.now()-began)));
      }
    }
  }

  function sync() {
    if(!grip)return;
    if(!dragging && typeof prefs!=='undefined' && Number.isFinite(prefs.sidebarWidth) && prefs.sidebarWidth!==storedWidth)sidebarWidth(prefs.sidebarWidth);
    attachMonitor();
  }

  function displayMode(on) {
    root.classList.toggle('studio-active',on);
    // Re-render theme colors and swap the two dashboards under the middle of the fade.
    StudioInsights.apply();
    if(on){
      if(typeof state!=='undefined' && state.view!=='overview' && typeof selectView==='function')selectView('overview');
      attachMonitor();
    }else{
      monitor?.remove();monitor=null;
    }
  }

  function finishTransition(){
    clearTimeout(sceneTimer);
    clearTimeout(phaseTimer);
    root.dataset.boostPhase=active?'running':'off';
    if(root.classList.contains('studio-active')!==active)displayMode(active);
  }

  function setActive(on) {
    if(on===active)return;
    clearTimeout(sceneTimer);clearTimeout(phaseTimer);
    veil.style.setProperty('--veil-from',getComputedStyle(veil).opacity);
    active=on;
    root.dataset.boostPhase=on?'entering':'leaving';
    if(root.dataset.motion==='off')finishTransition();
    else{
      sceneTimer=setTimeout(()=>displayMode(on),on?550:leaveMs*.4);
      phaseTimer=setTimeout(finishTransition,on?enterMs:leaveMs);
    }
    toggle.setAttribute('aria-pressed',String(on));
    toggle.querySelector('.studio-mode-label').textContent=on?'退出Boost':'开启Boost';
    pinned=null;hover=null;snapshot=null;failure='';
    rates.clear();
    cancelAnimationFrame(rateReadout.frame);
    rateReadout.node=null;
    window.dispatchEvent(new CustomEvent('boost-sample'));
    if(on){
      monitorId=Array.from(crypto.getRandomValues(new Uint8Array(16)),byte=>byte.toString(16).padStart(2,'0')).join('');
      poll();
    }else{
      cancel();
      fetch('/api/live/stop',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-Infinite-Token':'1'},body:JSON.stringify({monitor:monitorId})}).catch(()=>{});
      monitorId=null;
    }
  }

  function init() {
    root.dataset.boostPhase='off';
    setupRail();setPerimeter();
    toggle=document.createElement('button');toggle.type='button';toggle.className='studio-toggle';
    toggle.setAttribute('aria-pressed','false');
    toggle.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 2-10 12h7l-1 8 10-12h-7z"/></svg><span class="studio-mode-label">开启Boost</span><i aria-hidden="true"></i>';
    const bar=document.querySelector('.topbar');bar.insertBefore(toggle,bar.querySelector('.top-actions'));
    toggle.onclick=()=>setActive(!active);
    window.addEventListener('studio-preferences',()=>{
      if(root.dataset.motion==='off' && ['entering','leaving'].includes(root.dataset.boostPhase))finishTransition();
    });
    document.addEventListener('visibilitychange',()=>{
      if(document.hidden){cancel();return;}
      if(active){
        failure='正在恢复采样';
        paint();
        poll();
      }
    });
    window.addEventListener('pagehide',cancel);
    window.addEventListener('pageshow',()=>{if(active&&!request){clearTimeout(timer);poll();}});
    sync();
  }
  window.InfiniteBoost={sync,setActive,get active(){return active;}};
  init();
})();
