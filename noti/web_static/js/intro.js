/* Campus / Pocket Sky. The two models are original multi-angle renders.
   No WebGL compilation, fake network progress or separate loading timers. */
(() => {
  const $=s=>document.querySelector(s);
  const root=document.documentElement, stage=$('#splash'), shell=$('#shell');
  const brand=$('#brand-home'), flight=$('#flight'), tag=$('#splashTag'), sky=$('#splashSky');
  const hero=$('#hero'), mark=$('#brand-mark'), mascot=$('#mascot');
  const mobile=matchMedia('(max-width:960px)'), motion=matchMedia('(prefers-reduced-motion: reduce)');
  const paused=()=>motion.matches||root.dataset.motion==='paused';
  const blocked=()=>document.querySelector('#onboarding:not([hidden]),#token-hint:not([hidden]),#announce-modal:not([hidden])');
  let running=false, timelines=[], frameID, waveID, idleID, focusBefore;
  const home=()=>mobile.matches?$('#mobileSlot'):$('#brandSlot');
  const place=()=>{home().append(brand);$('#flightSlot').append(flight)};
  const smooth=t=>t*t*(3-2*t);
  const clamp=t=>Math.max(0,Math.min(t,1));
  const shift=(x,y,s=1)=>'translate3d('+x+'px,'+y+'px,0) scale('+s+')';
  const ready=img=>img.decode?.().catch(()=>{})||Promise.resolve();

  function model(element,name){
    const still=element.querySelector('img'), canvas=document.createElement('canvas');
    const atlas=new Image(),ctx=canvas.getContext('2d');
    let prev=-1,loaded=false,loadedAt=0;
    canvas.setAttribute('aria-hidden','true');
    canvas.hidden=true;
    element.append(canvas);
    function fitFrame(size){
      // Default canvas buffer: 300 × 150. Width alone matches a 300px guide tile.
      if(canvas.width!==size)canvas.width=size;
      if(canvas.height!==size)canvas.height=size;
    }
    function load(){
      if(!ctx||atlas.src)return;
      atlas.onload=async()=>{
        await ready(atlas);
        const n=atlas.naturalWidth/7;
        if(n%1||n*3!==atlas.naturalHeight)return;
        loadedAt=performance.now();
        loaded=true;
      };
      const src=NotiSkin.images[name+'-poses'];
      if(src)atlas.src=src;
      else NotiSkin.load('campus-film').then(ok=>{if(ok&&!atlas.src)load()});
    }
    function pose(amount){
      if(!loaded||paused())return;
      // Blend premultiplied samples so slow turns don't snap to the next pose.
      const reveal=running?smooth(clamp((performance.now()-loadedAt)/135)):1;
      const position=Math.round(clamp(.5+(amount-.5)*reveal)*20*32)/32;
      if(prev===position)return;
      prev=position;
      const n=atlas.naturalWidth/7;
      fitFrame(n);
      const base=Math.floor(position),fraction=position-base;
      const sample=id=>ctx.drawImage(atlas,(id%7)*n,Math.floor(id/7)*n,n,n,0,0,n,n);
      if(position!==10){
        ctx.clearRect(0,0,n,n);
        ctx.globalAlpha=1-fraction;
        sample(base);
        if(fraction){
          ctx.globalCompositeOperation='lighter';
          ctx.globalAlpha=fraction;
          sample(base+1);
          ctx.globalCompositeOperation='source-over';
        }
        ctx.globalAlpha=1;
      }
      still.hidden=position!==10;
      canvas.hidden=position===10;
    }
    // One exact pose per paint. Blending consecutive renders used to
    // double the eyes, the rings and both hands when the guide turned.
    function guide(image,id,cols){
      if(!ctx || paused() || !image?.width)return false;
      const size=image.width/cols;
      if(size%1 || image.height!==image.width)return false;
      if(prev===id && canvas.width===size && !canvas.hidden)return true;
      fitFrame(size);
      ctx.globalCompositeOperation='copy';
      ctx.drawImage(image,(id%cols)*size,Math.floor(id/cols)*size,size,size,0,0,size,size);
      ctx.globalCompositeOperation='source-over';
      still.hidden=true;canvas.hidden=false;prev=id;
      return true;
    }

    return {pose,load,guide,reset(){prev=-1;still.hidden=false;canvas.hidden=true}};
  }
  const bot=model(mascot,'mascot'), logo=model(mark,'mark');
  const loadArt=()=>{bot.load();logo.load()};
  // The guide is rendered at 864², sampled at display cadence, with no
  // crossfade between different poses. Decode only three 3×3 sheets at a
  // time and explicitly release each ImageBitmap when it leaves the window.
  function guideReel(){
    const tiles = new Map();
    let start=0, ended=false, lastHD=-1;
    function queue(i){
      if(i>=17 || ended || tiles.has(i))return;
      const slot={};tiles.set(i,slot);
      const key='cast-'+i;
      slot.ready=NotiSkin.load(key).then(async ok=>{
        if(!ok || ended || i<start)return;
        const data=NotiSkin.images[key];
        if(!data)return;
        const bytes=Uint8Array.fromBase64 ? Uint8Array.fromBase64(data) :
          Uint8Array.from(atob(data), c=>c.charCodeAt(0));
        const bitmap=await createImageBitmap(new Blob([bytes],{type:'image/webp'}));
        if(ended || i<start || bitmap.width!==2592 || bitmap.height!==2592){
          bitmap.close();return;
        }
        slot.bitmap=bitmap;
      }).catch(()=>{}); // The compact guide is always available offline.
    }
    function advance(i){
      if(ended)return;
      if(i!==start){
        for(const [n,slot] of tiles)if(n<i){slot.bitmap?.close();tiles.delete(n)}
        start=i;
      }
      queue(i);queue(i+1);queue(i+2);
    }
    advance(0);
    return {
      ready:tiles.get(0).ready,
      draw(phase){
        const id=Math.round(clamp((phase-.05)/.93)*152), page=Math.floor(id/9);
        advance(page);
        const image=tiles.get(page)?.bitmap;
        if(image){
          lastHD=phase;
          return bot.guide(image,id%9,3);
        }
        // Allow an in-flight decode a few frames to finish without
        // flipping the output back to 300px at a sheet boundary.
        return lastHD>=0 && phase-lastHD<.036;
      },
      close(){
        ended=true;
        for(const slot of tiles.values())slot.bitmap?.close();
        tiles.clear();
      }
    };
  }
  let reel=null;
  function releaseReel(){reel?.close();reel=null}

  function stop(){
    releaseReel();
    queued++;
    clearTimeout(window.notiSafety);
    cancelAnimationFrame(frameID);
    timelines.forEach(a=>a.cancel());timelines=[];
    bot.reset();logo.reset();place();
    $('#mobileSlot').style.removeProperty('width');
    brand.inert=flight.inert=false;
    flight.style.removeProperty('width');flight.style.removeProperty('height');
    current=target=.5;waveID=idleID=0;
    shell.inert=false;
    running=false;
    root.classList.remove('launch');
    stage.classList.remove('ready');
    scene.hidden=true;scene.width=scene.height=1;
    // The one-shot guide atlas alone is ~28 MiB decoded. Do not retain it while planning.
    for(const key of Object.keys(art))delete art[key];
    if(!blocked()){
      const next=$('#journey:not([hidden]) #journey-action')||focusBefore;
      if(next?.isConnected)next.focus({preventScroll:true});
    }
    focusBefore=null;
  }
  function tween(node,frames,duration,delay=0,easing='cubic-bezier(.22,.74,.18,1)'){
    const a=node.animate(frames,{duration,delay,easing,fill:'both'});
    timelines.push(a);return a;
  }
  const scene=$('#campusStage');
  const art={};
  let queued=0;
  function loadSet(){
    if(art.guide||!window.NotiCampus)return;
    for(const key of ['guide',...NotiCampus.pieces]){
      const img=new Image();
      if(!NotiSkin.images[key])continue;
      img.src=NotiSkin.images[key];
      art[key]=img
    }
  }
  function attach(W,H,targets){
    const ctx=scene.getContext('2d',{alpha:true});
    if(!ctx)return null;
    // Native device pixels up to UHD. Preserve native CSS resolution
    // on QHD monitors even when the OS scale is 100%.
    const dpr=Math.min(window.devicePixelRatio||1,3,Math.sqrt(8388608/(W*H)));
    scene.width=Math.round(W*dpr);scene.height=Math.round(H*dpr);
    ctx.setTransform(scene.width/W,0,0,scene.height/H,0,0);
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality='medium';
    const make=(w,h)=>{const c=document.createElement('canvas');c.width=w;c.height=h;return c};
    const render=NotiCampus.create(ctx,W,H,targets,art,make);
    render(0);return render
  }
  function play(){
    if(running||paused()||!stage.animate){if(!running)stop();return}
    const H=innerHeight,W=innerWidth;
    if(blocked()||H<355||W<310||hero.closest('[hidden]')||!window.NotiCampus||document.hidden){stop();return}
    cancelAnimationFrame(waveID);cancelAnimationFrame(idleID);
    running=true;
    if(document.activeElement?.id==='skip')document.activeElement.blur();
    clearTimeout(window.notiSafety);window.notiSafety=setTimeout(stop,5000);
    root.classList.add('launch');
    window.scrollTo({top:0,left:0,behavior:'instant'});
    focusBefore=document.activeElement!==document.body?document.activeElement:null;
    const h=hero.getBoundingClientRect(),b=brand.getBoundingClientRect(),f=flight.getBoundingClientRect();
    if(!h.width||!b.width||!f.width){stop();return}
    const stats=Array.from(document.querySelectorAll('#stats .metric img'));
    const targets=stats.map(img=>{
      const r=img.getBoundingClientRect();
      return {x:r.left+r.width/2,y:r.top+r.height/2,size:r.width}
    });
    shell.inert=true;
    $('#skip').focus({preventScroll:true});
    if(mobile.matches)$('#mobileSlot').style.width=b.width+'px';
    stage.append(brand,flight);
    brand.inert=flight.inert=true;
    const {total,dock,end,guideEnd}=NotiCampus;
    const shot=NotiCampus.view(W,H),duration=total-dock;
    const glide='cubic-bezier(.59,0,.18,1)';
    const ratio=Math.max(W/h.width,H/h.height);
    const startSky=shift((W-h.width*ratio)*.57,(H-h.height*ratio)*.5,ratio);
    sky.style.width=h.width+'px';sky.style.height=h.height+'px';
    sky.style.bottom=sky.style.right='auto';
    // Lay the group out at its *largest* size; the compositor only
    // scales down to the actual hero slot. A small filtered layer is
    // otherwise cached at banner resolution and magnified more than 2x.
    const flightBase=Math.max(1,shot.height/f.height*1.08);
    flight.style.width=f.width*flightBase+'px';
    flight.style.height=f.height*flightBase+'px';
    const lock=brand.getBoundingClientRect(),letter=mark.getBoundingClientRect();
    const type=NotiCampus.lettering(shot,lock.width,lock.height);
    const at=(x,y,s)=>({transform:shift(x,y,s)});
    const nameAt=(y,s)=>at(shot.wordX-lock.width*s/2,y-lock.height*s/2,s);
    const signature=nameAt(shot.wordY,type.full);
    tag.style.top=(shot.wordY+lock.height*type.full*.632)+'px';
    tag.style.left=shot.wordX+'px';
    const fs=shot.height/f.height,fx=shot.x-f.width*fs*.555,fy=shot.y-shot.height*.5;
    let draw=null;
    if(targets.length===4)try{draw=attach(W,H,targets)}catch(err){console.warn('Noti: static sky fallback',err)}
    scene.hidden=!draw;
    stage.classList.add('ready');
    const radius=getComputedStyle(hero).borderRadius;
    const enter=tween(flight,[at(fx,fy,fs/flightBase),at(f.left,f.top,1/flightBase)],duration,dock,glide);
    tween(sky,[{transform:startSky,borderRadius:'0px'},{transform:shift(h.left,h.top),borderRadius:radius}],duration,dock,glide);
    tween($('#curtain'),[{opacity:1},{opacity:0}],510,dock+256);
    tween($('.hello'),[{opacity:0,transform:shift(0,12)},{opacity:1,transform:shift(0,0)}],449,dock+676);
    tween(sky,[{opacity:1},{opacity:0}],275,total-280);
    tween($('#stats'),[{opacity:0,transform:shift(0,14)},{opacity:1,transform:shift(0,0)}],506,dock+342);
    tween($('.dash'),[{opacity:0,transform:shift(0,16)},{opacity:1,transform:shift(0,0)}],531,dock+468);
    if(draw)stats.forEach(img=>tween(img,[{opacity:0},{opacity:1}],110,3910,'linear'));
    // Use the true logo throughout, from the small masthead to the large lockup.
    // On tablet/phone, align to the icon box (the rest of the word is hidden at home).
    const dest=mobile.matches?at(b.left+(b.width-letter.width)/2,b.top+(b.height-lock.height)/2,1):at(b.left,b.top,1);
    tween(brand,[
      {...nameAt(shot.headY,type.small),offset:0},
      {...nameAt(shot.headY,type.small),offset:2040/total,easing:'ease-in-out'},
      {...signature,offset:2640/total},
      {...signature,offset:dock/total,easing:glide},
      dest
    ],total,0,'linear');
    if(shot.tall)tween(brand,[0,1990,2110,2410,2580,total].map(t=>({offset:t/total,opacity:type.alpha(t)})),total,0,'linear');
    if(mobile.matches)tween(brand.querySelector('strong'),[{opacity:1},{opacity:0}],365,dock+145);
    tween(tag,[{opacity:0,translate:'0 8px'},{opacity:1,translate:'0 0',offset:.29},{opacity:1,translate:'0 0',offset:.72},{opacity:0,translate:'0 -6px'}],810,2370,'linear');
    tween($('#skip'),[{opacity:1},{opacity:0}],210,dock+621);
    const poses=Array.from({length:151},(_,i)=>{
      const a=NotiCampus.actor(i*18);
      return {transform:'translate3d('+a.x+'%,'+a.y+'%,0) rotate('+a.spin+'deg) scale('+a.scale+')'}
    });
    tween(mascot,poses,2700,0,'linear');
    tween($('.glider'),[{opacity:0,transform:shift(-62,22,.79)},{opacity:1,transform:shift(0,0)}],741,1650);
    tween($('.glider'),[{clipPath:'inset(0 0 0 41%)'},{clipPath:'inset(0 0 0 0%)'}],554,dock+302,'ease-in-out');
    flight.querySelectorAll('.starlet').forEach((el,i)=>tween(el,[{opacity:0,scale:'.1',rotate:'-65deg'},{opacity:1,scale:'1.14',rotate:'6deg',offset:.67},{opacity:1,scale:'1',rotate:'0deg'}],486,1360+i*147,'ease-out'));
    tween($('.starlet'),[{translate:'87% -55%'},{translate:'0 0'}],700,dock+140,'ease-in-out');
    let prior=-1;
    const useGuide=art.guide?.naturalWidth===2700&&art.guide.naturalHeight===2700;
    if(!useGuide)bot.load();
    const animate=()=>{
      if(!running)return;
      const t=enter.currentTime||0;
      if(t>prior){
        if(draw&&t<end){
          try{draw(t)}catch(err){scene.hidden=true;draw=null;console.warn('Noti: scenery paused',err)}
        }else if(draw){scene.hidden=true;draw=null;scene.width=scene.height=1}
        if(t<guideEnd){
          const phase=t/guideEnd;
          if(!reel?.draw(phase) && !(useGuide && bot.guide(art.guide,Math.round(phase*80),9)))bot.pose(.13+.73*smooth(clamp(t/1550))-.36*smooth(clamp((t-1550)/987)))
        }else if(prior<guideEnd){releaseReel();bot.reset()}
        logo.pose(.5+.38*Math.sin(Math.PI*smooth(clamp((t-1990)/709)))-.23*Math.sin(Math.PI*smooth(clamp((t-dock)/duration))));
        prior=t
      }
      if(t<total)frameID=requestAnimationFrame(animate)
    };
    animate();enter.onfinish=stop
  }

  let waitingForTab=false;
  function startWhenVisible(){
    if(document.hidden){
      waitingForTab=true;
      clearTimeout(window.notiSafety);
      root.classList.remove('launch');
    }else begin();
  }
  async function begin(){
    if(running)return;
    if(paused()||blocked())return stop();
    if(!root.classList.contains('launch'))NotiSkin.measureGutter();
    const token=++queued;
    waitingForTab=false;
    root.classList.add('launch');
    clearTimeout(window.notiSafety);
    window.notiSafety=setTimeout(stop,8000);
    const delay=ms=>new Promise(r=>setTimeout(r,ms));
    const hd=window.NotiCampus && typeof createImageBitmap==='function' && !navigator.connection?.saveData &&
      NotiCampus.view(innerWidth,innerHeight).height*(devicePixelRatio||1)>284;
    releaseReel();
    if(hd)reel=guideReel();
    await Promise.race([NotiSkin.load('campus-film'),delay(1500)]);
    if(token!==queued)return;
    logo.load();loadSet();
    const readyArt=Promise.all([...Object.values(art),mark.querySelector('img'),mascot.querySelector('img')].map(ready));
    await Promise.race([Promise.all([readyArt,reel?.ready]),delay(500)]);
    if(token!==queued||!root.classList.contains('launch'))return;
    if(document.hidden){startWhenVisible();return}
    try{play()}catch(error){console.warn('Noti motion:',error);stop()}
  }
  place();
  $('#skip').onclick=stop;
  const guard=new MutationObserver(()=>{
    if(root.classList.contains('launch')&&(blocked()||paused()||!hero.getClientRects().length))stop();
    if(paused()){
      cancelAnimationFrame(idleID);cancelAnimationFrame(waveID);
      idleID=waveID=0;bot.reset();logo.reset()
    }
  });
  for(const node of document.querySelectorAll('#onboarding,#announce-modal,#token-hint')){
    guard.observe(node,{attributes:true,attributeFilter:['hidden']})
  }
  guard.observe(root,{attributes:true,attributeFilter:['data-motion']});
  guard.observe(document.body,{attributes:true,attributeFilter:['data-tab','data-view']});
  document.addEventListener('keydown',event=>{
    if(root.classList.contains('launch')&&['Escape','Enter',' '].includes(event.key)){event.preventDefault();stop()}
  },true);
  window.addEventListener('pagehide',()=>{if(running||root.classList.contains('launch'))stop()});
  let initialWidth=innerWidth, initialHeight=innerHeight;
  window.addEventListener('resize',()=>{
    const changed=Math.abs(innerWidth-initialWidth)>12 || Math.abs(innerHeight-initialHeight)>110;
    if(running&&changed)stop();
    initialWidth=innerWidth;initialHeight=innerHeight;
  });
  mobile.addEventListener('change',()=>{if(running)stop();else place()});
  motion.addEventListener('change',()=>{if(running)stop();bot.reset();logo.reset()});
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden && running){stop();waitingForTab=true;}
    else if(!document.hidden && waitingForTab)startWhenVisible();
  });
  $('[data-act="replay"]').onclick=()=>{
    if(paused()){window.notiToast('已暂停动效，可在外观或系统设置中开启');return}
    begin();
  };
  let target=.5,current=.5;
  function follow(){
    current+=(target-current)*.23;
    bot.pose(current);logo.pose(1-current);
    if(Math.abs(current-target)>.006)idleID=requestAnimationFrame(follow);
    else {idleID=0;current=target;bot.pose(current);logo.pose(1-current)}
  }
  for(const el of [brand,hero]){
    el.addEventListener('pointermove',e=>{
      if(running||paused()||waveID||e.pointerType==='touch')return;
      loadArt();
      const r=el.getBoundingClientRect();
      target=clamp(.5+(e.clientX-r.left-r.width*(el===hero?.76:.5))/Math.min(r.width,390));
      if(!idleID)idleID=requestAnimationFrame(follow)
    });
    el.addEventListener('pointerleave',()=>{
      if(running||waveID||paused())return;
      target=.5;if(!idleID)idleID=requestAnimationFrame(follow);
    })
  }
  mascot.onclick=()=>{
    if(running||waveID)return;
    window.notiToast('嗨，我是小诺！'+(window.latestTasks?.headline||'今天也一起加油。'));
    if(paused()||!mascot.animate)return;
    loadArt();
    cancelAnimationFrame(idleID);idleID=0;target=.5;current=.5;logo.reset();
    mascot.animate([{translate:'0 0'},{translate:'0 -7%',rotate:'-5deg',offset:.32},{translate:'0 0'}],{duration:680,easing:'ease-in-out'});
    const start=performance.now();
    function wave(now){
      const p=clamp((now-start)/820);
      bot.pose(.5+.46*Math.sin(Math.PI*4*p)*Math.sin(Math.PI*p));
      waveID=p===1?0:requestAnimationFrame(wave)
    }
    waveID=requestAnimationFrame(wave)
  };
  if(root.classList.contains('launch'))startWhenVisible();
})();

