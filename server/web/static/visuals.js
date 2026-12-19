// Standalone procedural sources. No media pixels or player APIs are sampled.
window.visuals = (() => {
  const TAU = Math.PI * 2, {sin, cos, abs, pow, exp} = Math;
  let config = {}, clock = null, liveMeter = null;
  const source = {kind:"generated", label:"LIVE VISUALS", play_url:"generated:live"};
  function beat(now) {
    if (config.sync === "manual") return (now - config.anchor) * config.bpm / 60000;
    if (config.sync === "deck" && clock?.bpm && now - clock.at < 900)
      return clock.beat + (now - clock.at) * clock.bpm / 60000;
    return null;
  }
  const tint = (h, l=60, a=1) => "hsla("+h+",95%,"+l+"%,"+a+")";
  function line(c, x, y, u, v, col, width) {
    c.strokeStyle = col; c.lineWidth = width;
    c.beginPath(); c.moveTo(x,y); c.lineTo(u,v); c.stroke();
  }
  function glow(c,x,y,r,h,a) {
    const g=c.createRadialGradient(x,y,0,x,y,r);
    g.addColorStop(0,tint(h,54,a)); g.addColorStop(1,tint(h,40,0));
    c.fillStyle=g; c.fillRect(x-r,y-r,r*2,r*2);
  }
  function tunnel(c,t,p,b) {
    // Perspective projection along a rolling, curved track.
    const travel = b == null ? t*2 : b*1.5;
    const offset = travel - Math.floor(travel);
    let prev;
    glow(c,0,0,240,258,.46);
    for(let i=34;i>=1;i--) {
      const z=i-offset+.18, r=(520+42*p)/z;
      const x=92*(sin(z*.14+t*.6)-sin(t*.6)), y=68*(cos(z*.17+t*.4)-cos(t*.4));
      const hue=192+65*sin((i+Math.floor(travel))*.28+t*.13)+56;
      const ring=[];
      for(let j=0;j<=12;j++) {
        const a=TAU*j/12 + z*.048 + t*.18;
        ring.push([x+r*cos(a),y+r*sin(a)]);
      }
      for(let j=0;j<12;j++){
        const [u,v]=ring[j], [a,d]=ring[j+1];
        if(prev) line(c,u,v,...prev[j],tint(hue,62,.37),Math.max(.6,r*.006));
        line(c,u,v,a,d,tint(hue,50,.15),r*.042);
        line(c,u,v,a,d,tint(hue,70,.9-z*.021),Math.max(.7,r*.009));
      }
      prev=ring;
    }
  }
  function lasers(c,t,p) {
    for(const side of [-1,1]){
      const x=side*308,y=132+34*cos(t*.86);
      const h=side===1?315:181;
      glow(c,x,y,210,h,.24);
      for(let i=-9;i<=9;i++) {
        const a=-Math.PI/2-side*(.76+.5*sin(t*1.13)) + i*(.043+.036*cos(t*.84)+p*.026);
        const u=x+1320*cos(a),v=y+1320*sin(a);
        const g=c.createLinearGradient(x,y,u,v);
        g.addColorStop(0,tint(h,80,.98));g.addColorStop(.5,tint(h+i*2,58,.52));g.addColorStop(1,tint(h,58,0));
        line(c,x,y,u,v,tint(h,60,.048),13+10*p);
        line(c,x,y,u,v,g,.9+p*1.5);
      }
      glow(c,x,y,56+p*35,h,.92);
      line(c,x-45,y,x+45,y,"#fff",1.2);
    }
  }
  function kaleido(c,t,p) {
    c.rotate(t*.075);
    for(let i=0;i<16;i++){
      c.save(); c.rotate(TAU*i/16); if(i%2) {c.rotate(TAU/16); c.scale(1,-1);}
      c.beginPath();c.moveTo(0,0);c.lineTo(1150,0);c.lineTo(1150,478);c.closePath();c.clip();
      for(let j=0;j<16;j++){
        const r=(j+1)*42+16*sin(t+j*.8)+p*12;
        const h=165+j*11+38*sin(t*.3), y=r*.22*sin(t*.62+j*.7);
        c.beginPath(); c.moveTo(r*.44,y);
        c.bezierCurveTo(r*.91,r*.69,r*1.2,-r*.2,r*1.15,y*.24);
        c.quadraticCurveTo(r*.84,r*.36,r*.44,y);
        c.fillStyle=tint(h,48,.145); c.fill();
        c.strokeStyle=tint(h,58,.64); c.lineWidth=1.3+p; c.stroke();
        c.beginPath();c.arc(r,y+45,6+j*2.4,0,TAU);c.stroke();
      }
      c.restore();
    }
    glow(c,0,0,70+p*80,194,.56);
  }
  function particles(c,t,p) {
    c.rotate(.18*sin(t*.4));
    for(let i=0;i<680;i++){
      const q=(i*.75487766+t*.084)%1;
      const angle=(i%5)*TAU/5+t*.38+q*3.8+.43*sin(i*47.37)+.17*sin(t+i);

      const r=14+q*q*570+p*22+sin(i*3.21)*32, z=sin(angle)*r;
      const x=r*cos(angle), y=z*.73+42*sin(q*9+t);
      const size=(.5+q*q*2.6)*(1+p*.6), h=185+110*q+28*sin(i);
      if(i%3===0) glow(c,x,y,size*8,h,.58);
      line(c,x,y,x+size*(cos(angle)-q*sin(angle))*2,y+size*sin(angle),tint(h,75,.9),size);
    }
    glow(c,0,35*sin(t),186,265,.32+p*.22);
  }
  function spectrum(c,t,p,values) {
    glow(c,0,10,340,225,.24+p*.2);
    for(let i=0;i<48;i++){
      const val=values[i],h=177+i*3.1+12*sin(t*.33);
      const length=2+val*180;
      for(const side of [-1,1]){
        const x=side*(i+.5)*9.2;
        line(c,x,36,x,36-length,tint(h,54,.23),10);
        line(c,x,36,x,36-length,tint(h,60,.94),5);
        line(c,x,42,x,42+length*.55,tint(h,58,.28),4);
        line(c,x,31-length,x,29-length,tint(h,90),5);
      }
    }
    for(let j=0;j<3;j++){
      c.beginPath();
      for(let x=-480;x<=480;x+=3){
        const a=exp(-x*x/72000);
        c.lineTo(x,38+a*(6+values[3]*54)*sin(x*.025+t*2+j*.92));
      }
      c.strokeStyle=tint(180+j*50,72,.72);c.lineWidth=1.4;c.stroke();
    }
  }
  function shader() {
    const canvas=document.createElement("canvas");
    canvas.width=800; canvas.height=450;
    const gl=canvas.getContext("webgl",{alpha:true,antialias:false});
    if(!gl) return null;
    const program=gl.createProgram();
    function compile(type,text){
      const s=gl.createShader(type);gl.shaderSource(s,text);gl.compileShader(s);
      gl.attachShader(program,s);gl.deleteShader(s);
    }
    compile(gl.VERTEX_SHADER,"attribute vec2 a; void main(){gl_Position=vec4(a,0.,1.);}");
    compile(gl.FRAGMENT_SHADER,`
      precision highp float;
      uniform float t, pulse, transparent;
      void main(){
        vec2 p=(gl_FragCoord.xy-vec2(400.,225.))/225.;
        vec2 q=p;
        vec3 col=vec3(.008,.009,.046);
        for(int i=0;i<7;i++){
          float n=float(i), w=t*.21+n*.78;
          q+=.22*vec2(sin(q.y*3.+w),cos(q.x*2.-w));
          q=mat2(.8,-.6,.6,.8)*q;
          float d=abs(length(q)-(.45+n*.086+.13*sin(w*2.+q.y*4.)+.09*pulse));
          vec3 ink=.54+.46*cos(vec3(.3,2.3,4.2)+n*.78+t*.24+q.x*1.6);
          col+=ink*(.012+.008*pulse)/(.012+d*1.9);
        }
        col*=1.3/(1.+dot(p,p)*.32);
        vec3 rgb=1.-exp(-col*1.7);
        float peak=max(rgb.r,max(rgb.g,rgb.b));
        float mask=smoothstep(.14,.68,peak);
        gl_FragColor=mix(vec4(rgb,1.),vec4(rgb*mask,peak*mask),transparent);
      }`);
    gl.linkProgram(program);
    if(!gl.getProgramParameter(program,gl.LINK_STATUS)) return null;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);
    const a=gl.getAttribLocation(program,"a");
    gl.enableVertexAttribArray(a);gl.vertexAttribPointer(a,2,gl.FLOAT,false,0,0);
    const time=gl.getUniformLocation(program,"t"),pulse=gl.getUniformLocation(program,"pulse");
    const transparent=gl.getUniformLocation(program,"transparent");
    return (c,t,p,overlay)=>{
      gl.uniform1f(transparent,overlay?1:0);gl.uniform1f(time,t);gl.uniform1f(pulse,p);gl.drawArrays(gl.TRIANGLES,0,3);
      c.drawImage(canvas,-480,-270,960,540);
    };
  }

  // A procedural field for OBS setups with WebGL disabled.
  function field(c,t,p) {
    for(let j=0;j<78;j++){
      c.beginPath();
      for(let x=-480;x<=480;x+=5){
        const y=110*sin(x*.006+t+j*.022)+68*cos(x*.012-t*.6+j*.06);
        c.lineTo(x,y*(1+p*.16)+(j-39)*3);
      }
      c.strokeStyle=tint(182+j*1.7,58,.61);c.lineWidth=1.2;c.stroke();
    }
  }

  let gpu;
  // One transparent renderer and one audio subscription per output. Each
  // eligible layer receives the same frame before the existing deck fade.
  const hosts=new Map();
  let disposeOverlay=null;
  function reconcile(){
    const active=config.visual_mode==="overlay" && config.visual && config.visual!=="off"
      && config.visual_opacity>0 && hosts.size>0;
    for(const [host, target] of hosts){
      if(!active){
        target?.remove();
        hosts.set(host,null);
        continue;
      }
      const canvas=target || document.createElement("canvas");
      if(!target){
        canvas.className="generated-overlay";
        canvas.style.cssText="position:absolute;inset:0;width:100%;height:100%;z-index:2;pointer-events:none;mix-blend-mode:screen";
        host.appendChild(canvas);
        hosts.set(host,canvas);
      }
      canvas.style.opacity=String(config.visual_opacity/100);
    }
    if(active && !disposeOverlay) disposeOverlay=attach(null);
    if(!active && disposeOverlay){disposeOverlay();disposeOverlay=null;}
  }
  function overlay(host){
    hosts.set(host,null);
    reconcile();
    return ()=>{
      hosts.get(host)?.remove();
      hosts.delete(host);
      reconcile();
    };
  }
  function attach(parent, covered){
    const transparent=!parent;
    const canvas=document.createElement("canvas");
    canvas.style.cssText="width:100%;height:100%;display:block";
    parent?.appendChild(canvas);
    const c=canvas.getContext("2d",{alpha:transparent});
    let id, last=-Infinity, socket=null, retry=0, mode, born=performance.now();
    const values=new Float32Array(48),target=new Float32Array(48);
    function disconnect(){
      if(socket){socket.onclose=null;socket.close();socket=null;}
      target.fill(0);values.fill(0);
    }
    function audio(now){
      if(liveMeter) target.set(liveMeter.bands);
      else if(!socket && now>retry){
        const proto=location.protocol==="https:"?"wss:":"ws:";
        socket=new WebSocket(proto+"//"+location.host+"/ws/spectrum");
        socket.onmessage=e=>{
          const data=JSON.parse(e.data);
          if(Array.isArray(data) && data.length===48) target.set(data);
          else console.warn("BLITZ PULSE: loopback unavailable");
        };
        socket.onclose=()=>{socket=null;retry=performance.now()+4000;target.fill(0);};
      }
      for(let j=0;j<48;j++) values[j]+=(target[j]-values[j])*(target[j]>values[j] ? .72 : .18);
    }
    function draw(ms){
      id=requestAnimationFrame(draw);
      if(ms-last<32) return;
      // Keep the last frame available under the video during transitions.
      if(covered?.(ms)) return;
      last=ms;
      const visible=transparent
        ? Array.from(hosts).filter(([layer])=>getComputedStyle(layer).opacity!=="0")
        : null;
      if(transparent ? !visible.length : ms-born>950 && getComputedStyle(parent.parentElement).opacity==="0"){
        if(socket) disconnect();
        return;
      }
      const selected=transparent?config.visual:(config.base_visual || config.visual);
      if(mode!==selected){
        mode=selected;
        if(mode!=="spectrum") disconnect();
      }
      if(mode==="off") return;
      const w=Math.min(1440,Math.max(320,window.innerWidth)),h=Math.round(w*9/16);
      if(canvas.width!==w || canvas.height!==h){canvas.width=w;canvas.height=h;}
      const t=ms*.001,b=beat(Date.now());
      const pulse=liveMeter ? liveMeter.pulse : b==null?0:exp(-5*(b-Math.floor(b)));
      c.save(); c.setTransform(w/960,0,0,h/540,w/2,h/2);
      if(transparent) c.clearRect(-480,-270,960,540);
      else { c.fillStyle="#050516";c.fillRect(-480,-270,960,540); }
      c.globalCompositeOperation="lighter";c.lineCap="round";
      if(mode==="spectrum"){audio(ms);spectrum(c,t,pulse,values);}
      if(mode==="tunnel") tunnel(c,t,pulse,b);
      if(mode==="laser") lasers(c,t,pulse);
      if(mode==="kaleido") kaleido(c,t,pulse);
      if(mode==="particles") particles(c,t,pulse);
      if(mode==="shader"){
        if(gpu===undefined) gpu=shader();
        (gpu||field)(c,t,pulse,transparent);
      }
      c.restore();
      if(transparent) for(const [,output] of visible){
        if(output.width!==w || output.height!==h){output.width=w;output.height=h;}
        const ctx=output.getContext("2d");
        ctx.globalCompositeOperation="copy";
        ctx.drawImage(canvas,0,0);
      }
    }
    draw(performance.now());
    return ()=>{cancelAnimationFrame(id);disconnect();canvas.remove();};
  }

  return {
    attach, source, overlay,
    meter(data){liveMeter=data;},
    sync(next){
      if(next.visual==="random") next={...next,visual:next.resolved_visual || "off"};
      const changed = config.visual!==next.visual || config.visual_mode!==next.visual_mode ||
        config.visual_opacity!==next.visual_opacity;
      config=next;
      if(changed) reconcile();
    },
    clock(msg){clock=msg;},
    select(original, playing){
      if(!playing || !config.visual || config.visual==="off") return original;
      return config.visual_mode==="always" || !original || original.kind==="fallback" ? source : original;
    }
  };
})();
