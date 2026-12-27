/* Pocket Crew. Each 10x10 atlas contains a gesture (78 frames) and a glance (22).
   The button never moves. The compositor only runs a sequence when there's work. */
window.createPocketCrew=function(lane,motion){
 'use strict';
 const buddy=lane.querySelector('button'),film=lane.querySelector('.crew-film');
 const art=lane.querySelector('svg'),hint=lane.querySelector('#crewTip');
 const cast={
  home:['飞行员','今日航线',1460,'#5086f7',
   '<path d="M-20 13C-78 9-62-28-44-17S-70 3-78-9" stroke-dasharray="3 5"/><path d="M37-11l22-9-8 17-4-6-10-2 22-9-12 11"/>'],
  todo:['小芽','待办速览',1370,'#0eac83',
   '<path d="M-55 9q-2-12 11-11-2 12-11 11m0 0q-10-2-10-12 12 0 10 12v6"/><path class="ink" pathLength="1" d="M36 6l7 7 16-20"/>'],
  inbox:['小邮差','信件分拣',1420,'#9560e0',
   '<path d="M-41 3l-13-3m11 9-19-2m18 8-7 1"/><g class="send"><path d="M35-8l18-5 4 13-18 5zM35-8l11 4 7-9"/></g>'],
  calendar:['时间管家','日历工具',1540,'#eb6847',
   '<path d="M-44-11l-4-5m-2 11-7-2m89-13 4-6m2 13 7-3"/><g class="spin"><circle cx="53" cy="10" r="10"/><path d="M53 3v7l4 2"/></g>'],
  settings:['工程师','设置助手',1350,'#df8d19',
   '<path d="M-46-9l-5-6m2 11-9-2m12 8-7 4"/><g class="spin"><circle cx="48" cy="-6" r="7"/><path d="M48-17v4m0 14v4M37-6h4m14 0h4m-19-8 3 3m10 10 3 3m0-16-3 3M43-1l-3 3"/></g>'],
  study:['小博士','学习专注',1740,'#4675db',
   '<path d="M-40 8q-10-7-17-3v-18q7-4 17 3m0 18q-7-6-13-6"/><path class="ink" pathLength="1" d="M38-9h14m-14 6h21m-21 6h9"/>'],
  campus:['篮球手','推送速览',1480,'#129ed6',
   '<path d="M-56 18h17m-24 6h11"/><path class="impact" d="M40 26l10-3m-12-1 6-7m-3 15h12"/>'],
  life:['爱心兔','重点事项',1670,'#ed6994',
   '<path class="hearts" d="M-46 4c-18-8-4-16 0-9 6-7 14 4 0 9M40-6c-20-10-6-22 0-12 6-10 20 2 0 12" fill="currentColor" stroke="none"/>'],
  maker:['小画家','清单工具',1510,'#906be1',
   '<path d="M-43-1l-10-2m14-4-7-7"/><path class="ink" pathLength="1" d="M33-2C67-32 66-4 44 4Q34 10 63 7"/>']
 };
 const frame=i=>({transform:'translate3d('+(-10*(i%10))+'%,'+(-10*Math.floor(i/10))+'%,0)',easing:'steps(1,end)'});
 const strip=(start,n)=>[...Array.from({length:n},(_,i)=>frame(start+i)),frame(0)];
 const action=strip(0,78),glance=strip(78,22);
 let sheet,sequence,timer,role,ready=false,visible=true,quiet=false,focus=false;
 const permitted=()=>ready&&visible&&!document.hidden&&!quiet&&!focus&&!motion.matches&&sheet.animate&&
   !document.documentElement.classList.contains('launch');
 function stop(){
  clearTimeout(timer);
  if(sequence){sequence.onfinish=null;sequence.cancel();sequence=null}
  lane.classList.remove('perform');
 }
 function schedule(){
  clearTimeout(timer);
  if(permitted()&&!focus&&!quiet&&!sequence)timer=setTimeout(()=>play('glance'),4200+Math.random()*5000)
 }
 function play(kind='event'){
  if(!permitted()||(kind!=='tap'&&(focus||quiet)))return;
  // A rapid batch of checks should never repeatedly snap the character to frame zero.
  if(sequence&&lane.classList.contains('perform'))return;
  stop();
  const acting=kind!=='glance';
  lane.classList.toggle('perform',acting);
  sequence=sheet.animate(acting?action:glance,{duration:acting?cast[role][2]:820,easing:'linear'});
  sequence.onfinish=()=>{
   sequence=null;lane.classList.remove('perform');schedule()
  };
 }
 function rest(){
  lane.classList.toggle('still',quiet||focus||!visible||document.hidden);
  if(!permitted())stop();
  else schedule()
 }
 function select(next,accent){
  if(next)lane.style.setProperty('--accent',accent||cast[next][3]);
  if(next===role)return;
  stop();ready=false;role=next;
  lane.hidden=!role;film.replaceChildren();
  if(!role){delete lane.dataset.role;sheet=null;return}
  const [name,label,ms,,motif]=cast[role];
  lane.dataset.role=role;
  lane.style.setProperty('--gesture',ms+'ms');
  buddy.setAttribute('aria-label',name+'小诺，打开'+label);
  hint.textContent=label;
  art.innerHTML=motif;
  const img=document.createElement('img');
  sheet=img;img.alt='';img.draggable=false;img.decoding='async';
  img.style.visibility='hidden';
  img.onload=async()=>{
   // Do not start the clock on network completion: wait for the pixels, too.
   if(img.decode)try{await img.decode()}catch{/* The loaded image can still paint. */}
   if(img!==sheet)return;
   img.style.visibility='visible';ready=true;
   if(permitted()&&!quiet&&!focus){
    film.animate([{opacity:0,transform:'translateY(3px)'},{opacity:1,transform:'none'}],{duration:210,easing:'ease-out'});
    play()
   }
  };
  img.onerror=()=>{if(sheet===img){stop();ready=false;lane.hidden=true}};
  film.replaceChildren(img);
  NotiSkin.load('crew-'+next).then(ok=>{
   if(img!==sheet)return;
   if(ok)img.src=NotiSkin.images['crew-'+next];
   else lane.hidden=true;
  });
 }
 motion.addEventListener('change',rest);
 document.addEventListener('visibilitychange',rest);
 if(typeof IntersectionObserver!=='undefined'){
  new IntersectionObserver(entries=>{visible=entries[entries.length-1].isIntersecting;rest()}).observe(lane)
 }
 if(typeof MutationObserver!=='undefined'){
  const root=document.documentElement;
  let launching=root.classList.contains('launch');
  new MutationObserver(()=>{
   const now=root.classList.contains('launch');
   if(launching===now)return;
   launching=now;
   if(now)stop();else play()
  }).observe(root,{attributes:true,attributeFilter:['class']})
 }
 return {select,play,get role(){return role},
   mode(on){quiet=on;rest()},
   focus(on){if(focus!==on){focus=on;rest()}}
 }
};
