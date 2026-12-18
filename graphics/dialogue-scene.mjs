import * as T from '/three.module.js';

const CYAN = 0x65fff0;
const GOLD = 0xf5ba69;
const INK = 0x081420;
const V = (x,y,z) => new T.Vector3(x,y,z);
const clamp = x => Math.max(0,Math.min(1,x));
const smooth = x => { x=clamp(x); return x*x*(3-2*x); };
const ramp = (t,a,b) => Number.isFinite(a) && Number.isFinite(b) ? smooth((t-a)/Math.max(.001,b-a)) : 0;

window.setupDepth = async ({width,height,deal,sport,reaction,answer,motive,payoff,duration,words,attribution,focus}) => {
  const canvas = document.querySelector('canvas');
  const fonts = [
    new FontFace('Display','url(/display.ttf)'),
    new FontFace('Body','url(/body.ttf)',{weight:'100 900'}),
  ];
  for (const font of fonts) document.fonts.add(await font.load());

  const renderer = new T.WebGLRenderer({canvas,antialias:true,preserveDrawingBuffer:true});
  renderer.setSize(width,height,false);
  renderer.setClearColor(INK);
  renderer.toneMapping = T.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.16;
  const scene = new T.Scene();
  scene.fog = new T.FogExp2(INK,.044);
  const camera = new T.PerspectiveCamera(39,width/height,.08,75);
  const staticHud = document.createElement('canvas');
  staticHud.width=width;
  staticHud.height=height;
  const exposure=document.createElement('canvas');
  exposure.width=width;
  exposure.height=height;
  const film=exposure.getContext('2d');
  const light=new T.HemisphereLight(0xbedce9,0x182321,1.85);
  scene.add(light);
  const key=new T.DirectionalLight(0xc9f6ff,3.1);
  key.position.set(-3,7,6);
  scene.add(key);
  const rim=new T.DirectionalLight(0xe7a254,2.2);
  rim.position.set(4,3,-6);
  scene.add(rim);

  function object(parent,geometry,color,position,roughness=.37,metalness=.29) {
    const mesh=new T.Mesh(geometry,new T.MeshStandardMaterial({color,roughness,metalness}));
    mesh.position.copy(position);
    parent.add(mesh);
    return mesh;
  }

  function tube(parent,points,color,radius=.012,glow=false) {
    const geometry=new T.TubeGeometry(new T.CatmullRomCurve3(points),Math.max(12,points.length*3),radius,6,false);
    const material=glow ? new T.MeshBasicMaterial({color,toneMapped:false}) : new T.MeshStandardMaterial({color});
    const mesh=new T.Mesh(geometry,material);
    parent.add(mesh);
    return mesh;
  }

  function text(parent,content,position,w,h,{color='#fff3db',family='Display',face=288,bold=700}={}) {
    const art=document.createElement('canvas');
    art.width=1536; art.height=512;
    const d=art.getContext('2d');
    d.textAlign='center';
    d.textBaseline='middle';
    d.font=`${bold} ${face}px ${family}`;
    const need=d.measureText(content).width;
    if (need>1480) d.font=`${bold} ${Math.floor(face*1480/need)}px ${family}`;
    d.fillStyle=color;
    d.fillText(content,768,270);
    const map=new T.CanvasTexture(art);
    map.colorSpace=T.SRGBColorSpace;
    map.anisotropy=Math.min(4,renderer.capabilities.getMaxAnisotropy());
    const mesh=new T.Mesh(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({
      map,transparent:true,depthWrite:false,toneMapped:false,
    }));
    mesh.position.copy(position);
    parent.add(mesh);
    return mesh;
  }

  const floor=object(scene,new T.PlaneGeometry(130,36),0x102b35,V(15,-2.1,-1),.3,.62);
  floor.rotation.x=-Math.PI/2;
  const grid=new T.GridHelper(95,95,0x355862,0x183743);
  grid.position.set(15,-2.08,0);
  scene.add(grid);

  // Real foreground and background geometry give the camera motion visible parallax.
  for (let i=-4;i<=42;i+=2) {
    const spike=object(scene,new T.BoxGeometry(.095,.9+(i%6)*.08,.18),0x31505f,V(i,-1.42,-3.1),.25,.66);
    spike.rotation.z=.13;
    const top=object(scene,new T.BoxGeometry(.14,.04,.25),0x467f88,V(i,-.99,-3.1),.5,.25);
    top.material.emissive.setHex(i%6===0 ? 0x25685f : 0x0c242a);
  }
  const dots=new Float32Array(300*3);
  function rnd(i) { const x=Math.sin(i*127.72+19.56)*9475.63; return x-Math.floor(x); }
  for (let i=0;i<300;i++) {
    dots[i*3]=-4+48*rnd(i*3); dots[i*3+1]=-1.8+7*rnd(i*3+1); dots[i*3+2]=-7+12*rnd(i*3+2);
  }
  const dust=new T.BufferGeometry();
  dust.setAttribute('position',new T.BufferAttribute(dots,3));
  const starField=new T.Points(dust,new T.PointsMaterial({
    color:0x96eee4,size:.027, transparent:true,opacity:.48,depthWrite:false,
  }));
  scene.add(starField);

  function stage(x) { const group=new T.Group(); group.position.x=x; scene.add(group); return group; }
  const vault=stage(0);
  const table=object(vault,new T.CylinderGeometry(1.6,1.79,.28,64),0x446374,V(0,-1.6,-.45),.3,.67);
  object(vault,new T.CylinderGeometry(1.55,1.57,.04,64),0x73999b,V(0,-1.44,-.45),.27,.77);
  const shell=new T.Group();
  vault.add(shell);
  const card=object(shell,new T.BoxGeometry(2.7,1.55,.15),0x1a495b,V(0,0,0),.28,.67);
  const sheet=object(shell,new T.BoxGeometry(2.56,1.42,.025),0xe8d8b6,V(0,0,.083),.6,.08);
  const stripe=object(shell,new T.BoxGeometry(2.55,.085,.028),0xac7b43,V(0,.65,.108),.39,.52);
  const topText=text(shell,deal ? 'TRANSFER OFFER' : 'THE INTERVIEW',V(0,.49,.118),2.25,.27,
    {color:'#17313b',family:'Body',face:212});
  const figure=text(shell,deal ? deal.headline : 'IN FOCUS',V(0,.01,.119),2.33,.79,
    {color:'#0a2936',face:405});
  const category=text(shell,deal ? 'AMOUNT DISCUSSED' : 'DIALOGUE',V(0,-.52,.119),2.1,.25,
    {color:'#294c50',family:'Body',face:158});
  const emboss=new T.Group();
  shell.add(emboss);
  for(let i=0;i<4;i++){
    const stroke=object(emboss,new T.BoxGeometry(1.68-i*.14,.025,.008),0x675845,V(-.14,.23-i*.14,.11),.65,.28);
    stroke.material.transparent=true;
  }
  const sealRing=new T.Mesh(new T.TorusGeometry(.145,.016,8,44),new T.MeshStandardMaterial({
    color:0x97683d,metalness:.63,roughness:.38,transparent:true,
  }));
  sealRing.position.set(.86,-.44,.115);
  emboss.add(sealRing);
  const opener=text(vault,deal ? 'THE OFFER' : 'IN FOCUS',V(0,1.37,.25),2.48,1.04,
    {color:'#afffed',face:420});

  const focusLabels=focus.map(item => text(vault,item.word.toUpperCase(),
    V(0,1.31,.27),2.39,.81,{color:'#caffed',face:375}));
  const pitchX=deal && sport!==null ? 8.6 : 0;
  const fieldStage=stage(pitchX);
  fieldStage.visible=Boolean(deal && sport!==null);
  const top=new T.Group();
  fieldStage.add(top);
  top.position.set(0,-.58,-.35);
  const grass=object(top,new T.BoxGeometry(3.75,.12,3.1),0x155b50,V(0,0,0),.67,.08);
  for(let i=0;i<8;i++) {
    object(top,new T.BoxGeometry(.445,.006,2.94),i%2?0x28796b:0x1c675c,V(-1.6+i*.46,.063,0),.77,.04);
  }
  const border=[[-1.77,-1.43],[1.77,-1.43],[1.77,1.43],[-1.77,1.43],[-1.77,-1.43]];
  for(let i=0;i<4;i++) tube(top,border.slice(i,i+2).map(([x,z])=>V(x,.075,z)),0xbae8c7,.013,true);
  tube(top,[V(0,.075,-1.43),V(0,.075,1.43)],0xbae8c7,.014,true);
  const circle=new T.Mesh(new T.TorusGeometry(.4,.012,8,50),new T.MeshBasicMaterial({color:0xbae8c7}));
  circle.rotation.x=-Math.PI/2;
  circle.position.y=.075;
  top.add(circle);
  const ball=object(top,new T.SphereGeometry(.094,20,16),0xe9fff3,V(-1.32,.171,.82),.33,.35);
  const path=new T.CubicBezierCurve3(V(-1.32,.14,.82),V(-.24,.18,1.1),V(.55,.19,-1.34),V(1.35,.14,-.83));
  const pathTrail=new T.Mesh(new T.TubeGeometry(path,48,.016,6,false),new T.MeshBasicMaterial({color:CYAN}));
  top.add(pathTrail);
  const termText=text(fieldStage,deal?.sublabel.toUpperCase() ?? '',V(0,1.48,-.24),2.37,1.04,
    {color:'#b7ffec',face:425});
  const termLabel=text(fieldStage,'PROPOSED TERM',V(0,.91,-.18),1.78,.30,{family:'Body',face:178});
  const hoopMaterial=new T.MeshBasicMaterial({color:0x3df1d0,transparent:true,opacity:.7,depthWrite:false});
  const signal=new T.Mesh(new T.TorusGeometry(.46,.011,8,56),hoopMaterial);
  signal.rotation.x=-Math.PI/2;
  signal.position.y=.098;
  top.add(signal);

  const reactionX=17.7;
  const ringStage=stage(reactionX);
  const discs=[];
  for(let i=0;i<3;i++) {
    const disc=new T.Group();
    disc.position.set(-.8+i*.8,-.55+i*.14,-.39-i*.32);
    ringStage.add(disc);
    const body=object(disc,new T.CylinderGeometry(.58,.58,.135,64),0x546974,V(0,0,0),.25,.76);
    body.rotation.x=Math.PI/2;
    const rimRing=new T.Mesh(new T.TorusGeometry(.53,.019,9,56),new T.MeshBasicMaterial({color:GOLD,toneMapped:false}));
    rimRing.position.z=.09;
    disc.add(rimRing);
    discs.push(disc);
  }
  const hard=text(ringStage,'HARD.',V(0,.98,.29),2.55,1.18,{face:445});

  const finalX=26.5;
  const audience=stage(finalX);
  const seats=[];
  const outcome=answer!==null && deal ? 'WHY STAY?' : 'THE INTERVIEW';
  const finalTitle=text(audience,outcome,V(0,1.19,.12),2.26,.94,{color:'#c4fff0',face:400});
  const motiveTitle=text(audience,'HAPPY HERE',V(0,1.20,.16),2.36,1.06,{color:'#c5fcea',face:412});
  const lastTitle=text(audience,'ATTRACT PEOPLE',V(0,1.19,.13),2.55,1.3,{color:'#baffed',face:400});
  for(let j=0;j<7;j++) {
    const rail=new T.Mesh(new T.TorusGeometry(.45+j*.24,.019+(.003*j),8,64),
      new T.MeshStandardMaterial({color:j%2?0x378e83:0x568889,metalness:.52,roughness:.28}));
    rail.rotation.x=1.21;
    rail.rotation.z=.173*j;
    rail.position.set(0,-.47,-.1);
    audience.add(rail);
    for(let i=0;i<12;i++) {
      const angle=i*Math.PI/6+j*.42;
      const radius=.45+j*.24;
      const bead=new T.Mesh(new T.SphereGeometry(.024+(j%3)*.009,8,8),
        new T.MeshBasicMaterial({color:i%3===0 ? GOLD : CYAN}));
      bead.position.set(Math.cos(angle)*radius,-.47+Math.sin(angle)*radius*.35,-.1+Math.sin(angle)*radius*.94);
      audience.add(bead);
      seats.push(bead);
    }
  }

  const fieldTime=deal && sport!==null ? Math.max(deal.start_sec+.53,sport-.3) : Infinity;
  const reactionTime=reaction[0]??Infinity;
  const responseTime=answer??Infinity;
  // Glass fins sit between decks. They pass the camera on the same sweep as the physical scenery.
  for (const middle of [4.3,13.15,22.1]) {
    const wall=new T.Mesh(new T.BoxGeometry(.23,7,3.3),new T.MeshStandardMaterial({
      color:0x234b5a,emissive:0x113038,metalness:.46,roughness:.23,
    }));
    wall.position.set(middle,.34,2.55);
    wall.rotation.set(.1,.24,.13);
    scene.add(wall);
    tube(scene,[V(middle+.1,-2.6,4.22),V(middle+.1,4,4.22)],0x5abcad,.023,true);
  }
  const cameraBeats=[[fieldTime,pitchX],[reactionTime,reactionX],[responseTime,finalX]].filter(([time])=>Number.isFinite(time));
  function direction(t) {
    let center=0;
    let travel=0;
    for(const [time,next] of cameraBeats) {
      const f=ramp(t,time-.41,time+.37);
      center=T.MathUtils.lerp(center,next,f);
      travel+=Math.sin(f*Math.PI);
    }
    return {center,travel};
  }

  function drawHud(t, activeReaction) {
    const ctx=staticHud.getContext('2d');
    ctx.clearRect(0,0,width,height);
    ctx.textAlign='left';
    ctx.shadowBlur=0;
    const x=width*.092, bottom=height*.807;
    const shade=ctx.createLinearGradient(0,height*.68,0,height*.88);
    shade.addColorStop(0,'#08142000'); shade.addColorStop(1,'#081420c7');
    ctx.fillStyle=shade;
    ctx.fillRect(0,height*.68,width,height*.3);
    ctx.fillStyle='#ebfbee';
    ctx.font=`700 ${Math.round(width*.027)}px Body`;
    ctx.fillText(attribution,x,height*.085);
    ctx.fillStyle='#77a2a7';
    ctx.fillRect(x,height*.10,width-x*2,1);
    ctx.fillRect(x,height*.84,width-x*2,1);
    ctx.fillStyle='#76fce6';
    ctx.fillRect(x,height*.84,(width-x*2)*Math.min(1,t/duration),2);
    const word=words.find(word=>t>=word.start && t<word.end);
    if(word && !(activeReaction && /^hard\b/i.test(word.word))) {
      ctx.font=`820 ${Math.round(width*.082)}px Body`;
      ctx.textAlign='center';
      ctx.fillStyle='#f3f3e3';
      ctx.shadowBlur=12;
      ctx.shadowColor='#050b12';
      ctx.fillText(word.word,width*.5,bottom,width*.75);
    }

  }

  function expose(t) {
    const {center,travel}=direction(t);
    const still=Math.cos(t*.8);
    const onPitch=ramp(t,fieldTime-.28,fieldTime+.53)*(1-ramp(t,reactionTime-.43,reactionTime+.31));
    const push=payoff===null?0:ramp(t,payoff-1.45,payoff+.6);
    const z=7.66+.28*still+travel*.62-.65*push;
    camera.position.set(center+.24*Math.sin(t*.83)-travel*.16+.34*push,
      .57+.24*Math.sin(t*.61)+travel*.23+1.63*onPitch+.42*push,z);
    camera.lookAt(center+.09*travel,.07+.04*still-.23*onPitch+.1*push,-.08);
    camera.rotateZ(-.042*still-.031*travel);
    key.position.x=center-3;
    rim.position.x=center+2;
    const liveFocus=focus.findIndex(item=>t>=item.time && t<item.time+1.48);
    shell.position.set(.02,.13+.1*Math.sin(t*1.29),.22+ramp(t,.6,2.4)*.2);
    focusLabels.forEach((label,i)=>{
      const weight=ramp(t,focus[i].time,focus[i].time+.19)
        *(1-ramp(t,focus[i].time+1.17,focus[i].time+1.48));
      label.material.opacity=weight;
      label.position.y=1.23+.13*weight;
    });
    shell.rotation.set(.12+.24*Math.sin(t*.7-.4),-.51+.63*ramp(t,.95,2.25),-.15+.16*ramp(t,0,2.6));
    const reveal=deal ? ramp(t,deal.start_sec,deal.start_sec+.19) : 1;
    emboss.children.forEach(mark=>{mark.material.opacity=1-reveal;});
    figure.material.opacity=reveal;
    category.material.opacity=.84*reveal;
    opener.material.opacity=liveFocus < 0 ? 1-ramp(t,2.65,3.34) : 0;
    termText.material.opacity=deal ? ramp(t,deal.sharing_sec,deal.sharing_sec+.25) : 0;
    termLabel.material.opacity=termText.material.opacity;
    const motion=ramp(t,fieldTime+.15,reactionTime<Infinity ? reactionTime-.12 : duration);
    const speed=Math.max(.002,Number.isFinite(motion)?motion:0);
    ball.position.copy(path.getPoint(speed));
    pathTrail.geometry.setDrawRange(0,Math.round(speed*48)*36);
    signal.position.x=ball.position.x;
    signal.position.z=ball.position.z;
    signal.scale.setScalar(.7+.4*Math.pow(Math.sin(t*5),2));

    const current=reaction.filter(time=>time<=t).length;
    const hit=current ? reaction[current-1] : -30;
    const impulse=Math.exp(-Math.max(0,t-hit)*8);
    hard.material.opacity=ramp(t,reactionTime,reactionTime+.11);
    hard.scale.setScalar(1+.06*impulse);
    discs.forEach((disc,i)=>{
      const strike=reaction[i]??Infinity;
      disc.rotation.y=.29*Math.sin(t*1.6+i)+.55*(1-ramp(t,strike,strike+.22));
      disc.position.y=-.52+i*.16+.17*(1-ramp(t,strike,strike+.32));
      disc.children[1].material.color.setHex(t>=strike?GOLD:0x53868a);
    });

    const showMotive=motive===null?0:ramp(t,motive,motive+.22);
    const clearMotive=motive===null?0:ramp(t,motive-.15,motive);
    const showPayoff=payoff===null?0:ramp(t,payoff,payoff+.25);
    const clearPayoff=payoff===null?0:ramp(t,payoff-.17,payoff);
    finalTitle.material.opacity=(1-clearMotive)*(1-clearPayoff);
    motiveTitle.material.opacity=showMotive*(1-clearPayoff);
    motiveTitle.position.y=1.20-.16*(1-showMotive);
    lastTitle.material.opacity=showPayoff;
    lastTitle.position.y=1.19-.20*(1-showPayoff);
    audience.rotation.y=.15*push;
    seats.forEach((bead,i)=>{
      const time=payoff ?? (answer ?? 0)+1.1;
      const spin=ramp(t,time-.9+(i%12)*.037,time+.36+(i%12)*.037);
      bead.scale.setScalar(.08+spin*.98);
      const angle=(i%12)*Math.PI/6+Math.floor(i/12)*.42;
      const radius=.45+Math.floor(i/12)*.24;
      bead.position.y=-.47+Math.sin(angle)*radius*.35+.31*Math.sin(Math.PI*spin);
    });
    starField.position.y=.045*Math.sin(t*.85);
    renderer.render(scene,camera);
  }

  window.depthFrame = t => {
    // Keep the typography HUD sharp. Sample the physical camera's shutter only on fast moves.
    const moving=direction(t).travel>.28;
    const samples=moving ? [t-.010,t,t+.010] : [t];
    samples.forEach((time,index) => {
      expose(Math.max(0,time));
      film.globalAlpha=1/(index+1);
      film.drawImage(canvas,0,0);
    });
    film.globalAlpha=1;
    drawHud(t,t>=reactionTime+.10 && t<responseTime+.1);
    film.drawImage(staticHud,0,0);
    return exposure.toDataURL('image/jpeg',.93);
  };
};
