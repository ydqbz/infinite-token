/* Infinite Token · 启动动效
 * Only the first visible launch is eligible. Loading the ledger and sending
 * desktop readings never depend on this animation or its completion promise.
 */
(() => {
  'use strict';
  const root=document.documentElement;
  const motion=matchMedia('(prefers-reduced-motion: reduce)');
  if(document.hidden || motion.matches || location.hash ||
     performance.getEntriesByType('navigation')[0]?.type==='reload')return;

  const full=1500;
  const controller=new AbortController(), {signal}=controller;
  let frame,observer,canvas,title,resolve,timeout;
  let foreground=!window.chrome?.webview,loaded=false,playing=false;
  const done=new Promise(complete=>{resolve=complete});
  function finish(){
    if(signal.aborted)return;
    controller.abort();
    clearTimeout(timeout);
    cancelAnimationFrame(frame);
    observer?.disconnect();
    if(canvas){canvas.width=0;canvas.remove()}
    title?.remove();
    delete root.dataset.launch;
    delete window.TokenStartup;
    resolve();
  }
  function start(){
    if(!foreground||!loaded||playing||signal.aborted)return;
    if(document.hidden||motion.matches||root.dataset.motion!=='on')return finish();
    playing=true;
    clearTimeout(timeout);
    timeout=setTimeout(finish,full+1050);
    try{animate()}catch(error){fail(error)}
  }
  function fail(error){
    finish();
    console.warn('启动动画已跳过',error);
  }
  window.TokenStartup={done,finish,desktop(hidden){
    if(hidden)return finish();
    foreground=true;
    start();
  }};
  // Install the background before the body paints. Fail open on a slow
  // preference request or missing WebView2 handshake, without a late replay.
  root.dataset.launch='waiting';
  timeout=setTimeout(finish,1200);
  window.addEventListener('pagehide',finish,{signal});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)finish()},{signal});
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation()}
    finish();
  },{capture:true,signal});
  document.addEventListener('pointerdown',event=>{
    event.preventDefault();
    event.stopImmediatePropagation();
    finish();
  },{capture:true,signal});
  motion.addEventListener('change',finish,{signal});
  document.addEventListener('DOMContentLoaded',async()=>{
    try{
      await prefsReady;
      loaded=true;
      start();
    }catch(error){fail(error)}
  },{once:true,signal});

  function animate(){
    const actual=document.querySelector('.brand-mark'), label=document.querySelector('.brand span');
    const dots=Array.from(actual.querySelectorAll('rect'),rect=>
      [rect.x,rect.y,rect.width,rect.height].map(v=>v.baseVal.value));
    const PI=Math.PI, DEG=PI/180, {cos,sin,abs,pow}=Math;
    const clamp=(a,lo=0,hi=1)=>Math.min(hi,Math.max(lo,a)), lerp=(x,y,a)=>x+(y-x)*a;
    const range=(t,a,b)=>clamp((t-a)/(b-a)), smooth=(t,a,b)=>{let v=range(t,a,b);return v*v*(3-2*v)};
    const leave=(t,a,b)=>1-pow(1-range(t,a,b),3);
    const rnd=i=>{let n=sin(763.91*i+12.714)*42162.813;return n-Math.floor(n)};
    const split=a=>[1,3,5].map(i=>parseInt(a.slice(i,i+2),16));
    const mix=(a,b,k)=>{let v=split(b);return '#'+split(a).map((x,i)=>Math.round(lerp(x,v[i],k)).toString(16).padStart(2,'0')).join('')};
    function readTheme(){
      // StudioInsights writes validated hex values to the root's inline style.
      // Reading those avoids the interpolated rgb() values of @property colors.
      const color=key=>root.style.getPropertyValue('--'+key).trim();
      const bg=color('bg'),panel=color('panel'),accent=color('accent');
      const base=color('bg-ink'),main=color('brand-dot'),bright=root.style.colorScheme==='light';
      const shade=mix(main,bg,.27),glare=mix(main,'#ffffff',bright?.43:.83);
      return {bg,panel,accent,base,main,shade,glare,bright,pale:mix(main,base,.63)};
    }
    let palette=readTheme();
    const axis=actual.querySelector('path'), length=axis.getTotalLength(), count=360;
    const points=Array.from({length:count+1},(_,i)=>{
      const v=axis.getPointAtLength((1-i/count)*length);
      return [v.x,v.y]
    });
    function point(x){
      let f=clamp(x)*count,i=Math.min(count-1,Math.floor(f)),a=points[i],b=points[i+1];
      return [lerp(a[0],b[0],f-i),lerp(a[1],b[1],f-i)]
    }
    canvas=document.createElement('canvas');
    title=document.createElement('span');
    // Prefer the software 2D path for this one short scene. On a cold WebView,
    // compiling the gradient and shadow shaders can swallow the whole stroke.
    const c=canvas.getContext('2d',{alpha:true,willReadFrequently:true});
    if(!c)return finish();
    canvas.className='launch-canvas';
    title.className='launch-title';
    canvas.setAttribute('aria-hidden','true');
    title.setAttribute('aria-hidden','true');
    title.textContent=label.textContent;
    document.body.append(canvas,title);
    root.dataset.launch='playing';
    let w,h,box,letter,markSide,endTitle,letterW,letterH,fontSize;
    let needsLayout=true,epoch,previous,elapsed=0;
    const invalidate=()=>{needsLayout=true};
    observer=new ResizeObserver(invalidate);
    observer.observe(canvas);observer.observe(actual);observer.observe(label);
    window.addEventListener('resize',invalidate,{signal});
    window.addEventListener('studio-preferences',()=>{
      if(root.dataset.motion!=='on')return finish();
      palette=readTheme();invalidate();
    },{signal});
    const opacity=(a,fn)=>{if(a<=.001)return;c.save();c.globalAlpha*=clamp(a);fn();c.restore()};
    function layout(){
      title.style.transform='none';
      const bounds=canvas.getBoundingClientRect();
      w=bounds.width;h=bounds.height;
      if(!w||!h)return;
      // Bound the raster work on high-DPI screens. Text and the final SVG stay native.
      const dpr=Math.min(clamp(window.devicePixelRatio||1,1,2),Math.sqrt(1450000/(w*h)));
      const cw=Math.round(w*dpr),ch=Math.round(h*dpr);
      if(canvas.width!==cw||canvas.height!==ch){canvas.width=cw;canvas.height=ch}
      const offset=el=>{let b=el.getBoundingClientRect();return b.width*b.height>1?{x:b.left-bounds.left,y:b.top-bounds.top,w:b.width,h:b.height}:null};
      box=offset(actual);letter=offset(label);
      markSide=Math.min(h*.449,w*.554);
      const style=getComputedStyle(label);
      fontSize=Math.max(19,Math.min(w*.084,h*.056));
      title.style.fontFamily=style.fontFamily;title.style.fontWeight=style.fontWeight||'600';
      title.style.letterSpacing=style.letterSpacing==='normal'?'-.035em':(parseFloat(style.letterSpacing)/parseFloat(style.fontSize))+'em';
      title.style.fontSize=fontSize+'px';
      letterW=title.getBoundingClientRect().width;letterH=title.getBoundingClientRect().height;
      endTitle=letter?letter.w/letterW:0;
      needsLayout=false;
    }
    function glow(x,y,rx,ry,tint,alpha=1){
      if(alpha<=0||rx<.001||ry<.001)return;
      c.save();c.translate(x,y);c.scale(rx,ry);c.globalAlpha*=clamp(alpha);
      const g=c.createRadialGradient(0,0,0,0,0,1);
      g.addColorStop(0,tint);g.addColorStop(.3,tint+'9c');g.addColorStop(.72,tint+'28');g.addColorStop(1,tint+'00');
      c.fillStyle=g;c.fillRect(-1,-1,2,2);c.restore()
    }
    function stroke(path,width,paint,cap='butt'){
      c.strokeStyle=paint;c.lineWidth=width;c.lineJoin='round';c.lineCap=cap;c.stroke(path)
    }
    function track(a,b){
      let path=new Path2D();path.moveTo(...point(a));
      for(let i=Math.floor(a*count)+1;i<b*count;i++)path.lineTo(...points[i]);
      path.lineTo(...point(b));return path
    }
    function atmosphere(ms,cx,cy){
      const {bg,main,panel,bright,accent}=palette;
      const open=leave(ms,0,655),fade=1-smooth(ms,930,1330);
      const K=Math.min(w,h*1.85);
      opacity((.44+.56*open)*fade,()=>{
        glow(cx,cy,K*.59,h*.76,mix(bg,panel,.31),.76);
        glow(cx+K*.012,cy+K*.024,K*.335,K*.211,accent,bright?.096:.215);
        glow(cx,cy,K*.22,K*.14,main,bright?.039:.07)
      });
      // 细线的轮廓与用量总览的水印相呼应。它们不承担进度指示。
      opacity((.19+.81*smooth(ms,0,475))*fade,()=>{
        let line=c.createLinearGradient(0,0,w,0);
        [0,.11,.29,.42,.53,.62,.76,.92,1].forEach((x,i)=>line.addColorStop(x,main+['05','32','65','15','00','1a','72','33','08'][i]));
        for(let i=0;i<19;i++){
          let y=(i-9)/9,p=new Path2D();
          p.moveTo(-.05*w,cy+h*(.18+.093*y-.037*open));
          p.bezierCurveTo(.19*w,cy+h*(.26+.21*y-.18*open),.26*w,cy+h*(-.27-.085*y+.19*open),.49*w,cy+h*.016);
          p.bezierCurveTo(.75*w,cy+h*(.36+.14*y-.21*open),.81*w,cy+h*(-.33-.15*y+.08*open),1.04*w,cy+h*(-.18+.07*y+.12*open));
          opacity(.63-.23*abs(y),()=>stroke(p,Math.max(.55,h/1500),line))
        }
      });
      // 只保留少量沿切向滑过的方形光点。
      opacity(fade*smooth(ms,15,400),()=>{
        for(let i=0;i<54;i++){
          const a=rnd(i+126)*2*PI,r=(.07+.32*rnd(i+27))*(.78+.29*open);
          const x=cx+K*r*cos(a),y=cy+K*.52*r*sin(a)-.074*(x-cx);
          const sz=K*(.00043+rnd(i+130)*.00091);
          opacity((.095+.45*rnd(62+i))*pow(sin(PI*clamp((ms-80*rnd(i))/(1230+180*rnd(i)))),2),()=>{
            c.translate(x,y);c.rotate(-.2269);c.fillStyle=main;c.fillRect(-sz/2,-sz/2,sz,sz)
          })
        }
      })
    }
    function pixels(ms,land){
      const {main,accent,glare,bright}=palette;
      dots.forEach(([x,y,s,b],i)=>{
        const start=4+i*67,z=range(ms,start,start+263),a=leave(ms,start,start+263),snap=sin(z*PI);
        const dx=x-22*(1-a)+.86*snap,dy=y+3.6*(1-a)-1.65*snap;
        const size=.38+.62*a+.104*snap;
        opacity(smooth(ms,start,start+90),()=>{
          if(ms<420){
            const g=c.createLinearGradient(dx-19,0,dx,0);g.addColorStop(0,main+'00');g.addColorStop(1,main+'9f');
            opacity((1-z)*.72,()=>{c.fillStyle=g;c.fillRect(dx-19,dy+b*.5-.22,20,.44)})
          }
          const glowPower=(.27+.45*snap)*(1-land);
          glow(dx+s/2,dy+b/2,s*2.25,b*2.25,main,glowPower*(bright?.3:.63));
          c.translate(dx+s/2,dy+b/2);c.rotate(-.32*(1-a));c.scale(size,size);
          const g=c.createLinearGradient(-s*.32,-b*.5,s*.28,b*.5);
          g.addColorStop(0,mix(glare,main,.15+.85*land));g.addColorStop(.42,main);g.addColorStop(1,mix(accent,main,.38+.62*land));
          c.fillStyle=g;c.fillRect(-s/2,-b/2,s,b)
        })
      })
    }
    function drawLoop(ms,land){
      const {main,accent,base,pale,bright,glare,shade,bg}=palette;
      const u=range(ms,226,866),trace=u*u*(3-2*u)*.74+u*.26;
      if(trace<=0)return;
      const all=track(0,trace);
      const heat=smooth(ms,222,338)*(1-smooth(ms,828,898));
      // 外侧反光和内侧阴影分开绘制，后经过交点的一笔覆盖前一笔。
      const satin=c.createLinearGradient(30,24,85,65);
      [pale,main,mix(main,glare,.56),glare,main,shade].forEach((v,i)=>satin.addColorStop([0,.21,.41,.57,.81,1][i],mix(v,base,land)));
      const segment=(path,top)=>{
        if(!top)opacity((1-land)*(bright?.2:.32),()=>{
          c.shadowColor=main;c.shadowBlur=14;stroke(path,7.8,main)
        });
        stroke(path,8,satin);
        opacity((1-land)*.5,()=>{c.translate(0,-.27);stroke(path,7.4,satin)});
        opacity((1-land)*.27,()=>{c.translate(.05,-.4);stroke(path,6.9,glare)});
        opacity((1-land)*.93,()=>stroke(path,6.46,satin))
      };
      segment(all,false);
      if(trace>.66){
        // 交叉阴影采用径向渐隐，避免高分屏上出现矩形裁切痕迹。
        opacity(.56*(1-land),()=>{
          const shadeCross=c.createRadialGradient(54,46,2,54,46,11);
          shadeCross.addColorStop(0,bg);shadeCross.addColorStop(1,bg+'00');
          stroke(track(.63,trace),10.4,shadeCross)
        });
        segment(track(.63,trace),true);
      }
      // 移动高光由一条连续光带构成，收笔后变回与侧栏相同的平面图标。
      const [x,y]=point(trace);
      opacity(heat,()=>{
        for(let j=9;j>0;j--){
          let from=Math.max(0,trace-j*.014);
          opacity(.125,()=>stroke(track(from,trace),7.7,glare,'round'))
        }
        glow(x,y,13,13,main,bright?.36:.76);
        glow(x,y,6,6,'#ffffff',bright?.74:.99);
        glow(x,y,10,.72,'#ffffff',.79);
        c.fillStyle='#ffffff';c.beginPath();c.arc(x,y,.87,0,2*PI);c.fill();
        for(let i=0;i<20;i++){
          const v=(ms*.002+rnd(i*5+10))%1;
          const [px,py]=point(trace-.19*v);
          if(trace<.19*v)continue;
          const a=2*PI*rnd(i+288),r=4+v*6*rnd(i+66);
          const d=.18+.49*rnd(i+53);opacity(.81*(1-v),()=>{c.fillStyle=pale;c.fillRect(px+cos(a)*r,py+sin(a)*r,d,d)})
        }
      })
    }
    function paint(t){
      if(needsLayout)layout();
      if(!w||!h)return;
      c.setTransform(canvas.width/w,0,0,canvas.height/h,0,0);c.clearRect(0,0,w,h);
      const fly=range(t,1060,1500),land=fly<.5?4*fly**3:1-(-2*fly+2)**3/2;
      const settled=smooth(t,965,1445);
      const fade=1-smooth(t,1370,1485);

      const cx=w*.5,cy=h*.441;

      const size=markSide*(.923+.077*leave(t,0,720)+.009*sin(PI*range(t,826,1062)));
      const s=lerp(size,box?Math.min(box.w,box.h):size*.92,land);
      const bx=box?box.x+box.w/2:cx,by=box?box.y+box.h/2:cy;
      const gap=letter?Math.min(17,w*.019)*smooth(land,.54,.89)*(1-smooth(land,.89,.995)):0;
      const x=lerp(cx,bx,land)-gap,y=lerp(cy,by,land)-sin(PI*land)*Math.min(h*.067,65);
      const open=smooth(t,1140,1405);
      if(box && open>0){
        // 焦点附近保持底色，先揭开外围页面，避免两层文字交叠。
        const inner=(1-open)*Math.hypot(w,h)+s*.75+140*(1-smooth(t,1350,1440));
        const outer=inner+Math.min(450,w*.41);
        const veil=c.createRadialGradient(x,y,inner,x,y,outer);
        veil.addColorStop(0,palette.bg);veil.addColorStop(1,palette.bg+'00');
        c.fillStyle=veil;
      }else c.fillStyle=palette.bg;
      opacity(fade,()=>c.fillRect(0,0,w,h));atmosphere(t,cx,cy);
      opacity(box?1:fade,()=>{
        c.translate(x,y);c.scale(s/96,s/96);
        c.translate(2,0);c.rotate(-13*DEG);c.translate(-50,-48);
        pixels(t,settled);drawLoop(t,settled)
      });
      const titleEnter=leave(t,602,953);
      const titleScale=lerp(.957+.043*titleEnter,letter?endTitle:.88,land);
      let centerTitleY=cy+size*.333+fontSize*.66+fontSize*.46*(1-titleEnter);
      const labelX=lerp(cx,letter?letter.x+letter.w*.5:cx,land);
      const labelY=lerp(centerTitleY,letter?letter.y+letter.h*.5:centerTitleY,land)-sin(PI*land)*Math.min(h*.043,45);
      title.style.opacity=String(smooth(t,605,844)*(letter?1:fade));
      title.style.transform='translate3d('+(labelX-titleScale*letterW*.5)+'px,'+(labelY-titleScale*letterH*.5)+'px,0) scale('+titleScale+')';
    }
    function tick(now){
      if(signal.aborted)return;
      if(epoch===undefined)epoch=previous=now;
      // Do not skip the entire trace if WebView2 stalls on its first paint.
      // Limit recovery to 850 ms so slow hardware still reaches the dashboard.
      elapsed=Math.max(elapsed+Math.min(64,now-previous),now-epoch-850);
      previous=now;
      if(elapsed>=full||document.hidden)return finish();
      try{
        paint(elapsed);
        frame=requestAnimationFrame(tick);
      }catch(error){fail(error)}
    }
    paint(0);
    frame=requestAnimationFrame(tick);
  }
})();
