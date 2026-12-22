// Shared, local-only 360 capture page. Both panels can supply ?room=...
(() => {
  'use strict';
  const el = name => document.getElementById('cap' + name);
  const video = el('Video'), shoot = el('Shoot'), points = el('Points');
  const canvas = document.createElement('canvas');
  const fa = n => String(n).replace(/\d/g, d => '۰۱۲۳۴۵۶۷۸۹'[d]);
  const rad = Math.PI / 180;
  const {sin, cos, atan2, hypot} = Math;
  const cfg = {
    shortFov: 44, overlap: .36, tolerance: 2.8, rollLimit: 9,
    holdMs: 520, maxSpeed: 22, staleMs: 650, filterMs: 55
  };
  el('Room').textContent = new URLSearchParams(location.search).get('room')?.trim().slice(0, 60) || 'فضای اول';
  const frames = [];
  let session, pending = false, plan = [], origin, pose, raw, sampleTime, unstableUntil;
  let raf, timer, hold, focal, radius, width, height, ready, busy, manual, started;
  const hint = text => {
    if (el('Hint').textContent !== text) el('Hint').textContent = text;
  };

  // MediaTrackSettings usually has no optical FOV. Use a configurable short-axis
  // estimate and the actual video aspect, accounting for object-fit: cover.
  function resize() {
    width = innerWidth;
    height = innerHeight;
    radius = el('Reticle').offsetWidth * .44;
    const w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) return;
    const lens = Math.min(w,h) / (2 * Math.tan(cfg.shortFov * rad / 2));
    focal = lens * Math.max(width/w, height/h);
    if (!frames.length) {
      const step = size => 2 * Math.atan(size / (2*lens)) / rad * (1-cfg.overlap);
      const rows = Math.max(2, Math.ceil(90 / step(h)));
      plan = [];
      function row(pitch) {
        const count = Math.max(1, Math.ceil(360*cos(pitch*rad) / step(w)));
        for (let i=0; i<count; i++) plan.push({yaw:i*360/count, pitch});
      }
      row(0);
      for (const sign of [1,-1]) {
        for (let i=1; i<=rows; i++) row(sign*i*90/rows);
      }
      progress();
    }
    reset();
    draw();
  }

  const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const angle = (a,b) => Math.acos(Math.max(-1,Math.min(1,dot(a,b)))) / rad;
  function mix(a,b,t) {
    const v = b.map((x,i) => a[i]*(1-t)+x*t);
    const length = hypot(...v);
    return length < .001 ? b : v.map(x => x/length);
  }

  // W3C intrinsic Z-X'-Y'' rotation. Back camera looks down device -Z.
  // Rotate screen axes around the optical axis, including landscape Safari.
  function orientation(e) {
    if (![e.alpha,e.beta,e.gamma].every(Number.isFinite)) return;
    const a=e.alpha*rad, b=e.beta*rad, g=e.gamma*rad;
    const s=(screen.orientation?.angle ?? window.orientation ?? 0)*rad;
    const x=[cos(a)*cos(g)-sin(a)*sin(b)*sin(g), sin(a)*cos(g)+cos(a)*sin(b)*sin(g), -cos(b)*sin(g)];
    const y=[-sin(a)*cos(b), cos(a)*cos(b), sin(b)];
    const forward=[-cos(a)*sin(g)-sin(a)*sin(b)*cos(g), -sin(a)*sin(g)+cos(a)*sin(b)*cos(g), -cos(b)*cos(g)];
    const right=x.map((v,i)=>v*cos(s)-y[i]*sin(s));
    const up=y.map((v,i)=>v*cos(s)+x[i]*sin(s));
    if (origin == null) {
      if (Math.abs(forward[2]) > .94) {
        if (!manual) hint('برای تنظیم جهت ابتدا روبه‌رو را بگیرید');
        return;
      }
      origin=atan2(forward[0],forward[1]);
    }
    const now=performance.now(), dt=now-sampleTime;
    const fresh=!raw || dt>cfg.staleMs;
    const unchanged=ready && !fresh && angle(pose.forward,forward)<.03 && angle(pose.right,right)<.03;
    if (fresh || Math.max(angle(raw.forward,forward),angle(raw.right,right)) >
        Math.max(.45, cfg.maxSpeed*dt/1000)) {
      unstableUntil=now+180;
      reset();
    }
    raw={forward,right,up};
    const t=1-Math.exp(-dt/cfg.filterMs);
    pose=fresh ? raw : {forward:mix(pose.forward,forward,t),right:mix(pose.right,right,t),up:mix(pose.up,up,t)};
    sampleTime=now;
    clearTimeout(timer);
    timer=setTimeout(()=>{
      reset();
      timer=setTimeout(toManual,1800-cfg.staleMs);
    },cfg.staleMs);
    if (manual) reset();
    manual=false;
    if (unchanged) return;
    if (el('Readout').textContent !== 'دوربین روشن · حسگر فعال') el('Readout').textContent='دوربین روشن · حسگر فعال';
    draw();
  }

  function progress() {
    el('Done').textContent=fa(frames.length);
    el('Total').textContent=fa(plan.length);
    el('Progress').max=1;
    el('Progress').value=covered;
    el('Again').hidden=!frames.length;
    points.replaceChildren();
    for (const target of plan.slice(frames.length)) {
      target.node=document.createElement('i');
      target.node.hidden=true;
      points.append(target.node);
    }
  }

  function reset() {
    ready=false;
    hold=null;
    shoot.disabled=!manual || busy;
    shoot.classList.remove('ready');
    el('Ring').style.strokeDashoffset=100;
  }
  function toManual() {
    manual=true;
    raw=pose=null;
    reset();
    points.hidden=el('Level').hidden=el('Arrow').hidden=true;
    el('Readout').textContent='دوربین روشن · بدون حسگر';
    shoot.hidden=false;
    shoot.textContent='ثبت دستی';
    const target=plan[frames.length];
    hint('دستی · جهت '+fa(Math.round(target.yaw))+'°، ارتفاع '+fa(Math.round(target.pitch))+'°');
  }

  function draw() {
    if (!raf && session && pose && !manual && !busy) raf=requestAnimationFrame(render);
  }
  function render(now) {
    raf=0;
    if (!session || !pose || manual || busy || !focal || el('Guide').open) return;
    shoot.hidden=true;
    points.hidden=el('Level').hidden=false;
    const {forward,right,up}=pose;
    const roll=atan2(right[2],up[2])/rad;
    const level=Math.abs(forward[2])>.98 || Math.abs(roll)<cfg.rollLimit;
    el('Level').style.transform='rotate('+roll+'deg)';
    el('Level').style.color=level?'#42ff88':'white';
    let aligned=false;
    for (let i=frames.length; i<plan.length; i++) {
      const target=plan[i], node=target.node;
      if (!target.vector) {
        const yaw=origin+target.yaw*rad, pitch=target.pitch*rad;
        target.vector=[sin(yaw)*cos(pitch),cos(yaw)*cos(pitch),sin(pitch)];
      }
      const v=target.vector;
      const z=dot(v,forward), x=dot(v,right), y=-dot(v,up);
      const dx=focal*x/z, dy=focal*y/z;
      node.hidden=z<=0 || Math.abs(dx)>width/2 || Math.abs(dy)>height/2;
      if (!node.hidden) node.style.transform='translate('+dx.toFixed(1)+'px,'+dy.toFixed(1)+'px)';
      if (i!==frames.length) continue;
      const error=angle(v,forward);

      node.style.width=node.style.height=(20+10*Math.max(0,1-error/18))+'px';
      el('Arrow').hidden=!node.hidden && Math.abs(dy)<height*.32;
      el('Arrow').style.transform='rotate('+atan2(x,-y)+'rad) translateY(-'+(radius+20)+'px)';
      aligned=level && z>0 && hypot(dx,dy)<radius-10 && error<=cfg.tolerance &&
        angle(v,raw.forward)<=cfg.tolerance && now>=unstableUntil && now-sampleTime<cfg.staleMs;
    }
    if(now<retryAt)return;
    if (!aligned) {
      reset();
      if (shoot.textContent!=='ثبت تصویر') shoot.textContent='ثبت تصویر';
      hint(!level?'گوشی را تراز کنید':'نقطهٔ روشن را داخل حلقه بیاورید');
      return;
    }
    hold ??= now;
    const ratio=Math.min(1,(now-hold)/cfg.holdMs);
    el('Ring').style.strokeDashoffset=100*(1-ratio);
    ready=ratio===1;
    shoot.disabled=true;
    shoot.classList.toggle('ready',ready);
    if (shoot.textContent!=='ثبت تصویر') shoot.textContent='ثبت تصویر';
    hint(ready?'آمادهٔ ثبت':'ثابت نگه دارید…');
    if (!ready) draw();
    else if(now>=retryAt) captureFrame();
    else reset();
  }
  // Frames live in IndexedDB as blobs; only metadata and tiny previews stay in RAM.
  const owner=document.body.dataset.scan;
  const api='api/advisor/tours';
  let db, viewer, generation=0, saved, covered=0, retryAt=0;
  const map=el('Map'), paint=map.getContext('2d',{willReadFrequently:true});
  const mask=new Uint8Array(map.width*map.height);
  const vectors=Array.from(mask,(_,i)=>{
    const yaw=((i%240+.5)/240-.5)*Math.PI*2;
    const pitch=(.5-(Math.floor(i/240)+.5)/120)*Math.PI;
    return [sin(yaw)*cos(pitch),-sin(pitch),cos(yaw)*cos(pitch)];
  });

  function poseData(byHand) {
    const target=plan[frames.length];
    const axis=origin||0;
    const local=([x,y,z])=>[x*cos(axis)-y*sin(axis),-z,x*sin(axis)+y*cos(axis)];
    const yaw=target.yaw*rad, pitch=target.pitch*rad;
    const forward=byHand?[sin(yaw)*cos(pitch),-sin(pitch),cos(yaw)*cos(pitch)]:local(pose.forward);
    const right=byHand?[cos(yaw),0,-sin(yaw)]:local(pose.right);
    const down=[forward[1]*right[2]-forward[2]*right[1],forward[2]*right[0]-forward[0]*right[2],forward[0]*right[1]-forward[1]*right[0]];
    const [a,d,g]=right,[b,e,h]=down,[c,f,i]=forward;
    // Largest diagonal branch avoids singularity at a half turn.
    const options=[[1+a-e-i,b+d,c+g,h-f],[b+d,1-a+e-i,f+h,c-g],
                   [c+g,f+h,1-a-e+i,d-b],[h-f,c-g,d-b,1+a+e+i]];
    const q=options.reduce((u,v)=>hypot(...v)>hypot(...u)?v:u);
    return {axes:[right,down,forward],manual:byHand,meta:{
      id:crypto.randomUUID(),timestamp:Date.now(),dimensions:[video.videoWidth,video.videoHeight],
      yaw:atan2(forward[0],forward[2])/rad,pitch:atan2(-forward[1],hypot(forward[0],forward[2]))/rad,
      roll:atan2(-right[1],-down[1])/rad,quaternion:q.map(v=>v/hypot(...q)),
      orientation:screen.orientation?.angle??window.orientation??0,fov:cfg.shortFov}};
  }

  function projectFrame(frame) {
    const [right,down,forward]=frame.axes;
    const [w,h]=frame.meta.dimensions;
    const focalPx=Math.min(w,h)/2/Math.tan(frame.meta.fov*rad/2);
    const image=paint.getImageData(0,0,240,120);
    vectors.forEach((v,i)=>{
      const depth=dot(v,forward);
      if (depth<=0) return;
      const x=.5+dot(v,right)*focalPx/(w*depth),y=.5+dot(v,down)*focalPx/(h*depth);
      if(x<0||x>=1||y<0||y>=1) return;
      const j=4*(Math.floor(y*90)*160+Math.floor(x*160));
      image.data.set(frame.thumb.subarray(j,j+4),4*i);
      mask[i]=1;
    });
    paint.putImageData(image,0,0);
    let sum=0,total=0;
    mask.forEach((m,i)=>{
      const area=sin((Math.floor(i/240)+.5)/120*Math.PI);
      sum+=m*area;
      total+=area;
    });
    covered=sum/total;
    map.hidden=false;
  }

  function rebuildMap(){
    paint.clearRect(0,0,240,120);
    mask.fill(0);
    covered=0;
    map.hidden=true;
    frames.forEach(projectFrame);
  }

  function persist(frame,blob){
    if (!db) return Promise.reject(Error('storage'));
    return new Promise((ok,fail)=>{
      const tx=db.transaction('scan','readwrite'), store=tx.objectStore('scan');
      if(frame) store.put(blob,frame.meta.id);
      store.put({saved,frames,plan:plan.map(({yaw,pitch})=>({yaw,pitch})),origin},'current');
      tx.oncomplete=ok;
      tx.onabort=()=>fail(tx.error);
    });
  }
  function load(key){
    return new Promise((ok,fail)=>{
      const req=db.transaction('scan').objectStore('scan').get(key);
      req.onsuccess=()=>ok(req.result);
      req.onerror=()=>fail(req.error);
    });
  }
  function fresh(tour){
    saved={request:crypto.randomUUID(),station:crypto.randomUUID(),name:el('Room').textContent,tour};
  }
  function actions(){
    el('Process').hidden=!!session || !frames.length || frames.length!==plan.length || !!saved.result;
    el('Results').hidden=!!session || !saved.result;
    el('Start').hidden=!!session || !!saved.result || !!frames.length && frames.length===plan.length;
    el('Start').textContent=frames.length?'ادامهٔ اسکن':'شروع اسکن';
    el('Again').hidden=!frames.length;
  }
  async function restore(){
    el('Start').disabled=true;
    const req=indexedDB.open('tour-scan-'+(owner||'local'),1);
    req.onupgradeneeded=()=>req.result.createObjectStore('scan');
    req.onerror=()=>hint('ذخیرهٔ محلی در دسترس نیست');
    req.onsuccess=async()=>{
      db=req.result;
      const state=await load('current');
      if(state){
        saved=state.saved;
        plan=state.plan;
        origin=state.origin;
        frames.push(...state.frames);
        el('Room').textContent=saved.name;
        rebuildMap();
        progress();
        hint('اسکن بازیابی شد · برای ادامه در همان محل و جهت قبلی بایستید');
      }else fresh();
      actions();
      el('Start').disabled=false;
    };
  }
  async function request(url,body){
    const multi=body instanceof FormData;
    const res=await fetch(api+url,body===undefined?{}:{method:'POST',
      headers:multi?{}:{'Content-Type':'application/json'},body:multi?body:JSON.stringify(body)});
    if(!res.ok) throw Error(res.status===403?'با لینک خصوصی دوباره وارد شوید':'ارسال یا پردازش ناموفق بود؛ دوباره تلاش کنید');
    return res.json();
  }

  function closeView(){
    generation++;
    viewer?.destroy();
    viewer=null;
    el('Build').hidden=el('Viewer').hidden=true;
    actions();
  }
  function building(){
    el('Build').hidden=false;
    for(const id of ['Save','New','Retry','Viewer','Rooms','Repair']) el(id).hidden=true;
  }
  const step=t=>el('Step').textContent=t;
  function preview(){
    building();
    el('Viewer').hidden=false;
    step('در حال باز کردن نمای ۳۶۰…');
    const B=window.PSVBundle;
    const rooms=el('Rooms');
    rooms.replaceChildren(new Option(saved.name,saved.result));
    for (const room of saved.previous||[]) rooms.add(new Option(room.name,room.key));
    rooms.hidden=rooms.length<2;
    rooms.onchange=async()=>{
      el('Save').hidden=el('New').hidden=true;
      try{
        await viewer.setPanorama(api+'/'+saved.tour+'/media/'+rooms.value);
        step(rooms.selectedOptions[0].textContent);
        el('Save').hidden=rooms.value!==saved.result||!!saved.confirmed;
        el('New').hidden=!saved.confirmed;
      }catch{step('خطا در باز کردن فضا');}
    };
    viewer=new B.Viewer({container:el('Viewer'),panorama:api+'/'+saved.tour+'/media/'+saved.result,
      plugins:[[B.GyroscopePlugin,{touchmove:true}]],navbar:['zoom','move','gyroscope','fullscreen']});
    viewer.addEventListener('ready',()=>{
      step(saved.confirmed?'ذخیره شد':saved.name);
      el('Save').hidden=!!saved.confirmed;
      el('New').hidden=!saved.confirmed;
    },{once:true});
    viewer.addEventListener('panorama-error',()=>step('تصویر باز نشد؛ ورود و اینترنت را بررسی کنید'));
  }

  async function processScan(){
    if(!owner) return hint('ساخت پانوراما فقط از مسیر مجاز آزمایشی در دسترس است');
    const token=++generation;
    building();
    try{
      step('ارسال تصاویر…');
      if(!saved.tour){
        const tour=await request('',{request_id:saved.request,tour_type:'PANORAMA_360'});
        if(token!==generation)return;
        saved.tour=tour.id;
        await persist();
      }
      const path='/'+saved.tour;
      for(const [i,frame] of frames.entries()){
        if(token!==generation)return;
        step('ارسال تصویر '+fa(i+1)+' از '+fa(frames.length));
        if(!frame.meta.key){
          const body=new FormData();
          body.append('file',await load(frame.meta.id),'capture.jpg');
          frame.meta.key=(await request(path+'/media',body)).key;
          if(token!==generation)return;
          await persist();
        }
      }
      const {job}=await request(path+'/stitch',{station:saved.station,name:saved.name,frames:frames.map(f=>f.meta)});
      const labels={queued:'در صف پردازش',quality:'بررسی کیفیت',matching:'اتصال تصاویر',blending:'آماده‌سازی نمای ۳۶۰ درجه',rendered:'ذخیرهٔ نتیجه'};
      while(token===generation){
        const result=await request(path+'/stitch/'+job);
        if(token!==generation)return;
        if(result.stage==='failed'){
          const failed=/^تصویر (\d+)/.exec(result.error);
          const hole=/جهت (-?\d+)°، ارتفاع (-?\d+)/.exec(result.error);
          if(failed || (hole && frames.length<120)){
            el('Repair').hidden=false;
            el('Repair').onclick=async()=>{
              if(failed){
                const index=Number(failed[1])-1;
                frames.splice(index,1);
                plan.push(plan.splice(index,1)[0]);
              }else plan.push({yaw:Number(hole[1]),pitch:Number(hole[2])});
              rebuildMap();
              progress();
              await persist();
              closeView();
              hint('در محل قبلی بایستید و نقطهٔ باقی‌مانده را ثبت کنید');
            };
          }
          throw Error(result.error);
        }
        if(result.stage==='ready'){
          saved.result=result.key;
          await persist();
          preview();
          return;
        }
        step(labels[result.stage]);
        await new Promise(resolve=>setTimeout(resolve,2000));
      }
    }catch(error){
      if(token!==generation)return;
      step(error.message+' · تصاویر در دستگاه باقی مانده‌اند');
      el('Retry').hidden=false;
    }
  }
  el('Process').onclick=el('Retry').onclick=processScan;
  el('Back').onclick=closeView;
  el('Results').onclick=preview;
  el('Save').onclick=async()=>{
    try{
      const path='/'+saved.tour;
      const tour=await request(path);
      if(!tour.stations.some(s=>s.id===saved.station && s.panorama_key===saved.result)) throw Error('نتیجه تغییر کرده است');
      await request(path+'/confirm',{confirmed:true,revision:tour.revision});
      saved.confirmed=true;
      await persist();
      el('Save').hidden=true;
      el('New').hidden=false;
      step('تأیید و ذخیره شد');
    }catch(e){step(e.message);}
  };
  el('New').onclick=()=>{
    const name=prompt('نام فضای جدید')?.trim();
    if(!name)return;
    const tour=saved.tour;
    const previous=[...(saved.previous||[]),{name:saved.name,key:saved.result}];
    closeView();
    clearFrames();
    el('Room').textContent=name.slice(0,60);
    fresh(tour);
    saved.previous=previous;
    persist();
    actions();
    hint('برای ثبت فضای جدید، اسکن را شروع کنید');
  };
  restore();

  function sharpness(ctx, w, h) {
    try {
      var sw = 160, sh = 90;
      ctx.drawImage(ctx.canvas, 0, 0, w, h, 0, 0, sw, sh);
      var d = ctx.getImageData(0, 0, sw, sh).data;
      var g = new Float32Array(sw * sh);
      for (var i = 0, j = 0; i < d.length; i += 4, j++) g[j] = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      var sum = 0, sum2 = 0, n = 0;
      for (var y = 1; y < sh - 1; y++) {
        for (var x = 1; x < sw - 1; x++) {
          var k = y * sw + x;
          var lap = 4 * g[k] - g[k - 1] - g[k + 1] - g[k - sw] - g[k + sw];
          sum += lap; sum2 += lap * lap; n++;
        }
      }
      var mean = sum / n;
      return Math.max(0, sum2 / n - mean * mean);
    } catch (e) { return 0; }
  }

  async function captureFrame() {
    if (!session || busy || video.readyState<2 || (!manual && (!ready || performance.now()-sampleTime>cfg.staleMs))) return;
    const active=session, byHand=manual;
    const frame=poseData(byHand);
    busy=true;
    reset();
    el('Again').disabled=true;
    try {
      canvas.width=video.videoWidth;
      canvas.height=video.videoHeight;
      const ctx=canvas.getContext('2d');
      ctx.drawImage(video,0,0);
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.96));
      if (session!==active) return;
      if (!blob?.size) throw Error();
      const score=sharpness(ctx,canvas.width,canvas.height);
      frame.thumb=ctx.getImageData(0,0,160,90).data;
      let light=0;
      for(let j=0;j<frame.thumb.length;j+=4){
        light+=(.299*frame.thumb[j]+.587*frame.thumb[j+1]+.114*frame.thumb[j+2])/14400;
      }
      frame.meta.quality=Math.min(100,Math.sqrt(score)*2)*Math.min(1,light/50,(255-light)/50);
      if(light<16||light>242||score<18){
        retryAt=performance.now()+1400;
        hint(light<16?'نور کم است':light>242?'نور بیش از حد است':'تصویر واضح نیست؛ جزئیات بیشتری در کادر بیاورید');
        return;
      }
      frame.digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer()))).join('.');
      if(session!==active)return;
      if(frames.some(f=>f.digest===frame.digest)){
        retryAt=performance.now()+1200;
        hint('تصویر تکراری است؛ جهت را تغییر دهید');
        return;
      }
      frames.push(frame);
      try{await persist(frame,blob);}catch{
        frames.pop();
        stop('فضای ذخیره‌سازی دستگاه را بررسی کنید');
        return;
      }
      if(session!==active)return;
      projectFrame(frame);
      progress();
      navigator.vibrate?.(35);
      el('Reticle').classList.add('taken');
      setTimeout(()=>el('Reticle').classList.remove('taken'),220);
      if (frames.length===plan.length){
        release();
        actions();
        processScan();
      }else if (manual) toManual();
    } catch {
      retryAt=performance.now()+1200;
      hint('تصویر ثبت نشد. دوباره تلاش کنید');
    } finally {
      if (active===session) {
        busy=false;
        el('Again').disabled=false;
        reset();
        draw();
      }
    }
  }

  function release() {
    session?.abort();
    session=null;
    clearTimeout(timer);
    cancelAnimationFrame(raf);
    raf=0;
    video.srcObject?.getTracks().forEach(t=>t.stop());
    video.srcObject=null;
    canvas.width=canvas.height=0;
    raw=pose=null;
    manual=busy=false;
    reset();
    points.hidden=el('Level').hidden=el('Arrow').hidden=true;
    el('Stop').hidden=shoot.hidden=true;
    el('Start').hidden=!!frames.length;
    el('Start').disabled=pending;
    el('Again').disabled=false;
    el('Readout').textContent='دوربین و حسگر خاموش';
  }

  function stop(message) {
    release();
    hint(message || 'اسکن متوقف شد');
    actions();
    if (!message && frames.length) hint('توقف · تصاویر روی دستگاه محفوظ‌اند');
  }

  function clearFrames() {
    el('Guide').close();
    frames.length=0;
    rebuildMap();
    plan=[];
    points.replaceChildren();
    el('Progress').value=0;
    el('Done').textContent='۰';
    el('Total').textContent='—';
    el('Again').hidden=true;
    el('Start').hidden=false;
    origin=null;
  }

  async function start() {
    if (pending || session) return;
    if (!navigator.mediaDevices?.getUserMedia) return hint('دوربین به HTTPS یا localhost و مرورگر سازگار نیاز دارد');
    const active=session=new AbortController();
    const options={signal:active.signal};
    pending=true;
    el('Start').disabled=true;
    hint('اجازهٔ دسترسی به دوربین و حسگر را بدهید');
    try {
      let allowed=true;
      const sensor=window.DeviceOrientationEvent;
      if (sensor?.requestPermission) {
        try { allowed=await sensor.requestPermission()==='granted'; }
        catch { allowed=false; }
      }
      if (active.signal.aborted) return;
      const stream=await navigator.mediaDevices.getUserMedia({audio:false,video:{
        facingMode:{ideal:'environment'}, width:{ideal:1920}, height:{ideal:1080}
      }});
      if (active.signal.aborted) {
        stream.getTracks().forEach(t=>t.stop());
        return;
      }
      video.srcObject=stream;
      const track=stream.getVideoTracks()[0];
      const settings=track.getSettings?.() || {};
      const caps=track.getCapabilities?.() || {};
      if (settings.facingMode==='user' || (!settings.facingMode && caps.facingMode?.length && !caps.facingMode.includes('environment'))) {
        throw new DOMException('rear','NotFoundError');
      }
      const lost=()=>stop('اتصال دوربین قطع شد');
      track.addEventListener('ended',lost,options);
      video.addEventListener('error',lost,options);
      await video.play();
      if (active.signal.aborted) return;
      if (track.readyState==='ended') return lost();
      started=performance.now();
      shoot.hidden=true;
      sampleTime=0;
      resize();
      window.addEventListener('resize',resize,options);
      video.addEventListener('resize',resize,options);
      const rotate=()=>{ raw=pose=null; points.hidden=true; resize(); };
      window.addEventListener('orientationchange',rotate,options);
      screen.orientation?.addEventListener?.('change',rotate,options);
      el('Process').hidden=el('Results').hidden=true;
      el('Start').hidden=true;
      el('Stop').hidden=false;
      shoot.textContent='ثبت تصویر';
      el('Readout').textContent='دوربین روشن · در انتظار حسگر';
      hint('گوشی را رو به جلو نگه دارید');
      if (allowed) {
        window.addEventListener('deviceorientation',orientation,options);
        timer=setTimeout(toManual,1800);
      } else toManual();
    } catch (error) {
      if (!active.signal.aborted) stop({
        NotAllowedError:'دسترسی دوربین رد شد. مجوز مرورگر را فعال کنید',
        NotFoundError:'دوربین پشت پیدا نشد',
        NotReadableError:'دوربین مشغول است. برنامهٔ دیگر را ببندید',
        SecurityError:'دسترسی دوربین در مرورگر مسدود است'
      }[error.name] || 'دوربین فعال نشد. دوباره تلاش کنید');
    } finally {
      pending=false;
      el('Start').disabled=false;
    }
  }

  el('Start').onclick=start;
  shoot.onclick=captureFrame;
  el('Stop').onclick=()=>stop();
  el('Again').onclick=()=>{
    if (!session) {
      if (!confirm('اسکن این فضا از ابتدا شروع شود؟')) return;
      const previous=saved.previous;
      const tour=previous?.length?saved.tour:undefined;
      clearFrames();
      fresh(tour);
      saved.previous=previous;
      persist();
      start();
      return;
    }
    frames.pop();
    rebuildMap();
    persist();
    progress();
    reset();
    if (manual) toManual();
    else draw();
  };
  el('Help').onclick=()=>{ reset(); el('Guide').showModal(); };
  el('Guide').onclose=draw;
  function exit() {
    release();
    closeView();
    hint('اسکن در این مرورگر محفوظ است');
  }
  el('Exit').onclick=()=>{
    exit();
    if (document.referrer && new URL(document.referrer).origin===location.origin && history.length>1) history.back();
  };
  window.addEventListener('pagehide',exit);
  document.addEventListener('visibilitychange',()=>{
    if (document.hidden && session) stop('برای حفظ حریم خصوصی دوربین متوقف شد');
  });
})();
