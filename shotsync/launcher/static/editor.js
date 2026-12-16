// --- editor (phase E1: view): the analysis on a timeline with zoom down to single frames
// Tracks: frames of the target, picture segments (and edit differences), source audio clips with their
// waveform, target audio waveform. Nothing is generated: the frames are read from the original target as
// they are needed and the waveforms come from the audio the analysis keeps next to each video.
const ED={data:null, a:0, b:0, sel:null, wave:{source:null, target:null}, tiles:new Map(), drag:null, hover:null, on:false, key:''};
const ED_LABEL=112, ED_RULER=22, ED_GAP=6;
const ED_TRACKS=[['frames','Frames',62],['picture','Picture',34],['source','Source audio',96],['target','Target audio',96]];
const ED_COLORS={ok:'#3b7a57', srcaudio:'#2a4a3a', targetaudio:'#2c5d8f', unverified:'#b84a4a', diff:'#b89a3a', segA:'#5d6fa8', segB:'#4a5a8c'};

function edCanvas(){ return $('ed-canvas'); }
function edWidth(){ return edCanvas().clientWidth - ED_LABEL - 8; }
function edX(t){ return ED_LABEL + (t-ED.a)/(ED.b-ED.a)*edWidth(); }
function edT(x){ return ED.a + (x-ED_LABEL)/edWidth()*(ED.b-ED.a); }
function edRows(){
  let y=ED_RULER+4; const rows={};
  for(const [k,label,h] of ED_TRACKS){ rows[k]={y,h,label}; y+=h+ED_GAP; }
  rows.height=y; return rows;
}

// the analysis of the page, with what the editor needs (loadSavedModel passes it on)
function editorData(j){
  ED.data = j && j.ok ? j : null;
  $('edit-open').disabled=!ED.data;
  if(!ED.data && ED.on) closeEditor();
  ED.sel=null; ED.tiles.clear(); ED.wave={source:null,target:null};
  if(!ED.data){ edDraw(); return; }
  const key=ED.data.source_path+'|'+ED.data.target_path;
  if(key!==ED.key){ ED.key=key; ED.a=0; ED.b=ED.data.duration; }
  for(const which of ['source','target']) edLoadWave(which);
  edDraw();
}
async function edLoadWave(which){
  const path = which==='source' ? (V.source||ED.data.source_path) : (V.target||ED.data.target_path);
  try{
    const r=await fetch('/api/waveform?path='+encodeURIComponent(path));
    const buf=new Uint8Array(await r.arrayBuffer());
    if(buf.length) ED.wave[which]={peaks:buf, rate:+r.headers.get('X-Rate'), speed:+r.headers.get('X-Speed')};
  }catch(e){}
  edDraw();
}

// --- drawing
function edDraw(){
  if(!ED.on) return;
  const c=edCanvas(), dpr=window.devicePixelRatio||1, rows=edRows();
  const W=c.clientWidth, H=rows.height;
  if(c.width!==Math.round(W*dpr) || c.height!==Math.round(H*dpr)){ c.width=Math.round(W*dpr); c.height=Math.round(H*dpr); c.style.height=H+'px'; }
  const g=c.getContext('2d'); g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,W,H);
  g.font='11px "Segoe UI", system-ui, sans-serif'; g.textBaseline='middle';
  for(const [k] of ED_TRACKS){
    const r=rows[k]; g.fillStyle='#9aa1ad'; g.fillText(T(r.label), 0, r.y+r.h/2);
    edRound(g, ED_LABEL, r.y, W-ED_LABEL-8, r.h, 6); g.fillStyle='#262b33'; g.fill();
  }
  const D=ED.data;
  if(!D){ g.fillStyle='#9aa1ad'; g.fillText(T('Open an analysis to see it here.'), ED_LABEL+12, rows.picture.y+rows.picture.h/2); return; }
  edRuler(g, W);
  g.save(); g.beginPath(); g.rect(ED_LABEL, 0, W-ED_LABEL-8, H); g.clip();
  edFrames(g, rows.frames);
  edPicture(g, rows.picture);
  edSourceAudio(g, rows.source);
  edTargetAudio(g, rows.target);
  edSelection(g, rows);
  g.restore();
  edLines(g, rows);
  edInfo();
}
function edRound(g,x,y,w,h,r){ g.beginPath(); g.moveTo(x+r,y); g.arcTo(x+w,y,x+w,y+h,r); g.arcTo(x+w,y+h,x,y+h,r); g.arcTo(x,y+h,x,y,r); g.arcTo(x,y,x+w,y,r); g.closePath(); }

function edRuler(g, W){
  const span=ED.b-ED.a, fps=ED.data.fps, pxPerS=edWidth()/span;
  // a round step that leaves at least ~90 px between labels; below a second, in frames
  const steps=[1/fps,2/fps,5/fps,10/fps,0.5,1,2,5,10,15,30,60,120,300,600,900,1800,3600];
  const step=steps.find(s=>s*pxPerS>=90) || 3600;
  g.fillStyle='#7d8492'; g.strokeStyle='#3a404a'; g.lineWidth=1;
  const first=Math.ceil(ED.a/step)*step;
  for(let t=first; t<=ED.b+1e-9; t+=step){
    const x=Math.round(edX(t))+0.5;
    g.beginPath(); g.moveTo(x, ED_RULER-6); g.lineTo(x, ED_RULER); g.stroke();
    const label=tc(t, fps); const w=g.measureText(label).width;
    g.fillText(label, Math.min(Math.max(x-w/2, ED_LABEL), W-8-w), ED_RULER/2-2);
  }
  // single frames when they are wider than 6 px
  if(pxPerS/fps>=6){
    g.strokeStyle='#2c313a';
    for(let n=Math.ceil(ED.a*fps); n/fps<=ED.b; n++){ const x=Math.round(edX(n/fps))+0.5; g.beginPath(); g.moveTo(x, ED_RULER-3); g.lineTo(x, ED_RULER); g.stroke(); }
  }
}

function edFrames(g, r){
  const D=ED.data, h=r.h-4, w=Math.round(h*16/9), fps=D.fps;
  const count=Math.ceil(edWidth()/w)+1;
  for(let i=0;i<count;i++){
    const x=ED_LABEL+i*w, t=Math.floor(edT(x)*fps)/fps;
    if(t>D.duration) break;
    const key=t.toFixed(3);
    let tile=ED.tiles.get(key);
    if(!tile){
      tile=new Image(); tile.onload=()=>edDraw();
      tile.src='/api/tile?w=160&t='+t.toFixed(3)+'&path='+encodeURIComponent(V.target||D.target_path);
      ED.tiles.set(key, tile);
      if(ED.tiles.size>400) ED.tiles.delete(ED.tiles.keys().next().value);
    }
    if(tile.complete && tile.naturalWidth) g.drawImage(tile, x+1, r.y+2, w-2, h);
  }
}

function edPicture(g, r){
  const D=ED.data;
  D.segments.forEach(([a,b,off],i)=>{
    if(b<ED.a || a>ED.b) return;
    const x0=edX(a), x1=edX(b);
    g.fillStyle=i%2?ED_COLORS.segB:ED_COLORS.segA; g.fillRect(x0, r.y, Math.max(x1-x0,1), r.h);
    const info=D.segments_info[i]||[];
    const label=`${i+1} · ${(off>=0?'+':'')+off.toFixed(3)} s`+(x1-x0>220?` · ${info[0]!=null?(info[0]>=0?'+':'')+info[0]+' '+T('fr'):''}`:'');
    if(x1-x0>g.measureText(label).width+10){ g.fillStyle='#e8eaed'; g.fillText(label, Math.max(x0, ED_LABEL)+6, r.y+r.h/2); }
  });
  for(const [a,b] of D.differences){
    if(b<ED.a || a>ED.b) continue;
    const x0=edX(a), x1=edX(Math.max(b,a+0.04));
    g.fillStyle=ED_COLORS.diff; g.fillRect(x0, r.y, Math.max(x1-x0,2), r.h);
  }
}

function edClipClass(i){
  const D=ED.data, [a,b,m]=D.audio[i];
  if(m==='waveform') return 'ok';
  const mid=(a+b)/2, seg=D.segments.find(([s0,s1])=>s0<=mid && mid<=s1);
  return seg && D.audio.some(([x0,x1,k])=>k==='waveform' && x0<seg[1] && x1>seg[0]) ? 'ok' : 'srcaudio';
}
// the waveform of one track between two target times, each pixel the loudest point under it
function edWave(g, r, wave, t0, t1, map, color){
  if(!wave) return;
  const x0=Math.max(ED_LABEL, Math.floor(edX(t0))), x1=Math.min(ED_LABEL+edWidth(), Math.ceil(edX(t1)));
  const mid=r.y+r.h/2, half=r.h/2-3;
  g.fillStyle=color;
  for(let x=x0; x<x1; x++){
    const a=map(edT(x)), b=map(edT(x+1));
    let i0=Math.floor(Math.min(a,b)*wave.rate), i1=Math.ceil(Math.max(a,b)*wave.rate);
    if(i1<=0 || i0>=wave.peaks.length) continue;
    i0=Math.max(0,i0); i1=Math.min(wave.peaks.length, Math.max(i1,i0+1));
    let p=0; for(let i=i0;i<i1;i++) if(wave.peaks[i]>p) p=wave.peaks[i];
    const h=Math.max(1, p/255*half);
    g.fillRect(x, mid-h, 1, 2*h);
  }
}
function edSourceAudio(g, r){
  const D=ED.data, w=ED.wave.source;
  // where the source audio does not reach: the target audio plays
  let pos=0;
  const clips=D.audio.map((c,i)=>[c,i]).sort((x,y)=>x[0][0]-y[0][0]);
  for(const [[a,b,m,A],i] of clips){
    if(a-pos>0.02 && !(a<ED.a || pos>ED.b)){ g.fillStyle=ED_COLORS.targetaudio; g.fillRect(edX(pos), r.y, edX(a)-edX(pos), r.h); }
    pos=Math.max(pos,b);
    if(b<ED.a || a>ED.b) continue;
    const cls=edClipClass(i), x0=edX(a), x1=edX(b);
    g.fillStyle=ED_COLORS[cls]; g.fillRect(x0, r.y, Math.max(x1-x0,1), r.h);
    if(m==='unverified'){ g.fillStyle='rgba(184,74,74,.55)'; g.fillRect(x0, r.y, Math.max(x1-x0,1), 4); }
    // the source audio of this clip: target time t is source time (t - A), in the timeline of its audio
    if(w){ const k=D.audio_speed/(w.speed||D.audio_speed); edWave(g, r, w, Math.max(a,ED.a), Math.min(b,ED.b), t=>(t-A)*k, 'rgba(230,240,235,.72)'); }
    g.fillStyle='rgba(0,0,0,.45)'; g.fillRect(x0, r.y, 1, r.h);   // the edges of each clip
  }
  if(D.duration-pos>0.02 && pos<ED.b){ g.fillStyle=ED_COLORS.targetaudio; g.fillRect(edX(pos), r.y, edX(D.duration)-edX(pos), r.h); }
  if(!w){ g.fillStyle='#9aa1ad'; g.fillText(T('No saved audio to draw the waveform (analyse again).'), ED_LABEL+10, r.y+r.h-10); }
}
function edTargetAudio(g, r){
  const w=ED.wave.target;
  if(!w){ g.fillStyle='#9aa1ad'; g.fillText(T('No saved audio to draw the waveform (analyse again).'), ED_LABEL+10, r.y+r.h/2); return; }
  edWave(g, r, w, ED.a, ED.b, t=>t, '#7fa9d6');
}

function edItemAt(x, y){
  const rows=edRows(), t=edT(x), D=ED.data;
  if(!D || x<ED_LABEL) return null;
  if(y>=rows.picture.y && y<rows.picture.y+rows.picture.h){
    const i=D.segments.findIndex(([a,b])=>a<=t && t<=b); return i<0?null:{kind:'segment', i};
  }
  if(y>=rows.source.y && y<rows.source.y+rows.source.h){
    const i=D.audio.findIndex(([a,b])=>a<=t && t<=b); return i<0?null:{kind:'clip', i};
  }
  return null;
}
function edSelection(g, rows){
  if(!ED.sel) return;
  const D=ED.data, [a,b]=ED.sel.kind==='segment'?D.segments[ED.sel.i]:D.audio[ED.sel.i];
  const r=ED.sel.kind==='segment'?rows.picture:rows.source;
  const x0=edX(a), x1=edX(b);
  g.lineWidth=2; g.strokeStyle='#ffffff'; edRound(g, x0+1, r.y+1, Math.max(x1-x0-2,2), r.h-2, 4); g.stroke();
}
function edLines(g, rows){
  const top=ED_RULER, bottom=rows.height-ED_GAP;
  const line=(t,color,w)=>{ if(t==null || t<ED.a || t>ED.b) return; const x=Math.round(edX(t))+0.5; g.fillStyle=color; g.fillRect(x-w/2, top, w, bottom-top); };
  line(ED.hover, 'rgba(255,255,255,.55)', 1);
  line(ED.pos, '#f2c94c', 2);
}
function edInfo(){
  const el=$('ed-info'), D=ED.data;
  if(!D || !ED.sel){ el.textContent=''; return; }
  if(ED.sel.kind==='segment'){
    const [a,b,off]=D.segments[ED.sel.i], [of,shots,conf,frames]=D.segments_info[ED.sel.i]||[];
    el.textContent=`${T('Segment')} ${ED.sel.i+1} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${(off>=0?'+':'')}${off.toFixed(3)} s (${of>=0?'+':''}${of} ${T('fr')}) · ${T('{0} shots',shots)} · ${T('{0} frames',frames)} · ${T('confidence')} ${(+conf).toFixed(2)}`;
  }else{
    const [a,b,m,A]=D.audio[ED.sel.i], [conf]=D.audio_info[ED.sel.i]||[];
    const how={waveform:'validated by the waveform', image:'picture only', unverified:'unverified'}[m]||m;
    el.textContent=`${T('Audio clip')} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${(A*1000).toFixed(1)} ms · ${T(how)}`+(conf?` · ${T('reliability')} ${(+conf).toFixed(1)}`:'');
  }
}

// --- zoom and moving
function edZoom(f, around){
  const D=ED.data; if(!D) return;
  const minSpan=Math.max(edWidth()/40/D.fps, 0.5);   // down to ~40 px per frame
  const t=around??(ED.a+ED.b)/2, span=Math.min(D.duration, Math.max(minSpan, (ED.b-ED.a)*f));
  let a=t-(t-ED.a)/(ED.b-ED.a)*span; a=Math.max(0, Math.min(D.duration-span, a));
  ED.a=a; ED.b=a+span; edDraw();
}
function edPan(dt){
  const D=ED.data, span=ED.b-ED.a; let a=Math.max(0, Math.min(D.duration-span, ED.a+dt)); ED.a=a; ED.b=a+span; edDraw();
}
function edSetup(){
  const c=edCanvas();
  c.addEventListener('wheel', e=>{
    if(!ED.data) return; e.preventDefault();
    if(e.shiftKey || Math.abs(e.deltaX)>Math.abs(e.deltaY)) edPan((e.deltaX||e.deltaY)/edWidth()*(ED.b-ED.a));
    else edZoom(Math.exp(Math.max(-2000,Math.min(2000,e.deltaY))*0.0019), edT(e.offsetX));   // one notch (120): x1.26
  }, {passive:false});
  c.addEventListener('mousedown', e=>{ if(ED.data && e.button===0) ED.drag={x:e.offsetX, a:ED.a, moved:false}; });
  window.addEventListener('mousemove', e=>{
    if(!ED.on || !ED.data) return;
    const rect=c.getBoundingClientRect(), x=e.clientX-rect.left, y=e.clientY-rect.top;
    if(ED.drag){
      const dx=x-ED.drag.x; if(Math.abs(dx)>3) ED.drag.moved=true;
      if(ED.drag.moved){ const span=ED.b-ED.a; let a=ED.drag.a-dx/edWidth()*span; a=Math.max(0,Math.min(ED.data.duration-span,a)); ED.a=a; ED.b=a+span; c.style.cursor='grabbing'; }
    }
    const inside=x>=ED_LABEL && x<=rect.width-8 && y>=0 && y<=rect.height;
    ED.hover=inside?edT(x):null; if(!ED.drag) c.style.cursor=inside?'crosshair':'default';
    edDraw();
  });
  window.addEventListener('mouseup', e=>{
    if(!ED.drag) return;
    const d=ED.drag; ED.drag=null; c.style.cursor='crosshair';
    if(d.moved) return;
    const rect=c.getBoundingClientRect(), x=e.clientX-rect.left, y=e.clientY-rect.top;
    if(x<ED_LABEL) return;
    ED.sel=edItemAt(x,y);
    edSeek(edT(x));
  });
  c.addEventListener('dblclick', e=>{ if(ED.data && e.offsetX>=ED_LABEL){ const t=edFrame(edT(e.offsetX)); ED.pos=t; edCmd({cmd:'play', t}); } });
  c.addEventListener('mouseleave', ()=>{ ED.hover=null; edDraw(); });
  $('ed-zoom-in').onclick=()=>edZoom(0.5);
  $('ed-zoom-out').onclick=()=>edZoom(2);
  $('ed-zoom-all').onclick=()=>{ if(ED.data){ ED.a=0; ED.b=ED.data.duration; edDraw(); } };
  $('ed-zoom-frames').onclick=()=>{ if(ED.data){ edZoom(1e-9, ED.pos); } };
  window.addEventListener('resize', edDraw);
}

// --- the viewer: a window of the program placed over #ed-stage plays and shows both pictures; the page
// sends it commands and reads where it is
ED.pos=0; ED.playing=false; ED.mode='side'; ED.alpha=0.5;
try{ ED.mode=localStorage.getItem('shotsync_ed_mode')||'side'; ED.alpha=+(localStorage.getItem('shotsync_ed_alpha')||0.5); }catch(e){}
async function edCmd(c){
  try{
    const j=await (await fetch('/api/editor',{method:'POST',body:JSON.stringify(c)})).json();
    if(j && j.ok===false && j.error) toast(T(j.error), 6000);
  }catch(e){}
}
function edFrame(t){ const D=ED.data; return Math.max(0, Math.min(D.duration-1/D.fps, Math.floor(t*D.fps+1e-6)/D.fps)); }
function edSeek(t){
  if(!ED.data) return;
  ED.pos=edFrame(t); edKeepInView(); edDraw(); edTimes();
  edCmd({cmd:'seek', t:ED.pos});
}
function edKeepInView(){
  const span=ED.b-ED.a;
  if(ED.pos>ED.b || ED.pos<ED.a){ ED.a=Math.max(0,Math.min(ED.data.duration-span, ED.pos-span*0.1)); ED.b=ED.a+span; }
}
function edStageRect(){ const r=$('ed-stage').getBoundingClientRect(); return [r.left+1, r.top+1, r.width-2, r.height-2]; }
function edTimes(src_t, inside){
  $('ed-dst-t').textContent=tc(ED.pos);
  if(src_t!==undefined){
    $('ed-src-t').textContent = src_t>=0 ? tc(src_t, MODEL.source_fps) : '–';
    $('ed-note').textContent = inside===false ? T('This part of the target is not synced with the source. The source picture is only a guide.') : '';
  }
}
function edView(){
  document.querySelectorAll('#ed-modes button').forEach(b=>b.classList.toggle('sel', b.dataset.mode===ED.mode));
  $('ed-alpha-box').hidden = ED.mode!=='overlay';
  $('ed-alpha').value=Math.round(ED.alpha*100);
  try{ localStorage.setItem('shotsync_ed_mode', ED.mode); localStorage.setItem('shotsync_ed_alpha', ED.alpha); }catch(e){}
}
let ED_POLL=null;
function edPoll(){
  if(ED_POLL) return;
  ED_POLL=setInterval(async()=>{
    if(!ED.on){ clearInterval(ED_POLL); ED_POLL=null; return; }
    let j={open:false};
    try{ j=await (await fetch('/api/editor')).json(); }catch(e){}
    if(!j.open || !ED.on) return;
    ED.playing=j.playing;
    $('ed-play').textContent = j.playing ? '❚❚' : '▶';
    if(j.playing || Math.abs(j.pos-ED.pos)>0.5/ED.data.fps){ ED.pos=j.pos; edKeepInView(); edDraw(); }
    edTimes(j.src_t, j.inside);
  }, 100);
}
// the cuts of the timeline: edges of the segments and of the audio clips
function edCuts(){
  const D=ED.data, c=new Set();
  for(const [a,b] of D.segments){ c.add(a); c.add(b); }
  for(const [a,b] of D.audio){ c.add(a); c.add(b); }
  return [...c].sort((x,y)=>x-y);
}

// the editor is a screen of its own over the main one (Back returns without losing anything)
function openEditor(){
  if(!ED.data) return;
  ED.on=true; $('editor-screen').hidden=false;
  $('ed-name').textContent=(V.target||ED.data.target_path).split(/[\\/]/).pop();
  ED.pos=edFrame(MARK ?? PLAYHEAD ?? ED.pos ?? 0);
  edView(); edKeepInView(); edDraw(); edTimes();
  requestAnimationFrame(()=>edCmd({cmd:'open', source:V.source, target:V.target, analysis:analysisPathValue(), pitch:V.pitch||'keep',
    silent_gaps:!!V.silent_gaps, lang:LANG, t:ED.pos, mode:ED.mode, alpha:ED.alpha, rect:edStageRect()}));
  edPoll();
}
function closeEditor(){
  if(!ED.on) return;
  ED.on=false; $('editor-screen').hidden=true;
  edCmd({cmd:'close'});
  MARK=ED.pos; renderMarks();   // the main view keeps where the editor was
}
edSetup();
$('edit-open').onclick=openEditor;
$('ed-back').onclick=closeEditor;
$('ed-play').onclick=()=>{ if(ED.data) edCmd({cmd:'toggle'}); };
document.querySelectorAll('#ed-modes button').forEach(b=>b.onclick=()=>{ ED.mode=b.dataset.mode; edView(); edCmd({cmd:'view', mode:ED.mode, alpha:ED.alpha}); });
$('ed-alpha').oninput=e=>{ ED.alpha=e.target.value/100; edView(); edCmd({cmd:'view', mode:ED.mode, alpha:ED.alpha}); };
new ResizeObserver(()=>{ if(ED.on) edCmd({cmd:'rect', rect:edStageRect()}); }).observe($('ed-stage'));
window.addEventListener('resize', ()=>{ if(ED.on) edCmd({cmd:'rect', rect:edStageRect()}); });
document.addEventListener('keydown', e=>{
  if(!ED.on || !ED.data) return;
  if(e.target.closest && e.target.closest('input[type=text],select,textarea')) return;
  if(document.querySelector('#modal:not([hidden])')) return;
  const D=ED.data, f=1/D.fps;
  const keys={
    ' ': ()=>edCmd({cmd:'toggle'}),
    'ArrowLeft': ()=> e.shiftKey ? edSeek(ED.pos-1) : (ED.pos=Math.max(0,ED.pos-f), edDraw(), edCmd({cmd:'step', k:-1})),
    'ArrowRight': ()=> e.shiftKey ? edSeek(ED.pos+1) : (ED.pos=Math.min(D.duration-f,ED.pos+f), edDraw(), edCmd({cmd:'step', k:1})),
    'ArrowUp': ()=>{ const c=edCuts().filter(x=>x<ED.pos-f/2); if(c.length) edSeek(c[c.length-1]+f/4); },
    'ArrowDown': ()=>{ const c=edCuts().find(x=>x>ED.pos+f); if(c!=null) edSeek(c+f/4); },
    'Home': ()=>edSeek(0),
    'End': ()=>edSeek(D.duration),
    '+': ()=>edZoom(0.5, ED.pos), '=': ()=>edZoom(0.5, ED.pos),
    '-': ()=>edZoom(2, ED.pos),
    'Escape': closeEditor,
  };
  const fn=keys[e.key];
  if(fn){ e.preventDefault(); if(e.key===' ' && document.activeElement && document.activeElement.blur) document.activeElement.blur(); fn(); }
});
