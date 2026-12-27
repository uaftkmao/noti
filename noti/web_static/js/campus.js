/* Noti Campus • a single deterministic shot. Coordinates are CSS pixels.
   The sky, identity and mascot are live DOM; only the passing props are painted. */
(() => {
 'use strict';
 const {min,max,sin,cos,PI}=Math;
 const dock=2900,end=4030,total=4150,guideEnd=2680;
 const clamp=x=>min(1,max(0,x)),mix=(a,b,t)=>a+(b-a)*t;
 const ease=(t,a,b)=>{const v=clamp((t-a)/(b-a));return v*v*(3-2*v)};
 const out=(t,a,b)=>1-(1-clamp((t-a)/(b-a)))**3;
 const hump=(t,a,b,c)=>ease(t,a,b)-ease(t,b,c);
 const metrics=['plan','time','chat','done'];
 const pieces=['academy','notebooks','gradcap','cumulus','star',...metrics];
 function view(W,H){
   const tall=H>W*1.09||W<510,short=H<510;
   return {
     tall,short,W,H,x:W*(tall?.5:.67),y:H*(tall?.294:.45),
     height:min(H*(tall?.303:.505),W*(tall?.591:.296),437),
     wordX:W*(tall?.5:.303),wordY:H*(tall?.562:.443),
     headY:H*(tall?.085:.128),cx:W*(tall?.5:.304),cy:H*(tall?.604:.458),
     k:tall?min(W/402,H/752,1.28):min(W/1110,H/660,1.52),
     tileY:H*(tall?.777:.776)
   }
 }
 function lettering(v,width,height){
   const {tall,W,H}=v;
   return {
     small:min(1.52,W*(tall?.417:.196)/width,H*(tall?.073:.095)/height),
     full:min(tall?2:2.68,W*(tall?.64:.318)/width,H*(tall?.108:.168)/height),
     lift:t=>ease(t,2040,2640),
     alpha:t=>v.tall?1-ease(t,1990,2110)+ease(t,2410,2580):1
   };
 }
 function actor(t){
   const arrive=out(t,0,680),nod=hump(t,1330,1620,2040),wave=hump(t,1820,2170,2570);
   const fly=sin(PI*ease(t,0,2670));
   return {x:32*(1-arrive)-3.6*fly,y:18*(1-arrive)-4.5*fly+5*nod-4*wave,
     spin:-17*(1-arrive)-6*fly+7*nod+2*wave,scale:.57+.43*arrive+.058*hump(t,260,550,880)+.039*wave}
 }
 function create(ctx,W,H,targets,art,make){
   const v=view(W,H),{k,tall,cx,cy}=v;
   // Rasterize Chinese glyphs, bevels and shadows once, never in the animation loop.
   const density=clamp(k*ctx.getTransform().a/3.6);
   const pixels=min(4,max(2,Math.ceil(4*density)));
   function surface(w,h,fn){
     const c=make(w*pixels,h*pixels),g=c.getContext('2d');
     g.scale(pixels,pixels);g.translate(w/2,h/2);
     fn(g);return c
   }
   function box(g,x,y,w,h,r,fill){
     g.beginPath();g.moveTo(x+r,y);g.lineTo(x+w-r,y);g.quadraticCurveTo(x+w,y,x+w,y+r);
     g.lineTo(x+w,y+h-r);g.quadraticCurveTo(x+w,y+h,x+w-r,y+h);g.lineTo(x+r,y+h);
     g.quadraticCurveTo(x,y+h,x,y+h-r);g.lineTo(x,y+r);g.quadraticCurveTo(x,y,x+r,y);
     g.fillStyle=fill;g.fill()
   }
   function paper(g,w,h,r){
     g.shadowColor='#295aa337';g.shadowBlur=17*pixels;g.shadowOffsetY=7*pixels;
     box(g,-w/2,-h/2,w,h,r,'#e2edff');g.shadowColor='transparent';
     box(g,-w/2,-h/2,w,h-3,r,'#ffffff')
   }
   function label(g,text,x,y,size,weight,col){
     g.font=weight+' '+size+'px "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif';
     g.textBaseline='middle';g.fillStyle=col;g.fillText(text,x,y)
   }
   function image(g,img,x,y,w){
     if(img?.naturalWidth||img?.width)g.drawImage(img,x-w/2,y-w/2,w,w)
   }
   const notes=[
    ['概率论课程群','今晚开复习会','chat','#f1eaff','#9163ed'],
    ['班委通知','时间定在 20:00','time','#fff1da','#ef943a'],
    ['学习通','记得带复习提纲','plan','#e5eeff','#5882ef']
   ].map(([from,msg,piece,tint,tone])=>surface(338,128,g=>{
     paper(g,286,74,22);
     box(g,-130,-25,48,48,16,tint);image(g,art[piece],-106,-1,41);
     label(g,from,-67,-16,13,550,'#667b99');label(g,msg,-67,9,19,650,'#182b51');
     box(g,114,-6,9,9,4.5,tone)
   }));
   const ticket=surface(382,267,g=>{
     paper(g,316,196,26);
     const blue=g.createLinearGradient(-155,-80,155,-80);blue.addColorStop(0,'#3964f2');blue.addColorStop(1,'#559eff');
     box(g,-158,-99,316,53,24,blue);g.fillStyle=blue;g.fillRect(-158,-74,316,28);
     for(const side of [-1,1]){
       const x=side*111;
       box(g,x-9,-91,18,16,8,'#244fb7');box(g,x-6,-114,12,34,6,'#ef9c22');box(g,x-4,-114,8,30,4,'#ffda5f');
     }
     g.textAlign='center';label(g,'今日待办',0,-70,19,650,'white');g.textAlign='left';
     label(g,'概率论复习会',-129,-7,26,700,'#182b51');
     image(g,art.time,-117,31,31);label(g,'今晚 20:00',-95,32,18,650,'#3466f5');
     label(g,'带上复习提纲',-129,67,15,500,'#607492');
     g.fillStyle='#e6f9f1';g.beginPath();g.ellipse(98,21,35,35,0,0,PI*2);g.fill()
   });
   const tile=surface(120,120,g=>paper(g,82,82,24));
   const sunny=surface(160,160,g=>{
     const sun=g.createRadialGradient(-10,-14,4,0,0,33);
     sun.addColorStop(0,'#fff6ac');sun.addColorStop(.65,'#ffda53');sun.addColorStop(1,'#ffa52c');
     g.shadowBlur=20*pixels;g.shadowColor='#fff1a3';g.fillStyle=sun;g.beginPath();g.ellipse(0,0,31,31,0,0,PI*2);g.fill();
     for(let i=0;i<10;i++){box(g,-3,-54,6,13,3,'#ffbc41');g.rotate(PI/5)}
   });
   function put(img,x,y,w,a=1,r=0,h=w){
     if(!img||a<.003||w<.15)return;
     ctx.save();ctx.translate(x,y);if(r)ctx.rotate(r);ctx.globalAlpha=clamp(a);
     ctx.drawImage(img,-w/2,-h/2,w,h);ctx.restore()
   }
   function prop(name,x,y,w,a,r=0){
     if(art[name]?.naturalWidth||art[name]?.width)put(art[name],x,y,w,a,r);
   }
   function path(fn,from,to,alpha,thick){
     if(alpha<.01||to<=from)return;
     ctx.save();ctx.beginPath();ctx.globalAlpha=clamp(alpha);ctx.strokeStyle='white';ctx.lineWidth=thick;ctx.lineCap='round';
     ctx.setLineDash([3*k,7*k]);
     for(let i=0;i<=70;i++){
       const [x,y]=fn(mix(from,to,i/70));
       if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y)
     }
     ctx.stroke();ctx.restore()
   }
   const campusX=W*(tall?.194:.127),campusY=H*(tall?.855:.789);
   const schoolSize=min(W*(tall?.371:.25),H*(tall?.218:.402));
   const route=u=>tall?
    [mix(campusX,v.x-.38*v.height,u)-.098*W*sin(PI*u),mix(campusY-.26*schoolSize,v.y+.045*v.height,u)]:
    [mix(campusX+.075*schoolSize,v.x-.398*v.height,u)+sin(u*PI*2)*W*.021,
     mix(campusY-.26*schoolSize,v.y+.052*v.height,u)+H*.149*sin(u*PI)];
   function plane(u,alpha){
     const [x,y]=route(u),[xx,yy]=route(u+.001);
     const wing=(color,ax,ay,bx,by)=>{
       ctx.beginPath();ctx.moveTo(38,0);ctx.lineTo(ax,ay);ctx.lineTo(bx,by);ctx.fillStyle=color;ctx.fill()
     };
     ctx.save();ctx.translate(x,y);ctx.rotate(Math.atan2(yy-y,xx-x));
     ctx.scale(k,k);ctx.globalAlpha=alpha;
     wing('#5688e9',-23,-2,-21,9);wing('#ffffff',-32,-25,-14,-1);
     wing('#94bfff',-14,-1,-21,9);wing('#f5fbff',-8,2,-24,19);ctx.restore()
   }
   function scenery(t){
     const fade=1-ease(t,2820,3450);
     if(!fade)return;
     const approach=1-out(t,0,1220),send=ease(t,2630,3400);
     const sky=fade*.77,drift=sin(t/637);
     // Three depths of clouds and a toy clock tower, not a second splash background.
     const cloud=(x,y,size,opacity)=>prop('cumulus',x*W,y*H,size,fade*opacity);
     cloud(.048+.019*drift,.164+.03*approach,W*(tall?.38:.164),.57);
     cloud(.972-.024*drift,.418-.063*approach,W*(tall?.36:.151),.53);
     cloud(.579+.03*drift,.077,W*(tall?.21:.103),.36);
     put(sunny,W*(tall?.874:.869),H*(tall?.137:.159),min(W*(tall?.222:.121),H*.22),sky,t*.00016);
     const ax=campusX-W*(.067*approach+.174*send);
     const ay=campusY+H*(.104*approach+.131*send)+k*5*drift;
     const aw=schoolSize*(1+.343*approach);
     prop('cumulus',ax,ay+aw*.284,aw*1.26,sky);
     prop('academy',ax,ay,aw,fade,-.042*approach);
     prop('cumulus',ax-aw*.374,ay+aw*.355,aw*.709,fade*.95);
     const bx=W*((tall?.839:.861)+.136*send+.07*approach),by=H*(tall?.844:.764)+k*8*cos(t/698)+H*.113*send;
     const bw=min(W*(tall?.257:.156),H*.251);
     prop('cumulus',bx,by+bw*.366,bw*1.65,sky);
     prop('notebooks',bx,by,bw*(1+.32*approach),fade,.115*sin(t/663));
     if(!tall)prop('gradcap',W*(.51-.051*approach+.042*send),H*(.149-.159*send)+5*k*drift,115*k,fade,.093*drift);
     const f=ease(t,35,1390),alpha=ease(t,60,218)*(1-ease(t,1150,1380));
     path(route,max(0,f-.69),f,.97*alpha,max(1.3,2.3*k));
     if(alpha>.001)plane(f,alpha);
     for(let i=0;i<12;i++){
       const a=i*2.4+t*.00024;
       const x=v.x+cos(a)*v.height*(.57+(i%3)*.106),y=v.y+sin(a)*v.height*.566;
       const size=k*(i%4===0?12:5)*(.8+.28*cos(t/202+i));
       ctx.save();ctx.translate(x,y);ctx.rotate(.78);ctx.globalAlpha=fade*.82;
       ctx.fillStyle=i%4?'white':'#ffcb4e';ctx.fillRect(-size/2,-size/2,size,size);ctx.restore()
     }
   }
   function messages(t){
     if(t>2390)return;
     const close=ease(t,1100,1480);
     for(const i of [0,2,1]){
       const start=[-103,83,245][i],f=out(t,start,start+536);
       const hop=hump(t,start+104,start+339,start+550);
       const y=cy+((i-1)*87+4*sin(t/297+i))*(1-close)*k;
       const x=cx+((i===1?18:-17)-217*(1-f)+9*hop)*(1-close)*k;
       const s=k*(.725+.275*f+.038*hop)*(1-.38*close);
       const face=i===1 ? 1-ease(t,1170,1310) : 1-ease(t,1060,1200);
       const alpha=ease(t,start,start+156)*(i===1?min(1,face*6):face);
       put(notes[i],x,y,s*338,alpha,(-.19*(1-f)+(i-1)*.045)*(1-close),s*128*face)
     }
     const expand=out(t,1250,1690),fold=ease(t,2030,2430),pop=hump(t,1270,1530,1710);
     const scale=k*(.486+.514*expand+.075*pop)*(1-.83*fold);
     const x=cx+(W*.408-cx)*fold,y=cy+(v.tileY-cy)*fold;
     const fade=ease(t,1310,1330)*(1-ease(t,2130,2390)),angle=-.158*(1-expand)+.249*fold;
     ctx.save();ctx.translate(x,y);ctx.rotate(angle);
     put(ticket,0,0,382*scale,fade,0,267*scale*out(t,1310,1510));
     const seal=out(t,1520,1850)+.172*hump(t,1530,1710,1890);
     prop('done',98*scale,21*scale,86*scale*seal,fade,-.79*(1-min(seal,1)));
     ctx.restore();
     const burst=ease(t,1590,2150);
     if(burst>0&&burst<1)for(let i=0;i<23;i++){
       const alpha=1-ease(t,1790+i%4*42,2110);
       const a=i*2.4,r=(.78+.07*(i%5))*burst;
       const px=cx+98*k+cos(a)*k*103*r,py=cy+21*k+sin(a)*k*112*r;
       ctx.save();ctx.translate(px,py);ctx.rotate(a+burst*4);
       ctx.globalAlpha=alpha;ctx.fillStyle=['#10bf99','#ffba35','#537dff','white'][i%4];
       ctx.fillRect(-2*k,-4*k,4*k,8*k);ctx.restore()
     }
   }
   function delivery(t){
     if(t<2080)return;
     const gap=min(W*(tall?.183:.118),H*(tall?.1:.211),190);
     const size=min(gap*.69,97*k);
     const rail=i=>[W*.5+gap*(i-1.5),v.tileY+cos((i-1.5)*PI/3)*size*.21];
     path(u=>rail(u*3),0,out(t,2200,2850),ease(t,2100,2400)*(1-ease(t,2840,3330)),max(1.4,2*k));
     for(let i=0;i<4;i++){
       const [sx,sy]=rail(i),dest=targets[i];
       const start=2110+96*i,spread=out(t,start,start+562),land=ease(t,2940+i*59,3780+i*51);
       const alpha=ease(t,start,start+219)*(1-ease(t,3910,4020));
       const fromX=mix(cx,sx,spread),fromY=mix(cy,sy,spread);
       const x=mix(fromX,dest.x,land),y=mix(fromY,dest.y,land)-size*(.36*sin(spread*PI)+.68*sin(land*PI));
       const width=mix(size*(.37+.63*spread+.084*hump(t,start,start+360,start+552)),dest.size,land);
       put(tile,x,y,width*1.4,alpha*(1-ease(t,3130+i*42,3630+i*46)));
       prop(metrics[i],x,y,width,alpha,.4*(1-spread)-.146*sin(land*PI))
     }
   }
   return t=>{
     ctx.clearRect(0,0,W,H);
     scenery(t);messages(t);delivery(t)
   }
 }
 globalThis.NotiCampus={view,lettering,actor,create,pieces,dock,end,total,guideEnd};
})();
