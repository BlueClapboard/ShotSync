// --- editor (phase E1: view): the analysis on a timeline with zoom down to single frames
// Tracks: frames of the target, picture segments (and edit differences), source audio clips with their
// waveform, target audio waveform. Nothing is generated: the frames are read from the original target as
// they are needed and the waveforms come from the audio the analysis keeps next to each video.
const ED={data:null, a:0, b:0, sel:null, wave:{source:null, target:null}, drag:null, hover:null, on:false, key:'',
  model:null, undo:[], redo:[], dirty:false, edge:null, match:null, tool:'select', cutAt:null};
// the tools' drawings, the same on every system: a razor blade (cut tool: button and cursor, its point on
// the cut line drawn under it) and the trim cursor of the edges (two bars with arrows)
const ED_BLADE="<g transform='rotate(45 12 12)'><path d='M3.2 6.5h17.6c.5 0 .9.4.9.9v2.6a2 2 0 0 0 0 4v2.6c0 .5-.4.9-.9.9H3.2c-.5 0-.9-.4-.9-.9V14a2 2 0 0 0 0-4V7.4c0-.5.4-.9.9-.9z' fill='#fff' stroke='#111' stroke-width='1.1'/><path d='M3.6 8.1h16.8M3.6 15.9h16.8' stroke='#9aa1ad' stroke-width='.6'/><path d='M6.6 12h10.8' stroke='#111' stroke-width='1.5' stroke-linecap='round'/><circle cx='12' cy='12' r='1.5' fill='#111'/><path d='M6 10.6 7.4 12 6 13.4 4.6 12zM18 10.6 19.4 12 18 13.4 16.6 12z' fill='#111'/></g>";
const edSvgCursor=(svg, x, y, fallback)=>`url("data:image/svg+xml,${encodeURIComponent(svg)}") ${x} ${y}, ${fallback}`;
const ED_CUT_CURSOR=edSvgCursor(`<svg xmlns='http://www.w3.org/2000/svg' width='32' height='32' viewBox='0 0 32 32'><svg x='7' y='2' width='18' height='18' viewBox='0 0 24 24'>${ED_BLADE}</svg></svg>`, 16, 21, 'crosshair');
const ED_TRIM_CURSOR=edSvgCursor(`<svg xmlns='http://www.w3.org/2000/svg' width='32' height='32' viewBox='0 0 32 32'><g transform='translate(16 16) scale(.62) translate(-16 -16)' fill='none' stroke-linecap='round' stroke-linejoin='round'><path stroke='#111' stroke-width='5' d='M14 8v16M18 8v16M11 16H4m0 0 3-3m-3 3 3 3M21 16h7m0 0-3-3m3 3-3 3'/><path stroke='#fff' stroke-width='2.4' d='M14 8v16M18 8v16M11 16H4m0 0 3-3m-3 3 3 3M21 16h7m0 0-3-3m3 3-3 3'/></g></svg>`, 16, 16, 'ew-resize');
const edCursorSvg=(paths, x, y, fallback)=>edSvgCursor(`<svg xmlns='http://www.w3.org/2000/svg' width='32' height='32' viewBox='0 0 32 32'><g transform='translate(16 16) scale(.62) translate(-16 -16)' fill='none' stroke-linecap='round' stroke-linejoin='round'><path stroke='#111' stroke-width='5' d='${paths}'/><path stroke='${'#fff'}' stroke-width='2.4' d='${paths}'/></g></svg>`, x, y, fallback);
const ED_RIPPLE_CURSOR=edSvgCursor(`<svg xmlns='http://www.w3.org/2000/svg' width='32' height='32' viewBox='0 0 32 32'><g transform='translate(16 16) scale(.62) translate(-16 -16)' fill='none' stroke-linecap='round' stroke-linejoin='round'><path stroke='#111' stroke-width='5' d='M14 7v18M14 7h-4M14 25h-4M18 16h9m0 0-3-3m3 3-3 3'/><path stroke='#f2c94c' stroke-width='2.4' d='M14 7v18M14 7h-4M14 25h-4M18 16h9m0 0-3-3m3 3-3 3'/></g></svg>`, 16, 16, 'ew-resize');
const ED_SLIP_CURSOR=edCursorSvg('M9 7v18M23 7v18M12 16h8m-8 0 2.5-2.5M12 16l2.5 2.5M20 16l-2.5-2.5M20 16l-2.5 2.5', 16, 16, 'col-resize');
const ED_TRACK_CURSOR=edCursorSvg('M6 10h7M6 16h7M6 22h7M17 9l7 7-7 7', 16, 16, 'e-resize');
const ED_MARKER_COLORS=['#f2c94c','#e46a6a','#5fc48a','#5aa2ff','#c084fc','#f0f0f0'];
// the timeline, as in Premiere: the tools on the left; then the headers of the tracks (lock, name, eye or
// mute / solo) and the tracks: the Sync bar under the ruler, V2 the source picture (its segments), V1 the
// target, A1 the source audio (its clips, and the target audio where there is none), A2 the target audio
const ED_LABEL=168, ED_RULER=26, ED_GAP=2, ED_STRIP=14;
const ED_TRACKS=[['sync','Sync',24],['picture','Source',44],['frames','Target',60],['source','Source',92],['target','Target',80]];
const ED_HEAD={picture:{id:'V2', v:true}, frames:{id:'V1', v:true, fixed:true}, source:{id:'A1'}, target:{id:'A2', fixed:true}};
const ED_CLIP={src:['#7f77c6','#5f57a8'], dst:['#56569a','#42427e'], audio:['#3f8a4e','#2f6e3c'], audioDim:['#2f6a3c','#2f6e3c'], target:['#4c7fb5','#3a6798']};
ED.trk={picture:{lock:false, eye:true, tg:true}, frames:{lock:true, eye:true}, source:{lock:false, mute:false, solo:false, tg:true}, target:{lock:true, mute:true, solo:false}};   // A2 (the whole target audio, for reference) starts muted
ED.snap=true;
try{ const t=JSON.parse(localStorage.getItem('shotsync_ed_tracks')||'null'); if(t) for(const k in ED.trk) Object.assign(ED.trk[k], t[k]||{}, ED_HEAD[k].fixed?{lock:true}:{});
  if(!localStorage.getItem('shotsync_ed_a2_muted')){ ED.trk.target.mute=true; ED.trk.target.solo=false; localStorage.setItem('shotsync_ed_a2_muted','1'); localStorage.setItem('shotsync_ed_tracks', JSON.stringify(ED.trk)); }   // (once: A2 is heard now)
  ED.snap=localStorage.getItem('shotsync_ed_snap')!=='0'; }catch(e){}
const ED_COLORS={ok:'#3b7a57', srcaudio:'#2a4a3a', targetaudio:'#2c5d8f', unverified:'#ef5a52', diff:'#f0c93a', segA:'#5d6fa8', segB:'#4a5a8c'};

function edCanvas(){ return $('ed-canvas'); }
function edWidth(){ return edCanvas().clientWidth - ED_LABEL - 8; }
function edX(t){ return ED_LABEL + (t-ED.a)/(ED.b-ED.a)*edWidth(); }
function edT(x){ return ED.a + (x-ED_LABEL)/edWidth()*(ED.b-ED.a); }
function edRows(){
  let y=ED_RULER+2; const rows={};
  for(const [k,label,h] of ED_TRACKS){ rows[k]={y,h,label}; y+=h+ED_GAP; }
  rows.height=y; return rows;
}

// the analysis of the page, with what the editor needs (loadSavedModel passes it on)
function editorData(j){
  const key = j && j.ok ? j.source_path+'|'+j.target_path+'|'+j.raw.path : '';
  // the same analysis read again with changes not saved yet: the changes stay
  if(ED.dirty && ED.data && key===ED.key && !ED.saving){ $('edit-open').disabled=false; $('edit-qt').disabled=false; return; }
  ED.data = j && j.ok ? j : null;
  $('edit-open').disabled=!ED.data; $('edit-qt').disabled=!ED.data;
  if(!ED.data && ED.on) closeEditor();
  ED.sel=null; ED.wave={source:null,target:null}; ED.fine=new Map(); ED.match=null;
  ED.undo=[]; ED.redo=[]; ED.dirty=false; ED.saving=false;
  if(!ED.data){ ED.model=null; edDraw(); edButtons(); return; }
  if(key!==ED.key){ ED.key=key; ED.a=0; ED.b=ED.data.duration; }
  ED.model=JSON.parse(JSON.stringify({segments:j.raw.segments, audio:j.raw.audio, markers:j.raw.markers||[], gap_gains:j.raw.gap_gains||[], blanks:j.raw.blanks||[]}));
  edDerive();
  ED.saved=edSnapshot();   // as it is saved: going back to it with Undo leaves nothing to save
  for(const which of ['source','target']) edLoadWave(which);
  edButtons(); edDraw();
}
async function edLoadWave(which){
  const path = which==='source' ? (V.source||ED.data.source_path) : (V.target||ED.data.target_path);
  try{
    const r=await fetch('/api/waveform?path='+encodeURIComponent(path)+'&target='+encodeURIComponent(V.target||ED.data.target_path||''));
    const buf=new Int8Array(await r.arrayBuffer());
    if(buf.length) ED.wave[which]={mm:buf, n:buf.length>>1, rate:+r.headers.get('X-Rate'), speed:+r.headers.get('X-Speed'), which, path};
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
  g.fillStyle='#1b1b1b'; g.fillRect(0,0,W,H);
  for(const [k] of ED_TRACKS){
    const r=rows[k];
    g.fillStyle=k==='sync'?'#181818':'#202020'; g.fillRect(ED_LABEL, r.y, W-ED_LABEL-8, r.h);
    g.fillStyle='#111'; g.fillRect(0, r.y+r.h, W, ED_GAP);
    edHeader(g, k, r);
  }
  const D=ED.data;
  if(!D){ g.fillStyle='#9aa1ad'; g.fillText(T('Open an analysis to see it here.'), ED_LABEL+12, rows.picture.y+rows.picture.h/2); edZoombar(); return; }
  edRuler(g, W);
  g.save(); g.beginPath(); g.rect(ED_LABEL, 0, W-ED_LABEL-8, H); g.clip();
  edInOut(g, rows);
  edSyncRow(g, rows.sync);
  edFrames(g, rows.frames);
  edPicture(g, rows.picture);
  edSourceAudio(g, rows.source);
  edTargetAudio(g, rows.target);
  const xe=edX(D.duration);   // past the end of the film
  if(xe<W-8){ g.fillStyle='rgba(0,0,0,.35)'; g.fillRect(Math.max(xe, ED_LABEL), rows.sync.y, W, rows.height-rows.sync.y); g.fillStyle='rgba(255,255,255,.25)'; g.fillRect(Math.round(xe), rows.sync.y, 1, rows.height-rows.sync.y); }
  edDrawClipMarks(g, rows);
  edSelection(g, rows);
  edEdgeLine(g, rows);
  g.restore();
  edLines(g, rows);
  const bx=ED.drag;
  if(bx && bx.box && bx.moved && bx.x1!=null){   // the box being dragged
    const x0=Math.max(ED_LABEL, Math.min(bx.x, bx.x1)), y0=Math.min(bx.y, bx.y1), w=Math.abs(bx.x1-bx.x), h=Math.abs(bx.y1-bx.y);
    g.fillStyle='rgba(45,140,235,.15)'; g.fillRect(x0, y0, w, h); g.strokeStyle='rgba(120,180,255,.9)'; g.lineWidth=1; g.strokeRect(x0+0.5, y0+0.5, w, h);
  }
  edInOutTracks(g, rows);
  edMarkers(g, rows, W);
  // everything but the playhead, kept: while playing only the playhead moves (edDrawPos)
  if(!ED.cacheCv) ED.cacheCv=document.createElement('canvas');
  if(ED.cacheCv.width!==c.width || ED.cacheCv.height!==c.height){ ED.cacheCv.width=c.width; ED.cacheCv.height=c.height; }
  ED.cacheCv.getContext('2d').drawImage(c, 0, 0); ED.cacheKey=[c.width, c.height, ED.a, ED.b].join();
  edPlayhead(g, rows);
  edDragLabel(g);
  edInfo();
  edZoombar();
}
function edDrawPos(){   // only the playhead moved: the kept drawing and the playhead on it
  const c=edCanvas();
  if(!ED.on || !ED.data || !ED.cacheCv || ED.drag || ED.cacheKey!==[c.width, c.height, ED.a, ED.b].join()){ edDraw(); return; }
  const g=c.getContext('2d'), dpr=window.devicePixelRatio||1;
  g.setTransform(1,0,0,1,0,0); g.drawImage(ED.cacheCv, 0, 0); g.setTransform(dpr,0,0,dpr,0,0);
  edPlayhead(g, edRows());
}

// --- the headers of the tracks: lock, name, and the eye (video) or M / S (audio); a click changes them
const ED_ICON={
  eye:new Path2D('M1.5 8s2.4-4.3 6.5-4.3S14.5 8 14.5 8s-2.4 4.3-6.5 4.3S1.5 8 1.5 8z'),
  slash:new Path2D('M2.5 13.5 13.5 2.5'),
  lockBody:new Path2D('M4.8 7h6.4c.7 0 1.3.6 1.3 1.3v4c0 .7-.6 1.3-1.3 1.3H4.8c-.7 0-1.3-.6-1.3-1.3v-4c0-.7.6-1.3 1.3-1.3z'),
  shackle:new Path2D('M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7'),
  shackleOpen:new Path2D('M5.5 7V4.4a2.5 2.5 0 0 1 5 0'),
};
function edIcon(g, x, y, draw){ g.save(); g.translate(x, y); g.lineWidth=1.3; g.lineCap='round'; g.lineJoin='round'; draw(); g.restore(); }
function edHeaderZones(k){   // where each control of a header is (x from, x to)
  const h=ED_HEAD[k]; if(!h) return {};
  const tg=h.fixed ? {} : {tg:[30,56]};   // the badge (V2 / A1): the track is active or not for ↑/↓ and Ctrl+K
  return h.v ? {lock:[4,24], ...tg, eye:[ED_LABEL-32,ED_LABEL-10]} : {lock:[4,24], ...tg, mute:[ED_LABEL-56,ED_LABEL-35], solo:[ED_LABEL-32,ED_LABEL-10]};
}
function edHeader(g, k, r){
  g.fillStyle='#232323'; g.fillRect(0, r.y, ED_LABEL-4, r.h);
  const cy=r.y+r.h/2;
  g.font='11px "Segoe UI", system-ui, sans-serif'; g.textBaseline='middle';
  if(k==='sync'){ g.fillStyle='#8a8a8a'; g.fillText(T('Sync'), 32, cy); return; }
  const h=ED_HEAD[k], st=ED.trk[k], col=h.fixed?'#7a7a7a':'#cfcfcf';
  edIcon(g, 6, cy-8, ()=>{   // the lock
    g.strokeStyle=col; g.fillStyle=col;
    if(st.lock){ g.fill(ED_ICON.lockBody); g.stroke(ED_ICON.shackle); } else { g.stroke(ED_ICON.lockBody); g.stroke(ED_ICON.shackleOpen); }
  });
  const on=h.fixed || st.tg!==false;
  edRound(g, 30, cy-9, 26, 18, 3);
  if(on){ g.fillStyle=h.fixed?'#3a4f66':'#2d8ceb'; g.fill(); } else { g.strokeStyle='#6a6a6a'; g.lineWidth=1; g.stroke(); }
  g.fillStyle=on?'#fff':'#8a8a8a'; g.textAlign='center'; g.fillText(h.id, 43, cy+0.5); g.textAlign='left';
  const z=edHeaderZones(k), room=(h.v ? z.eye[0] : z.mute[0]) - 66;
  let name=T(ED_TRACKS.find(x=>x[0]===k)[1]);
  while(name.length>1 && g.measureText(name).width>room) name=name.slice(0,-2)+'…';
  g.fillStyle='#d6d6d6'; g.fillText(name, 62, cy);
  if(h.v){
    edIcon(g, z.eye[0]+3, cy-8, ()=>{ g.strokeStyle=st.eye?'#cfcfcf':'#6a6a6a'; g.stroke(ED_ICON.eye); g.fillStyle=g.strokeStyle; g.beginPath(); g.arc(8,8,2,0,7); g.fill(); if(!st.eye){ g.strokeStyle='#cfcfcf'; g.stroke(ED_ICON.slash); } });
  }else{
    for(const [key,letter,on] of [['mute','M','#2fb06a'],['solo','S','#e8c93a']]){
      const [x0,x1]=z[key]; edRound(g, x0, cy-8, x1-x0, 16, 3);
      if(st[key]){ g.fillStyle=on; g.fill(); } else { g.strokeStyle='#5a5a5a'; g.lineWidth=1; g.stroke(); }
      g.fillStyle=st[key]?'#111':'#cfcfcf'; g.textAlign='center'; g.fillText(letter, (x0+x1)/2, cy+0.5); g.textAlign='left';
    }
  }
}
function edHeaderAt(x, y){
  if(x>=ED_LABEL-4) return null;
  const rows=edRows();
  for(const k in ED_HEAD){ const r=rows[k]; if(y>=r.y && y<r.y+r.h){
    for(const [what,[x0,x1]] of Object.entries(edHeaderZones(k))) if(x>=x0 && x<=x1) return {k, what};
    return {k, what:null}; } }
  return null;
}
function edHeaderClick(k, what){
  const st=ED.trk[k];
  if(what==='lock'){ if(ED_HEAD[k].fixed){ toast(T('The target cannot be changed: its track is always locked.')); return; } st.lock=!st.lock; if(st.lock && ED.sel && edSelTrack()===k) ED.sel=null; }
  else if(what==='tg') st.tg = st.tg===false;
  else if(what) st[what]=!st[what];
  else return;
  try{ localStorage.setItem('shotsync_ed_tracks', JSON.stringify(ED.trk)); }catch(e){}
  edTrackCmd(); edDraw();
}
// what the viewer shows and plays: the eyes of V2 / V1, and M / S of A1 (the synced audio, as it is exported) and
// A2 (the whole target audio); a solo silences the other one
function edTrackState(){
  const s=ED.trk.source, t=ED.trk.target;
  return {show_src:ED.trk.picture.eye, show_dst:ED.trk.frames.eye,
    mute_src: s.mute || (t.solo && !s.solo), mute_tgt: t.mute || (s.solo && !t.solo)};
}
function edTrackCmd(){ edCmd({cmd:'tracks', ...edTrackState()}); }
function edSelTrack(){ const s=ED.sel; if(!s) return null; return s.kind==='segment' || (s.kind==='gap' && s.track==='picture') ? 'picture' : s.kind==='marker' ? null : 'source'; }
function edLocked(k){ return !!(k && ED.trk[k] && ED.trk[k].lock); }

// --- the Sync bar between the ruler and the tracks: the picture (synced, edit differences, not confirmed)
// and the audio (source audio validated or not, target audio), as in the main window
function edSyncRow(g, r){
  const D=ED.data, on=(a,b)=>!(b<ED.a || a>ED.b), lane1={y:r.y+3, h:8}, lane2={y:r.y+13, h:8};
  const fill=(a,b,col,l)=>{ if(!on(a,b)) return; const x0=Math.round(edX(a)), x1=Math.max(Math.round(edX(b)), x0+1); g.fillStyle=col; g.fillRect(x0, l.y, x1-x0, l.h); };
  for(const [a,b] of D.segments) fill(a,b,ED_COLORS.ok,lane1);
  for(const [a,b] of D.differences) fill(a,Math.max(b,a+0.04),ED_COLORS.diff,lane1);
  for(const [a,b] of edUnverified()) fill(a,b,ED_COLORS.unverified,lane1);
  for(const [a,b,blank] of D.a1gaps) if(!blank && b-a>0.02) fill(a,b,ED_COLORS.targetaudio,lane2);
  for(const G of ED.groups) for(const f of G.frags) fill(f.start,f.end,f.measured==='unverified'?ED_COLORS.srcaudio:ED_COLORS.ok,lane2);
}
// a clip as Premiere draws it: a box with a darker strip on top with its name; returns where its content goes
function edClip(g, a, b, r, colors, label){
  const x0=edX(a), x1=edX(b), w=Math.max(x1-x0,1), y=r.y+1.5, h=r.h-3;
  g.save();
  edRound(g, x0+0.5, y, w-1, h, 3); g.fillStyle=colors[0]; g.fill(); g.clip();
  g.fillStyle=colors[1]; g.fillRect(x0, y, w, ED_STRIP);
  if(label && w>24){ g.font='10px "Segoe UI", system-ui, sans-serif'; g.fillStyle='#ffffff'; g.fillText(label, Math.max(x0, ED_LABEL)+5, y+ED_STRIP/2+0.5); }
  g.restore();
  edRound(g, x0+0.5, y, w-1, h, 3); g.strokeStyle='rgba(0,0,0,.6)'; g.lineWidth=1; g.stroke();
  return {y:y+ED_STRIP, h:h-ED_STRIP, x0, x1};
}
function edPlayhead(g, rows){
  const t=ED.pos; if(t==null || t<ED.a || t>ED.b) return;
  const x=Math.round(edX(t))+0.5;
  g.fillStyle='#2d8ceb'; g.fillRect(x-0.75, ED_RULER, 1.5, rows.height-ED_RULER);
  g.beginPath(); g.moveTo(x-6, ED_RULER-11); g.lineTo(x+6, ED_RULER-11); g.lineTo(x+6, ED_RULER-5); g.lineTo(x, ED_RULER); g.lineTo(x-6, ED_RULER-5); g.closePath(); g.fill();
}
function edRound(g,x,y,w,h,r){ g.beginPath(); g.moveTo(x+r,y); g.arcTo(x+w,y,x+w,y+h,r); g.arcTo(x+w,y+h,x,y+h,r); g.arcTo(x,y+h,x,y,r); g.arcTo(x,y,x+w,y,r); g.closePath(); }

function edRuler(g, W){
  const span=ED.b-ED.a, fps=ED.data.fps, pxPerS=edWidth()/span;
  // a round step that leaves at least ~90 px between labels; below a second, in frames
  const steps=[1/fps,2/fps,5/fps,10/fps,0.5,1,2,5,10,15,30,60,120,300,600,900,1800,3600];
  const step=steps.find(s=>s*pxPerS>=90) || 3600;
  g.fillStyle='#1d1d1d'; g.fillRect(ED_LABEL, 0, W-ED_LABEL-8, ED_RULER);
  if(pxPerS/fps>=240){ edRulerSamples(g, W, pxPerS); return; }
  g.fillStyle='#9a9a9a'; g.strokeStyle='#4a4a4a'; g.lineWidth=1;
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

// very close: the ruler in audio samples, as Premiere: hh:mm:ss:sample of that second (48 kHz)
function edRulerSamples(g, W, pxPerS){
  const pxS=pxPerS/ED_SR, steps=[1,2,5,10,20,50,100,200,500,1000,2000,5000,10000,24000];
  const step=steps.find(s=>s*pxS>=110) || 48000;
  g.fillStyle='#9a9a9a'; g.strokeStyle='#4a4a4a'; g.lineWidth=1;
  const p2=v=>String(v).padStart(2,'0');
  // the seconds as in the timecode (counted in whole frames, like the rest of the editor) and the samples
  // since the start of that second, in round steps from it
  const fps=ED.data.fps, nom=Math.round(fps), secLen=nom/fps;
  for(let sec=Math.floor(Math.floor(ED.a*fps+1e-6)/nom); sec*secLen<=ED.b; sec++){
    const base=sec*secLen;
    for(let m=Math.max(0, Math.ceil((ED.a-base)*ED_SR/step)); base+m*step/ED_SR<=Math.min(ED.b, base+secLen)+1e-9; m++){
      const t=base+m*step/ED_SR, x=Math.round(edX(t))+0.5, r=m*step;
      if(r>0 && base+secLen-t<step/ED_SR/2) continue;   // too close to the next second
      g.beginPath(); g.moveTo(x, ED_RULER-6); g.lineTo(x, ED_RULER); g.stroke();
      const label=`${p2(Math.floor(sec/3600))}:${p2(Math.floor(sec/60)%60)}:${p2(sec%60)}:${String(r).padStart(5,'0')}`, w=g.measureText(label).width;
      g.fillText(label, Math.min(Math.max(x-w/2, ED_LABEL), W-8-w), ED_RULER/2-2);
    }
  }
  if(pxS>=6){
    g.strokeStyle='#2c313a';
    for(let n=Math.ceil(ED.a*ED_SR); n/ED_SR<=ED.b; n++){ const x=Math.round(edX(n/ED_SR))+0.5; g.beginPath(); g.moveTo(x, ED_RULER-3); g.lineTo(x, ED_RULER); g.stroke(); }
  }
  g.strokeStyle='#8a8f98';   // the frame edges stay visible, brighter
  for(let k=Math.ceil(ED.a*fps); k/fps<=ED.b; k++){ const x=Math.round(edX(k/fps))+0.5; g.beginPath(); g.moveTo(x, ED_RULER-10); g.lineTo(x, ED_RULER); g.stroke(); }
}

function edFrames(g, r){   // the target track: a bar with its name (no frames: reading them took a lot of processor)
  const D=ED.data, name=(V.target||D.target_path||'').split(/[\\/]/).pop();
  edClip(g, 0, D.duration, r, ED_CLIP.dst, name);
}

// the picture track as the Sync view draws it: synced segments in green, edit differences in yellow, picture
// not confirmed in red; over it, a thin line between segments and the number and offset of each one
function edUnverified(){ return ED.model ? ED.model.audio.filter(g=>g.measured==='unverified').map(g=>[g.start,g.end]) : []; }
function edPicture(g, r){
  const D=ED.data, on=(a,b)=>!(b<ED.a || a>ED.b);
  D.segments.forEach(([a,b,off],i)=>{
    if(!on(a,b)) return;
    // its number and how far its audio is from its picture (the source audio clip that covers most of it);
    // the picture offset itself in its tooltip and when it is selected
    let best=null, most=0;
    for(const [ca,cb,,A] of D.audio){ const o=Math.min(b,cb)-Math.max(a,ca); if(o>most){ most=o; best=A; } }
    const d=best==null ? null : (best-off)*1000;
    const label=d==null ? `${i+1}` : `${i+1} · ${T('audio')} ${Math.abs(d)<0.05 ? '0 ms' : `${d>0?'+':'−'}${Math.abs(d).toFixed(1)} ms`}`;
    const c=edClip(g, a, b, r, ED_CLIP.src, label);
    if(D.segments_edited[i]){ g.fillStyle='#f2f2f2'; g.fillRect(c.x0+1, r.y+1.5, Math.max(c.x1-c.x0-2,1), 2); }
  });
}

// the text of the Sync view for what is under the mouse
function edHoverText(x, y){
  const rows=edRows(), D=ED.data, t=edT(x); if(!D || x<ED_LABEL) return '';
  const inside=(a,b)=>a<=t && t<b;
  if(y>=rows.picture.y && y<rows.picture.y+rows.picture.h){
    const u=edUnverified().find(([a,b])=>inside(a,b)); if(u) return `${tc(u[0])} – ${tc(u[1])} · ${T('Range not confirmed')}`;
    const df=D.differences.find(([a,b])=>inside(a,Math.max(b,a+0.04))); if(df) return `${tc(df[0])} – ${tc(Math.max(df[1],df[0]+0.04))} · ${T(DIFF_KINDS[df[2]]||df[2])}`;
    const i=D.segments.findIndex(([a,b])=>inside(a,b)); if(i>=0){ const [a,b,off]=D.segments[i]; return `${T('Segment')} ${i+1} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${off.toFixed(3)} s`; }
    return T('No segment');
  }
  if(y>=rows.source.y && y<rows.source.y+rows.source.h){
    const LBL={waveform:'Source audio, validated by the waveform', image:'Source audio, validated by the picture', unverified:'Source audio, not validated'};
    const i=D.audio.findIndex(([a,b])=>inside(a,b));
    if(i<0){ const xb=edXfadeAt(x, y); if(xb) return `${T('Crossfade')} ${xb.ms} ms`+(xb.user?'':` (${T('automatic')})`);
      const p=D.a1gaps.find(([a,b])=>inside(a,b)); return T(p && p[2] ? 'Silence' : 'Target audio'); }
    const [a,b,m,A]=D.audio[i], p=(D.audio_parts[i]||[]).find(([p0,p1])=>inside(p0,p1));
    const how=p ? (p[2]==='unverified' ? 'unverified' : 'image') : 'waveform';   // validated by the waveform, by the picture or not
    return `${tc(a)} – ${tc(b)} · ${T(LBL[how])} · ${T('offset')} ${A.toFixed(3)} s`+(p?` · ${tc(p[0])} – ${tc(p[1])}: ${T(p[2]==='unverified'?'Range not confirmed':'Picture only')}`:'');
  }
  return '';
}

// the waveform of one track between two target times, as Premiere draws it: the real wave around the middle
// line, at its true level (and the gain set in the editor). Far away, from the 10 ms points the analysis keeps
// (the lowest and highest of each); closer, from the real samples (48 kHz, read from the original as they are
// needed), each pixel from its lowest to its highest sample; closer still, the wave itself through its
// samples, with a dot on each one. Target time t is time (t - A)·k in the timeline of that audio.
const ED_SR=48000, ED_CHUNK=1;   // samples: rate, seconds per request
function edFineChunk(wave, c){
  const key=wave.which+':'+c; let x=ED.fine.get(key);
  if(x) return x.data ? x : null;
  x={data:null, start:0}; ED.fine.set(key, x);
  if(ED.fine.size>80) ED.fine.delete(ED.fine.keys().next().value);
  fetch('/api/samples?path='+encodeURIComponent(wave.path)+'&target='+encodeURIComponent(V.target||ED.data.target_path||'')+'&t0='+(c*ED_CHUNK)+'&dur='+(ED_CHUNK+0.02))
    .then(async r=>{ x.start=+r.headers.get('X-Start'); x.data=new Int16Array(await r.arrayBuffer()); edDraw(); })
    .catch(()=>{ ED.fine.delete(key); });
  return null;
}
function edFineRange(wave, u0, u1){   // [lowest, highest] sample (−1…1) between audio times u0 and u1, or null if not here yet
  let lo=1, hi=-1;
  for(let c=Math.floor(u0/ED_CHUNK); c<=Math.floor(u1/ED_CHUNK); c++){
    const x=edFineChunk(wave, c); if(!x) return null;
    const i0=Math.max(0, Math.floor((Math.max(u0, c*ED_CHUNK)-x.start)*ED_SR)), i1=Math.min(x.data.length, Math.ceil((Math.min(u1, (c+1)*ED_CHUNK)-x.start)*ED_SR));
    for(let i=i0;i<Math.max(i1,i0+1) && i<x.data.length;i++){ const v=x.data[i]; if(v<lo*32767) lo=v/32767; if(v>hi*32767) hi=v/32767; }
  }
  return hi<lo ? [0,0] : [lo, hi];
}
function edFineSample(wave, n){   // sample n (at 48 kHz from the start of that audio), or null
  const u=n/ED_SR, c=Math.floor(u/ED_CHUNK), x=edFineChunk(wave, c); if(!x) return null;
  const i=Math.round((u-x.start)*ED_SR); return i>=0 && i<x.data.length ? x.data[i]/32767 : 0;
}
function edWave(g, r, wave, t0, t1, A, k, color, gain_db){
  if(!wave) return;
  const gain=10**((gain_db||0)/20);
  const x0=Math.max(ED_LABEL, Math.floor(edX(t0))), x1=Math.min(ED_LABEL+edWidth(), Math.ceil(edX(t1)));
  if(x1<=x0) return;
  const mid=r.y+r.h/2, half=r.h/2-3, y=v=>mid-Math.max(-1, Math.min(1, v*gain))*half;   // (r: the body of the clip, under its strip)
  const U=t=>(t-A)*k, secPx=Math.abs(U(edT(x0+1))-U(edT(x0)));
  g.save(); g.beginPath(); g.rect(x0, r.y, x1-x0, r.h); g.clip();
  g.fillStyle=color; g.strokeStyle=color;
  if(secPx<1/wave.rate){
    g.globalAlpha=0.35; g.fillRect(x0, Math.round(mid), x1-x0, 1); g.globalAlpha=1;   // the middle line
  }
  if(secPx*ED_SR<1){   // closer than one sample per pixel: the wave through its samples
    const n0=Math.floor(U(edT(x0))*ED_SR)-1, n1=Math.ceil(U(edT(x1))*ED_SR)+1, pts=[];
    let ok=true;
    for(let n=Math.min(n0,n1); n<=Math.max(n0,n1); n++){ const v=edFineSample(wave, n); if(v===null){ ok=false; break; } pts.push([edX(n/ED_SR/k+A), y(v)]); }
    if(ok){
      g.lineWidth=1.2; g.beginPath(); pts.forEach(([px,py],i)=>i?g.lineTo(px,py):g.moveTo(px,py)); g.stroke();
      if(1/(secPx*ED_SR)>=6) for(const [px,py] of pts){ g.fillRect(px-1.5, py-1.5, 3, 3); }
      g.restore(); return;
    }
  }
  for(let x=x0; x<x1; x++){
    const a=U(edT(x)), b=U(edT(x+1)), u0=Math.min(a,b), u1=Math.max(a,b);
    let mm=null;
    if(secPx<1/wave.rate) mm=edFineRange(wave, u0, u1);
    if(!mm){
      let i0=Math.floor(u0*wave.rate), i1=Math.ceil(u1*wave.rate);
      if(i1<=0 || i0>=wave.n) continue;
      i0=Math.max(0,i0); i1=Math.min(wave.n, Math.max(i1,i0+1));
      let lo=127, hi=-127; for(let i=i0;i<i1;i++){ const l=wave.mm[2*i], h=wave.mm[2*i+1]; if(l<lo) lo=l; if(h>hi) hi=h; }
      mm=[lo/127, hi/127];
    }
    const ya=y(mm[1]), yb=y(mm[0]);
    g.fillRect(x, ya, 1, Math.max(1, yb-ya));
  }
  g.restore();
}
function edSourceAudio(g, r){
  const D=ED.data, w=ED.wave.source;
  // where the source audio does not reach: the target audio plays, with its waveform (and the level set
  // over the automatic one in that range)
  const wt=ED.wave.target;
  const targetPart=(p0,p1)=>{
    const gg=ED.model ? edGapGain({a:p0, b:p1}) : 0;
    const c=edClip(g, p0, p1, r, ED_CLIP.target, T('Target audio')+(gg?` · ${gg>0?'+':''}${gg} dB`:''));
    if(wt && ED.model) edWave(g, c, wt, Math.max(p0,ED.a), Math.min(p1,ED.b), 0, 1, 'rgba(205,224,245,.75)', gg);
  };
  for(const [p0,p1,blank] of D.a1gaps){
    if(p1<ED.a || p0>ED.b) continue;
    if(!blank){ if(p1-p0>0.02) targetPart(p0, p1); continue; }
    const x0=Math.max(edX(p0), ED_LABEL), x1=Math.min(edX(p1), ED_LABEL+edWidth());   // blank: silence, nothing plays
    g.strokeStyle='rgba(255,255,255,.18)'; g.lineWidth=1; g.setLineDash([3,3]); g.strokeRect(Math.round(x0)+0.5, r.y+2.5, Math.max(Math.round(x1-x0)-1,1), r.h-5); g.setLineDash([]);
    if(x1-x0>60){ g.font='10px "Segoe UI", system-ui, sans-serif'; g.fillStyle='#7d7d7d'; g.fillText(T('Silence'), x0+6, r.y+ED_STRIP/2+2); }
  }
  const clips=D.audio.map((c,i)=>[c,i]).sort((x,y)=>x[0][0]-y[0][0]);
  for(const [[a,b,m,A],i] of clips){
    if(b<ED.a || a>ED.b) continue;
    // the clip, with its number and level; inside, each piece with its own colour: green what the waveform or
    // the picture validated, dark green what not
    const gain=D.audio_gain[i];
    const c=edClip(g, a, b, r, ED_CLIP.audio, `${T('Clip')} ${i+1}`+(gain?` · ${gain>0?'+':''}${gain} dB`:''));
    const x0=c.x0, x1=c.x1, cr={y:c.y, h:c.h};
    for(const f of ED.groups[i].frags){
      if(f.measured!=='unverified') continue;
      const q0=edX(f.start), q1=edX(f.end); if(q1<ED_LABEL || q0>ED_LABEL+edWidth()) continue;
      g.fillStyle=ED_COLORS.srcaudio; g.fillRect(q0, c.y, Math.max(q1-q0,1), c.h-1);
      g.fillStyle='rgba(239,90,82,.7)'; g.fillRect(q0, c.y, Math.max(q1-q0,1), 3);
    }
    if(D.audio_edited[i]){ g.fillStyle='#f2f2f2'; g.fillRect(x0+1, r.y+1.5, Math.max(x1-x0-2,1), 2); }
    if(ED.hoverClip===i || (ED.sel && ED.sel.kind==='clip' && edSelIndex()===i) || (ED.drag && ED.drag.kind==='fade' && ED.drag.i===i)){
      for(const [hx] of edFadeHandles(i)){ g.fillStyle='#d9d9d9'; g.fillRect(hx-4, c.y+2, 8, 8); g.strokeStyle='#111'; g.lineWidth=1; g.strokeRect(hx-3.5, c.y+2.5, 7, 7); }
    }
    // the source audio of this clip: target time t is source time (t - A), in the timeline of its audio
    if(w){ const k=D.audio_speed/(w.speed||D.audio_speed); edWave(g, {y:cr.y, h:cr.h}, w, Math.max(a,ED.a), Math.min(b,ED.b), A, k, 'rgba(230,240,235,.72)', gain); }
  }
  edCrossfades(g, r);
  if(!w){ g.fillStyle='#9aa1ad'; g.fillText(T('No saved audio to draw the waveform (analyse again).'), ED_LABEL+10, r.y+r.h-10); }
}
// the fades of A1, as they sound (the export and the player), constant power as in Premiere: the ones set in
// the editor inside their clip, to silence (fade out, orange) or from silence (fade in, blue); the usual short
// crossfades (10 ms between source clips, 80 ms with the target audio) at the other cuts, fainter
function edCrossfades(g, r){
  const D=ED.data, sel=edXfadeOf(ED.sel), hov=ED.xfHover;
  const boxes=D.xfades.map(b=>[b.t0, b.t1, b.kind, b]);
  const y0=r.y+ED_STRIP+1, h=r.h-ED_STRIP-3;
  for(const [t0, t1, kind, bx] of boxes){
    if(t1<ED.a || t0>ED.b) continue;
    let x0=edX(t0), x1=edX(t1); if(x1-x0<3){ const m=(x0+x1)/2; x0=m-1.5; x1=m+1.5; }
    const user=kind!=='x' || bx.user;
    if(bx===sel || bx===hov){ g.fillStyle=bx===sel?'rgba(45,140,235,.45)':'rgba(255,255,255,.12)'; g.fillRect(x0-1, y0-1, x1-x0+2, h+2); }
    g.fillStyle=user?'rgba(20,20,28,.5)':'rgba(20,20,28,.35)'; g.fillRect(x0, y0, x1-x0, h);
    g.strokeStyle=bx===sel?'#ffffff':user?'rgba(255,255,255,.85)':'rgba(255,255,255,.45)'; g.lineWidth=bx===sel?2:1; g.strokeRect(Math.round(x0)+0.5, y0+0.5, Math.max(Math.round(x1-x0)-1,1), h-1);
    if(x1-x0<8) continue;
    g.lineWidth=1.3;
    for(const out of kind==='x' ? [true, false] : [kind==='out']){
      g.strokeStyle=out?'rgba(255,190,120,.95)':'rgba(140,220,255,.95)'; g.beginPath();
      for(let x=x0; x<=x1; x++){ const k=(x-x0)/(x1-x0)*Math.PI/2, v=out?Math.cos(k):Math.sin(k), y=y0+h-2-v*(h-4); if(x===x0) g.moveTo(x,y); else g.lineTo(x,y); }
      g.stroke();
    }
  }
}
function edTargetAudio(g, r){
  const D=ED.data, w=ED.wave.target, name=(V.target||D.target_path||'').split(/[\\/]/).pop();
  const c=edClip(g, 0, D.duration, r, ED_CLIP.target, name);
  if(!w){ g.fillStyle='#d6e2ef'; g.fillText(T('No saved audio to draw the waveform (analyse again).'), ED_LABEL+10, c.y+c.h/2); return; }
  edWave(g, c, w, ED.a, ED.b, 0, 1, 'rgba(210,228,248,.8)');
}

function edItemAt(x, y){
  const rows=edRows(), t=edT(x), D=ED.data;
  if(!D || x<ED_LABEL) return null;
  if(y>=rows.picture.y && y<rows.picture.y+rows.picture.h){
    const i=D.segments.findIndex(([a,b])=>a<=t && t<b);
    if(i>=0) return {kind:'segment', obj:ED.model.segments[i]};
    const g=edGaps(D.segments).find(([a,b])=>a<=t && t<b); return g?{kind:'gap', track:'picture', a:g[0], b:g[1]}:null;
  }
  if(y>=rows.source.y && y<rows.source.y+rows.source.h){
    const i=D.audio.findIndex(([a,b])=>a<=t && t<b);
    const xb=edXfadeAt(x, y); if(xb) return {kind:'xfade', i:xb.i, key:xb.key};
    if(i>=0) return {kind:'clip', obj:ED.groups[i].frags[0]};
    const g=D.a1gaps.find(([a,b])=>a<=t && t<b); return g?{kind:'gap', track:'audio', a:g[0], b:g[1], blank:g[2]}:null;
  }
  return null;
}
function edSelRange(){
  const D=ED.data, s=ED.sel; if(!s || !D) return null;
  if(s.kind==='xfade') return null;
  if(s.kind==='gap') return [s.a, s.b];
  const i=edSelIndex(); if(i<0) return null;
  return s.kind==='segment' ? D.segments[i].slice(0,2) : D.audio[i].slice(0,2);
}
function edSelection(g, rows){
  if(ED.trackSel && !ED.drag){   // the track select tool: what it would move
    const r=rows[ED.trackSel.row], items=ED.trackSel.row==='picture'?ED.data.segments:ED.data.audio;
    g.fillStyle='rgba(255,255,255,.14)';
    for(const i of ED.trackSel.idx){ const [a,b]=items[i]; edRound(g, edX(a)+1, r.y+2, Math.max(edX(b)-edX(a)-2,2), r.h-4, 3); g.fill(); }
  }
  const many=edSelList();
  if(many.length>1){
    g.lineWidth=2; g.strokeStyle='#ffffff';
    for(const it of many){ const row=it.kind==='segment'?'picture':'source', i=row==='picture'?ED.model.segments.indexOf(it.obj):edGroupIndex(it.obj), [a,b]=edSpan(row,i), r=rows[row];
      g.fillStyle='rgba(255,255,255,.10)'; edRound(g, edX(a)+1, r.y+1, Math.max(edX(b)-edX(a)-2,2), r.h-2, 4); g.fill(); g.stroke(); }
    return;
  }
  const range=edSelRange(); if(!range) return;
  const r=(ED.sel.kind==='segment' || ED.sel.track==='picture')?rows.picture:rows.source;
  const x0=edX(range[0]), x1=edX(range[1]);
  g.lineWidth=2; g.strokeStyle='#ffffff'; if(ED.sel.kind==='gap') g.setLineDash([5,4]);
  edRound(g, x0+1, r.y+1, Math.max(x1-x0-2,2), r.h-2, 4); g.stroke(); g.setLineDash([]);
  // the edge under the mouse, ready to be dragged
}
function edEdgeLine(g, rows){
  const d=ED.drag;
  const e = d && d.kind==='edge' ? {track:d.row==='picture'?'picture':'audio', t:edSpan(d.row, d.i)[d.side==='start'?0:1]} : d ? null : ED.edge;
  if(!e) return;
  const r=e.track==='picture'?rows.picture:rows.source, x=Math.round(edX(e.t))+0.5;
  g.fillStyle='#ffffff'; g.fillRect(x-1.5, r.y-3, 3, r.h+6);
}
function edLines(g, rows){
  const top=ED_RULER, bottom=rows.height-ED_GAP;
  if(ED.cutAt){   // the cut tool: where the click would cut, under the blade (solid on the track that is cut)
    const r=ED.cutAt.kind==='segment'?rows.picture:rows.source, x=Math.round(edX(ED.cutAt.t))+0.5;
    g.strokeStyle='rgba(255,255,255,.8)'; g.lineWidth=1; g.setLineDash([4,3]);
    g.beginPath(); g.moveTo(x, top); g.lineTo(x, bottom); g.stroke(); g.setLineDash([]);
    g.fillStyle='#ffffff'; g.fillRect(x-1, r.y-3, 2, r.h+6);
  }
  const line=(t,color,w)=>{ if(t==null || t<ED.a || t>ED.b) return; const x=Math.round(edX(t))+0.5; g.fillStyle=color; g.fillRect(x-w/2, top, w, bottom-top); };
  if(!ED.cutAt) line(ED.hover, 'rgba(255,255,255,.55)', 1);
}
function edInfo(){
  const el=$('ed-info'), D=ED.data;
  edTools();
  if(!D || !ED.sel){ el.textContent=''; return; }
  if(edMulti()){ const l=edSelList(), ns=l.filter(it=>it.kind==='segment').length, nc=l.length-ns;
    el.textContent=T('{0} items selected', l.length)+(ns?` · ${T('{0} segments', ns)}`:'')+(nc?` · ${T('{0} audio clips', nc)}`:''); return; }
  if(ED.sel.kind==='marker'){ el.textContent=`${T(ED.sel.clip?'Clip marker':'Marker')} · ${tc(edMarkerT(ED.sel))}`+(ED.sel.obj.text?` · ${ED.sel.obj.text}`:''); return; }
  const i=edSelIndex();
  if(ED.sel.kind==='xfade'){ const b=edXfadeOf(ED.sel); el.textContent = b ? `${T('Crossfade')} · ${tc(b.t0)} · ${b.ms} ms`+(b.user?` · ${T('automatic')}: ${b.auto} ms`:` (${T('automatic')})`) : ''; return; }
  if(ED.sel.kind==='gap'){
    const gg=ED.sel.track==='audio' && !ED.sel.blank ? edGapGain(ED.sel) : 0;
    el.textContent = `${T(ED.sel.track==='audio'?(ED.sel.blank?'Silence here':'Target audio here'):'No synced picture here')} · ${tc(ED.sel.a)} – ${tc(ED.sel.b)} · ${(ED.sel.b-ED.sel.a).toFixed(2)} s`+(gg?` · ${T('level over the automatic one')} ${gg>0?'+':''}${gg} dB`:'');
  }else if(ED.sel.kind==='segment'){
    const [a,b,off]=D.segments[i], [of,shots,conf,frames]=D.segments_info[i]||[];
    el.textContent=`${T('Segment')} ${i+1} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${(off>=0?'+':'')}${off.toFixed(3)} s (${of>=0?'+':''}${Math.round(of*100)/100} ${T('fr')}) · ${T('{0} shots',shots)} · ${T('{0} frames',frames)} · ${T('confidence')} ${(+conf).toFixed(2)}`+(D.segments_edited[i]?` · ${T('edited')}`:'');
  }else{
    const [a,b,m,A]=D.audio[i], [conf]=D.audio_info[i]||[];
    const how={waveform:'validated by the waveform', image:'picture only', unverified:'unverified'}[m]||m;
    const notValidated=(D.audio_parts[i]||[]).reduce((t,[p0,p1])=>t+p1-p0,0);
    el.textContent=`${T('Audio clip')} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${(A*1000).toFixed(2)} ms · ${T(how)}`+(notValidated?` (${T('{0} s not validated', notValidated.toFixed(1))})`:'')+(conf?` · ${T('reliability')} ${(+conf).toFixed(1)}`:'')+(D.audio_gain[i]?` · ${T('gain')} ${D.audio_gain[i]>0?'+':''}${D.audio_gain[i]} dB`:'')+(D.audio_edited[i]?` · ${T('edited')}`:'');
  }
}

// --- zoom and moving
// the view can go past the end of the film (zoom out beyond the whole film), as in Premiere
function edViewMax(){ return ED.data.duration*2; }
function edViewA(a, span){ return Math.max(0, Math.min(Math.max(0, edViewMax()-span), a)); }
function edZoom(f, around){
  const D=ED.data; if(!D) return;
  const minSpan=edWidth()/20/ED_SR;   // down to ~20 px per audio sample
  const t=around??(ED.a+ED.b)/2, span=Math.min(edViewMax(), Math.max(minSpan, (ED.b-ED.a)*f));
  let a=t-(t-ED.a)/(ED.b-ED.a)*span; a=edViewA(a, span);
  ED.a=a; ED.b=a+span; edDraw();
}
function edPan(dt){
  const span=ED.b-ED.a; let a=edViewA(ED.a+dt, span); ED.a=a; ED.b=a+span; edDraw();
}
// --- editing with the mouse (P2): moving clips, trimming their edges (normal, rolling with Ctrl, ripple with
// the ripple tool) and slipping what plays inside them. Every move of the mouse starts again from the model
// as it was when the drag began, so going back undoes what the drag had overwritten.
function edRowAt(y){ const r=edRows(); for(const k of ['picture','source']) if(y>=r[k].y && y<r[k].y+r[k].h) return k; return null; }
function edItemsFrom(row, t){   // the items of a track that start at t or later
  const D=ED.data, items=row==='picture'?D.segments:D.audio, f=0.5/D.fps;
  return items.map((x,i)=>[x[0],i]).filter(([a])=>a>=t-f).map(([,i])=>i);
}
function edSpan(row, i){ const it=(row==='picture'?ED.data.segments:ED.data.audio)[i]; return [it[0], it[1]]; }
function edObjs(row, idx){ return idx.flatMap(i=>row==='picture' ? [ED.model.segments[i]] : ED.groups[i].frags); }
function edRestore(base){ ED.model=JSON.parse(base); edDerive(); }
// the fade handles of an audio clip: a small square at each top corner, at the end of its fade
function edFadeHandles(i){
  const D=ED.data, [a,b]=D.audio[i], [fi,fo]=D.audio_fades[i]||[];
  const x0=edX(a), x1=edX(b), w=x1-x0;
  if(w<24) return [];
  return [[Math.min(x0+Math.max(6, fi?edX(a+fi/1000)-x0:0), x0+w/2), 'in'], [Math.max(x1-Math.max(6, fo?x1-edX(b-fo/1000):0), x0+w/2), 'out']];
}
function edFadeHandleAt(x, y){
  const rows=edRows(), r=rows.source, D=ED.data;
  if(y<r.y+ED_STRIP || y>r.y+ED_STRIP+14) return null;
  const t=edT(x), i=D.audio.findIndex(([a,b])=>a<=t && t<b); if(i<0) return null;
  for(const [hx, side] of edFadeHandles(i)) if(Math.abs(hx-x)<=6) return {i, side};
  return null;
}
function edFadeTo(d, x){
  const D=ED.data, G=ED.groups[d.i], a=G.frags[0].start, b=G.frags[G.frags.length-1].end, t=edT(x);
  let ms=Math.round((d.side==='in' ? t-a : b-t)*100)*10;
  ms=Math.max(0, Math.min(5000, Math.round((b-a)*1000), ms));
  const x_=G.frags[d.side==='in'?0:G.frags.length-1], k='fade_'+d.side;
  const off = Math.abs(x-(d.side==='in'?edX(a):edX(b)))<=4;   // back at the edge: no fade set (the usual one)
  if(off) delete x_[k]; else x_[k]=ms;
  ED.sel={kind:'clip', obj:G.frags[0]};
  d.label = off ? T(d.side==='in'?'Fade in':'Fade out')+' · '+T('usual') : `${T(d.side==='in'?'Fade in':'Fade out')} ${ms} ms`;
}
function edDragStart(x, y){
  const row=edRowAt(y); if(!row) return null;
  const base=edSnapshot(), t=edT(x), common={x, a:ED.a, moved:false, base, row};
  if(edLocked(row)){ if(['select','track','ripple','slip'].includes(ED.tool) && edItemAt(x,y)) toast(T('The track is locked.')); return null; }
  if(ED.tool==='track'){ const idx=edItemsFrom(row, t); return idx.length ? {...common, kind:'move', idx} : null; }
  if(ED.tool==='select' && row==='source'){
    const fh=edFadeHandleAt(x, y);
    if(fh) return {...common, kind:'fade', i:fh.i, side:fh.side};
  }
  if(ED.tool==='select' || ED.tool==='ripple'){
    const edge=edEdgeAt(x, y);
    if(edge){
      const i = row==='picture' ? ED.model.segments.indexOf(edge.obj) : edGroupIndex(edge.obj);
      return {...common, kind:'edge', side:edge.side, i, t0:edge.t, ripple:ED.tool==='ripple'};
    }
  }
  const it=edItemAt(x, y);
  if(it && it.kind==='xfade' && ED.tool==='select'){ const b=edXfadeOf(it); return b ? {...common, kind:'xfade', i:it.i, key:it.key, t0:b.t0, max:b.max} : null; }
  if(!it || (it.kind!=='segment' && it.kind!=='clip')) return null;
  const i = it.kind==='segment' ? ED.model.segments.indexOf(it.obj) : edGroupIndex(it.obj);
  if(ED.tool==='select'){
    const list=edSelList();
    if(list.length>1 && list.some(q=>edSameItem(q, it))){
      const idx=edSelIdx(list);
      if(['picture','source'].some(r=>idx[r].length && edLocked(r))){ toast(T('The track is locked.')); return null; }
      return {...common, kind:'mmove', idx};
    }
    ED.msel=[];
    return {...common, kind:'move', idx:[i]};
  }
  if(ED.tool==='slip') return {...common, kind:'slip', idx:[i]};
  return null;
}
function edDragTo(d, x, e){
  edRestore(d.base);
  const before=new Map([...ED.model.segments, ...ED.model.audio].map(o=>[o, JSON.stringify(o)]));
  if(d.kind==='move') edMoveTo(d, x);
  else if(d.kind==='mmove') edMultiMoveTo(d, x);
  else if(d.kind==='slip') edSlipTo(d, x);
  else if(d.kind==='edge') edEdgeTo(d, x, e.ctrlKey||e.metaKey);
  else if(d.kind==='fade') edFadeTo(d, x);
  else if(d.kind==='xfade'){ const fr=edXfadeFrag(d.i, d.key), ms=Math.max(0, Math.min(d.max, Math.round((edT(x)-d.t0)*1000))); if(fr) fr[d.key]=ms; ED.sel={kind:'xfade', i:d.i, key:d.key}; d.label=`${T('Crossfade')} ${ms} ms`; }
  for(const [o,j] of before) if((ED.model.segments.includes(o) || ED.model.audio.includes(o)) && JSON.stringify(o)!==j) o.edited=true;   // only what changed
  edDerive();
  edCanvas().style.cursor = d.kind==='edge' ? (d.ripple ? ED_RIPPLE_CURSOR : ED_TRIM_CURSOR) : d.kind==='slip' ? ED_SLIP_CURSOR : d.kind==='fade' || d.kind==='xfade' ? 'ew-resize' : 'default';
  edDraw();
}
// how much a drag moved, as the label next to the mouse shows it
function edDeltaText(row, dt, what){
  const D=ED.data, sign=dt>0?'+':dt<0?'−':'±', a=Math.abs(dt);
  const v = row==='picture' ? T('{0} fr.', Math.round(a*D.fps)) : a<1 ? `${(a*1000).toFixed(2)} ms · ${Math.round(a*ED_SR)} ${T('smp')}` : `${a.toFixed(3)} s`;
  return (what?T(what)+' ':'')+sign+v;
}
function edDragLabel(g){
  const d=ED.drag; if(!d || !d.moved || !d.label || !ED.mouse) return;
  g.font='11px "Segoe UI", system-ui, sans-serif'; g.textBaseline='middle';
  const w=g.measureText(d.label).width+12, x=Math.min(ED.mouse.x+14, edCanvas().clientWidth-w-10), y=Math.max(2, ED.mouse.y-30);
  edRound(g, x, y, w, 20, 4); g.fillStyle='rgba(12,12,12,.9)'; g.fill(); g.strokeStyle='#2d8ceb'; g.lineWidth=1; g.stroke();
  g.fillStyle='#ffffff'; g.fillText(d.label, x+6, y+10.5);
}
// a move snaps one of the edges of what moves to the cuts, the playhead or the markers (when snap is on)
function edSnapMove(dt, spans, row, idx, excl){
  if(!ED.snap) return dt;
  const D=ED.data, cands=[ED.pos, ...ED.model.markers.map(m=>m.t)], px=edWidth()/(ED.b-ED.a);
  const ex = excl || {picture:row==='picture'?idx:[], source:row==='source'?idx:[]};
  D.segments.forEach(([a,b],i)=>{ if(!ex.picture.includes(i)) cands.push(a,b); });
  D.audio.forEach(([a,b],i)=>{ if(!ex.source.includes(i)) cands.push(a,b); });
  let best=null;
  for(const [a,b] of spans) for(const e of [a,b]) for(const c of cands){ const dd=Math.abs((e+dt-c)*px); if(dd<=8 && (!best || dd<best.d)) best={d:dd, dt:c-e}; }
  return best ? best.dt : dt;
}
// items moved by dt (their place and what plays in them; the picture by whole frames)
function edShiftItems(row, idx, dt){
  const D=ED.data, M=ED.model;
  if(row==='picture'){ const k=Math.round(dt*D.fps); for(const s of idx.map(i=>M.segments[i])) s.offset_frames+=k; }
  else for(const x of edObjs(row, idx)){ x.start+=dt; x.end+=dt; x.A+=dt; }
}
// what is moved over another item covers it, as in Premiere: the other one is cut back, split or removed
function edOverwrite(row, keep, a, b){
  const D=ED.data, M=ED.model, fps=D.fps;
  if(row==='picture'){
    const n0=Math.round(a*fps), n1=Math.round(b*fps)-1, r=D.raw.ratio, aOf=(s,n)=>Math.round((n-s.offset_frames)/r);
    for(const s of [...M.segments]){
      if(keep.includes(s)) continue;
      const s0=edN(s,s.a0), s1=edN(s,s.a1);
      if(s1<n0 || s0>n1) continue;
      if(s0>=n0 && s1<=n1){ M.segments.splice(M.segments.indexOf(s),1); continue; }
      if(s0<n0 && s1>n1){ const right=JSON.parse(JSON.stringify(s)); let a0=aOf(right,n1+1); while(edN(right,a0)<=n1) a0++; right.a0=Math.min(right.a1,a0); right.edited=true; M.segments.push(right);
        let a1=aOf(s,n0-1); while(edN(s,a1)>=n0) a1--; s.a1=Math.max(s.a0,a1); edSplitMarks(s, right, 'picture'); continue; }
      if(s0<n0){ let a1=aOf(s,n0-1); while(edN(s,a1)>=n0) a1--; s.a1=Math.max(s.a0,a1); }
      else{ let a0=aOf(s,n1+1); while(edN(s,a0)<=n1) a0++; s.a0=Math.min(s.a1,a0); }
    }
  }else{
    for(const x of [...M.audio]){
      if(keep.includes(x) || x.end<=a+1e-9 || x.start>=b-1e-9) continue;
      if(x.start>=a-1e-9 && x.end<=b+1e-9){ M.audio.splice(M.audio.indexOf(x),1); continue; }
      if(x.start<a && x.end>b){ const right={...x, start:b, cut:true, edited:true}; M.audio.push(right); x.end=a; edSplitMarks(x, right, 'source'); continue; }
      if(x.start<a) x.end=a; else{ x.start=b; x.cut=true; }
    }
  }
}
// nothing beyond the end of the film (after a ripple)
function edClampFilm(row){
  const D=ED.data, M=ED.model;
  if(row==='picture'){
    const last=D.raw.target_frames-1, r=D.raw.ratio;
    for(const s of [...M.segments]){ if(edN(s,s.a0)>last){ M.segments.splice(M.segments.indexOf(s),1); continue; }
      while(s.a1>s.a0 && edN(s,s.a1)>last) s.a1--; }
  }else for(const x of [...M.audio]){ if(x.start>=D.duration-1e-6) M.audio.splice(M.audio.indexOf(x),1); else if(x.end>D.duration) x.end=D.duration; }
}
function edMoveTo(d, x){
  const D=ED.data, spans=d.idx.map(i=>edSpan(d.row,i));
  const s0=Math.min(...spans.map(s=>s[0])), s1=Math.max(...spans.map(s=>s[1]));
  const clamp=v=>Math.max(-s0, Math.min(D.duration-s1, v));
  let dt=clamp(edSnapMove(clamp(edT(x)-edT(d.x)), spans, d.row, d.idx));
  dt = d.row==='picture' ? Math.round(dt*D.fps)/D.fps : Math.round(dt*ED_SR)/ED_SR;   // audio: to the sample
  dt=clamp(dt);
  const objs=edObjs(d.row, d.idx);
  edShiftItems(d.row, d.idx, dt);
  for(const [a,b] of spans) edOverwrite(d.row, objs, a+dt, b+dt);
  ED.sel={kind:d.row==='picture'?'segment':'clip', obj:objs[0]};
  d.label=edDeltaText(d.row, dt);
}
function edSlipTo(d, x){
  const D=ED.data, R=D.raw, i=d.idx[0];
  let dt=edT(x)-edT(d.x);
  if(d.row==='picture'){
    const s=ED.model.segments[i], r=R.ratio; let k=Math.round(dt*D.fps/r);
    k=Math.max(s.a1-(R.source_frames-1), Math.min(s.a0, k));
    s.a0-=k; s.a1-=k; s.offset_frames+=k*r; dt=k*r/D.fps;
    ED.sel={kind:'segment', obj:s};
  }else{
    dt=Math.round(dt*ED_SR)/ED_SR;
    for(const f of ED.groups[i].frags) f.A+=dt;
    ED.sel={kind:'clip', obj:ED.groups[i].frags[0]};
  }
  d.label=edDeltaText(d.row, dt, 'Slip');
}
function edEdgeTo(d, x, roll){
  const row=d.row, track=row==='picture'?'picture':'audio';
  const objAt=(i,side)=> row==='picture' ? ED.model.segments[i] : (side==='end' ? ED.groups[i].frags[ED.groups[i].frags.length-1] : ED.groups[i].frags[0]);
  const t=edSnap(edT(x), {obj:objAt(d.i, d.side)});
  if(!d.ripple) edMoveEdgeOnly({track, side:d.side, obj:objAt(d.i, d.side)}, t, roll);
  else edRipple(row, d.i, d.side, t, objAt);
  edDerive();
  const now=edSpan(row, d.i)[d.side==='start'?0:1];
  ED.sel={kind:row==='picture'?'segment':'clip', obj:objAt(d.i,'start')};
  d.label=(d.ripple?T('Ripple')+' ':roll?T('Roll')+' ':'')+edDeltaText(row, now-d.t0).replace(/^([+−±])/, '$1');
}
// a ripple edit: the edge moves and everything after it on the track moves with it, so no gap opens or closes
function edRipple(row, i, side, t, objAt){
  const track=row==='picture'?'picture':'audio', span=edSpan(row, i), later=edItemsFrom(row, span[1]).filter(j=>j!==i);
  if(side==='end'){
    const d=t-span[1];
    if(d>0) edShiftItems(row, later, d);   // room first, then the edge
    edMoveEdgeOnly({track, side:'end', obj:objAt(i,'end')}, t, false);
    edDerive();
    const actual=edSpan(row, i)[1]-span[1];
    if(Math.abs(actual-Math.max(d,0))>1e-6) edShiftItems(row, later, actual-Math.max(d,0));
  }else{
    const d=t-span[0];
    if(d>0){ edMoveEdgeOnly({track, side:'start', obj:objAt(i,'start')}, t, false); edDerive(); const actual=edSpan(row, i)[0]-span[0]; edShiftItems(row, [i, ...later], -actual); }
    else{ edShiftItems(row, [i, ...later], -d); edDerive(); edMoveEdgeOnly({track, side:'start', obj:objAt(i,'start')}, span[0], false); }
  }
  edClampFilm(row);
}

// the playhead follows the mouse on the ruler (the viewer is asked for the picture at most every 80 ms)
let ED_SCRUB_T=0;
function edScrub(x){
  ED.pos=edFrame(Math.max(0, Math.min(ED.data.duration, edT(x)))); edDraw(); edTimes();
  const now=performance.now(); if(now-ED_SCRUB_T>80){ ED_SCRUB_T=now; edCmd({cmd:'seek', t:ED.pos}); }
}
// a time typed in the timecode field: h:mm:ss:ff (or fewer parts), or digits only as Premiere (1000 = 10 s)
function edParseTc(text){
  const D=ED.data, fps=Math.round(D.fps); text=String(text).trim(); if(!text) return null;
  let parts;
  if(/^\d+$/.test(text)){ const p=text.padStart(8,'0'); parts=[p.slice(0,-6), p.slice(-6,-4), p.slice(-4,-2), p.slice(-2)]; }
  else parts=text.split(/[:;.,]/);
  const n=parts.map(Number); if(n.some(x=>!isFinite(x))) return null;
  while(n.length<4) n.unshift(0);
  const [h,m,sec,f]=n.slice(-4);   // timecode as the ruler counts it (the nominal frame rate per second)
  return Math.min(D.duration, (((h*60+m)*60+sec)*fps + f)/D.fps);
}
function edToggleSnap(){ ED.snap=!ED.snap; try{ localStorage.setItem('shotsync_ed_snap', ED.snap?'1':'0'); }catch(e){} edSnapButton(); toast(T(ED.snap?'Snap on':'Snap off')); }
function edSnapButton(){ const b=$('ed-snap'); if(b) b.classList.toggle('sel', ED.snap); }
// the zoom bar under the tracks: the part of the film shown; drag it to move, drag its ends to zoom
function edZoombar(){
  const D=ED.data, th=$('ed-zthumb'); if(!th) return;
  if(!D){ th.style.left='0'; th.style.width='100%'; return; }
  const V=edViewMax(); th.style.left=(ED.a/V*100)+'%'; th.style.width=Math.max(0.5,(ED.b-ED.a)/V*100)+'%';
}
function edZoombarSetup(){
  const bar=$('ed-zoombar'), th=$('ed-zthumb');
  let drag=null;
  bar.addEventListener('mousedown', e=>{
    if(!ED.data || e.button!==0) return;
    const r=bar.getBoundingClientRect(), t=(e.clientX-r.left)/r.width*edViewMax();
    const side=e.target.classList.contains('zh') ? (e.target.classList.contains('l')?'l':'r') : (e.target===th?'m':null);
    if(!side){ const span=ED.b-ED.a; ED.a=edViewA(t-span/2, span); ED.b=ED.a+span; edDraw(); return; }   // a click outside: it goes there
    drag={side, x:e.clientX, a:ED.a, b:ED.b, w:r.width}; e.preventDefault();
  });
  window.addEventListener('mousemove', e=>{
    if(!drag || !ED.data) return;
    const D=ED.data, V=edViewMax(), dt=(e.clientX-drag.x)/drag.w*V, min=Math.max(edWidth()/40/D.fps, 0.5);
    if(drag.side==='m'){ const span=drag.b-drag.a; ED.a=edViewA(drag.a+dt, span); ED.b=ED.a+span; }
    else if(drag.side==='l') ED.a=Math.max(0, Math.min(drag.b-min, drag.a+dt));
    else ED.b=Math.min(V, Math.max(drag.a+min, drag.b+dt));
    edDraw();
  });
  window.addEventListener('mouseup', ()=>{ drag=null; });
  bar.addEventListener('dblclick', ()=>{ if(ED.data){ ED.a=0; ED.b=ED.data.duration; edDraw(); } });
}
function edSetup(){
  const c=edCanvas();
  c.addEventListener('wheel', e=>{
    if(!ED.data) return; e.preventDefault();
    if(e.shiftKey || Math.abs(e.deltaX)>Math.abs(e.deltaY)) edPan((e.deltaX||e.deltaY)/edWidth()*(ED.b-ED.a));
    else edZoom(Math.exp(Math.max(-2000,Math.min(2000,e.deltaY))*0.0019), edT(e.offsetX));   // one notch (120): x1.26
  }, {passive:false});
  c.addEventListener('mousedown', e=>{
    if(!ED.data || e.button!==0) return;
    const hd=edHeaderAt(e.offsetX, e.offsetY);
    if(hd){ edHeaderClick(hd.k, hd.what); return; }
    if(e.offsetX<ED_LABEL) return;
    const mk=edMarkerAt(e.offsetX, e.offsetY);
    if(mk){ ED.drag={x:e.offsetX, a:ED.a, moved:false, marker:mk, before:edSnapshot()}; return; }
    const cm=ED.tool==='select' && edClipMarkerAt(e.offsetX, e.offsetY);
    if(cm && !edLocked(cm.row)){ ED.drag={x:e.offsetX, a:ED.a, moved:false, cmark:cm, before:edSnapshot()}; return; }
    // the ruler and the Sync bar: the playhead goes where the mouse is, and follows it while dragging
    if(e.offsetY<edRows().picture.y){ ED.drag={x:e.offsetX, a:ED.a, moved:true, scrub:true}; edScrub(e.offsetX); return; }
    if(ED.tool==='hand' || ED.tool==='zoom'){ ED.drag={x:e.offsetX, a:ED.a, moved:false, tool:ED.tool}; return; }
    if(ED.tool==='cut'){ ED.drag={x:e.offsetX, a:ED.a, moved:false, cut:true}; return; }
    const mod=e.shiftKey||e.ctrlKey||e.metaKey, under=edItemAt(e.offsetX, e.offsetY), item=under && (under.kind==='segment' || under.kind==='clip');
    if(ED.tool==='select' && mod && item){ ED.drag={x:e.offsetX, a:ED.a, moved:false, toggle:true}; return; }   // Shift / Ctrl + click: adds or takes out
    const d=edDragStart(e.offsetX, e.offsetY);
    if(d) ED.drag=d;
    else if(ED.tool==='select' && !(under && under.kind==='xfade')) ED.drag={x:e.offsetX, y:e.offsetY, a:ED.a, moved:false, box:true, add:mod, base:edSelList()};   // a box over empty space selects what it touches
    else ED.drag={x:e.offsetX, a:ED.a, moved:false};
  });
  window.addEventListener('mousemove', e=>{
    if(!ED.on || !ED.data) return;
    const rect=c.getBoundingClientRect(), x=e.clientX-rect.left, y=e.clientY-rect.top;
    if(ED.drag){
      const dx=x-ED.drag.x; if(Math.abs(dx)>3) ED.drag.moved=true;
      if(ED.drag.scrub){ edScrub(x); }
      else if(ED.drag.cmark){ if(ED.drag.moved){ edMoveClipMarker(ED.drag.cmark, ED.snap ? edSnap(edT(x), {obj:null}) : edT(x)); edDraw(); c.style.cursor='ew-resize'; } }
      else if(ED.drag.tool==='zoom' || ED.drag.toggle){}
      else if(ED.drag.box){ if(ED.drag.moved){ ED.drag.x1=x; ED.drag.y1=y;
        const got=edBoxItems(ED.drag.x, ED.drag.y, x, y), list=ED.drag.add ? [...ED.drag.base] : [];
        for(const it of got) if(!list.some(q=>edSameItem(q,it))) list.push(it);
        ED.msel = list.length>1 ? list : []; ED.sel = list.length ? list[list.length-1] : null; ED.tools=''; edInfo(); } }
      else if(ED.drag.moved && ED.drag.marker){ ED.drag.marker.t=Math.max(0, Math.min(ED.data.duration, edSnap(edT(x), {obj:null}))); edDraw(); c.style.cursor='ew-resize'; }
      else if(ED.drag.moved && ED.drag.kind){ edDragTo(ED.drag, x, e); }
      else if(ED.drag.kind){}
      else if(ED.drag.moved){ const span=ED.b-ED.a; let a=edViewA(ED.drag.a-dx/edWidth()*span, span); ED.a=a; ED.b=a+span; c.style.cursor='grabbing'; }
    }
    ED.mouse={x, y};
    const inside=edInside(x, y);
    ED.hover=inside?edT(x):null;
    if(!ED.drag){ const tip=inside?edHoverText(x,y):''; if(c.title!==tip) c.title=tip; }
    if(!ED.drag) edCursor();
    edDraw();
  });
  window.addEventListener('mouseup', e=>{
    if(!ED.drag) return;
    const d=ED.drag; ED.drag=null; edCursor();
    if(d.scrub){ edSeek(ED.pos); return; }
    if(d.cmark){
      if(d.moved){ if(d.before!==edSnapshot()){ ED.undo.push(d.before); ED.redo=[]; edChanged(); } }
      else{ ED.sel={kind:'marker', obj:d.cmark.m, clip:{row:d.cmark.row, obj:d.cmark.obj}}; edSeek(d.cmark.t); }
      return;
    }
    if(d.tool==='zoom'){ if(!d.moved){ const rect=c.getBoundingClientRect(); edZoom(e.altKey?2:0.5, edT(e.clientX-rect.left)); } return; }
    if(d.tool==='hand') return;
    if(d.toggle){
      const rect=c.getBoundingClientRect(), it=edItemAt(e.clientX-rect.left, e.clientY-rect.top);
      if(it && (it.kind==='segment' || it.kind==='clip')){
        const list=[...edSelList()], k=list.findIndex(q=>edSameItem(q,it));
        if(k>=0) list.splice(k,1); else list.push(it);
        edSetMulti(list); edDraw();
      }
      return;
    }
    if(d.box && d.moved){ edDraw(); return; }
    if(d.marker){
      if(d.moved){ if(JSON.stringify(d.before)!==JSON.stringify(edSnapshot())){ ED.undo.push(d.before); ED.redo=[]; edChanged(); } }
      else{ ED.sel={kind:'marker', obj:d.marker}; edSeek(d.marker.t); }
      return;
    }
    if(d.cut){
      if(d.moved) return;
      const rect=c.getBoundingClientRect(), x=e.clientX-rect.left, y=e.clientY-rect.top, tg=edCutTarget(x,y);
      if(tg && edLocked(tg.kind==='segment'?'picture':'source')){ toast(T('The track is locked.')); return; }
      if(tg) edDo(()=>{ ED.sel={kind:tg.kind, obj:tg.obj}; const r=edSplitAt(tg.kind, tg.obj, tg.t); return r; });
      return;
    }
    if(d.kind && d.moved){
      if(edSnapshot()!==d.base){ ED.undo.push(d.base); ED.redo=[]; edChanged(); } else edDraw();
      return;
    }
    if(d.moved) return;
    const rect=c.getBoundingClientRect(), x=e.clientX-rect.left, y=e.clientY-rect.top;
    if(x<ED_LABEL) return;
    ED.sel=edItemAt(x,y); ED.msel=[];
    edSeek(edT(x)); edMeasure();
  });
  c.addEventListener('contextmenu', edMenu);
  c.addEventListener('dblclick', e=>{
    const mk=ED.data && edMarkerAt(e.offsetX, e.offsetY);
    if(mk){ ED.sel={kind:'marker', obj:mk}; ED.tools=''; edInfo(); const inp=document.querySelector('#ed-marker-text'); if(inp){ inp.focus(); inp.select(); } return; }
    if(ED.tool==='cut') return;
    if(ED.data && e.offsetX>=ED_LABEL){ const t=edFrame(edT(e.offsetX)); ED.pos=t; edCmd({cmd:'play', t}); } });
  c.addEventListener('mouseleave', ()=>{ ED.hover=null; ED.mouse=null; ED.cutAt=null; ED.edge=null; edDraw(); });
  edZoombarSetup();
  const tcIn=$('ed-tc');
  tcIn.addEventListener('focus', ()=>setTimeout(()=>tcIn.select(), 0));
  tcIn.addEventListener('keydown', e=>{
    if(e.key==='Enter'){ const t=edParseTc(tcIn.value); if(t!=null) edSeek(t); tcIn.blur(); e.preventDefault(); }
    else if(e.key==='Escape'){ tcIn.blur(); e.preventDefault(); }
    e.stopPropagation();
  });
  tcIn.addEventListener('blur', ()=>edTimes());
  $('ed-snap').onclick=()=>{ edToggleSnap(); $('ed-snap').blur(); };
  edSnapButton();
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
  edStopRev();
  ED.pos=edFrame(t); edKeepInView(); edDraw(); edTimes();
  edCmd({cmd:'seek', t:ED.pos});
}
function edKeepInView(){
  const span=ED.b-ED.a;
  if(ED.pos>ED.b || ED.pos<ED.a){ ED.a=edViewA(ED.pos-span*0.1, span); ED.b=ED.a+span; }
}
function edStageRect(){ const r=$('ed-stage').getBoundingClientRect(); return [r.left+1, r.top+1, r.width-2, r.height-2]; }
function edTimes(src_t, inside){
  $('ed-dst-t').textContent=tc(ED.pos);
  const tcIn=$('ed-tc'); if(tcIn && document.activeElement!==tcIn) tcIn.value=tc(ED.pos);
  if(src_t!==undefined){
    $('ed-src-t').textContent = src_t>=0 ? tc(src_t, MODEL.source_fps) : '–';
    $('ed-note').textContent = inside===false ? T('There is no source picture in this part.') : '';
  }
}
function edView(){
  document.querySelectorAll('#ed-modes button').forEach(b=>b.classList.toggle('sel', b.dataset.mode===ED.mode));
  $('ed-alpha-box').hidden = ED.mode!=='overlay';
  $('ed-alpha').value=Math.round(ED.alpha*100);
  try{ localStorage.setItem('shotsync_ed_mode', ED.mode); localStorage.setItem('shotsync_ed_alpha', ED.alpha); }catch(e){}
}
let ED_POLL=null;
function edPoll(){   // the position, the state and the meters of the viewer: 20 times a second playing, 4 paused
  if(ED_POLL) return;
  const loop=async()=>{
    if(!ED.on){ ED_POLL=null; return; }
    await edPollOnce();
    ED_POLL=ED.on ? setTimeout(loop, ED.playing || ED.rev ? 50 : 250) : null;
  };
  ED_POLL=setTimeout(loop, 0);
}
async function edPollOnce(){
    let j={open:false};
    try{ j=await (await fetch('/api/editor')).json(); }catch(e){}
    if(j.gain && ED.gainReq) edGainResult(j.gain);
    if(!j.open || !ED.on) return;
    ED.playing=j.playing;
    if(ED.loop && ED.inP!=null && ED.outP!=null){
      if(j.playing && j.pos>=ED.outP) edCmd({cmd:'play', t:ED.inP});
      else if(!j.playing && Date.now()-ED.loop>1000) ED.loop=0;
    }
    $('ed-play').textContent = j.playing ? '❚❚' : '▶';
    if(j.playing || Math.abs(j.pos-ED.pos)>0.5/ED.data.fps){ ED.pos=j.pos; edKeepInView(); edDrawPos(); }
    edTimes(j.src_t, j.inside);
    edMeters(j.levels, j.channels);
}

// the level meters on the right of the timeline: one per channel of the audio being played (the layout of
// the source audio), from -60 to 0 dBFS, green / yellow from -12 / red from -3, the highest point of the last
// 1.5 s and a light that stays on when it reached 0 dB (a click clears it)
const MET={names:[], lv:[], hold:[], holdT:[], clip:[], t:0};
const MET_W=14, MET_GAP=3, MET_SCALE=26, MET_MIN=-60;
function edMeters(levels, names){
  const now=performance.now(), dt=MET.t ? (now-MET.t)/1000 : 0; MET.t=now;
  if(names && names.join()!==MET.names.join()){ MET.names=names; MET.lv=names.map(()=>MET_MIN); MET.hold=names.map(()=>MET_MIN); MET.holdT=names.map(()=>0); MET.clip=names.map(()=>false); }
  MET.names.forEach((_,k)=>{
    const v=levels ? Math.max(MET_MIN, levels[k]) : MET_MIN;
    MET.lv[k]=Math.max(v, MET.lv[k]-30*dt);   // it rises at once and falls at 30 dB per second
    if(v>=MET.hold[k] || now-MET.holdT[k]>1500){ MET.hold[k]=v; MET.holdT[k]=now; }
    if(levels && levels[k]>=-0.1) MET.clip[k]=true;
  });
  edDrawMeters();
}
function edDrawMeters(){
  const c=$('ed-meters'); if(!c || !ED.on) return;
  const n=MET.names.length, rows=edRows(), dpr=window.devicePixelRatio||1;
  const W=n ? n*(MET_W+MET_GAP)+MET_SCALE : 0, H=rows.height;
  if(c.width!==Math.round(W*dpr) || c.height!==Math.round(H*dpr)){ c.width=Math.round(W*dpr); c.height=Math.round(H*dpr); c.style.width=W+'px'; c.style.height=H+'px'; }
  if(!n) return;
  const g=c.getContext('2d'); g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,W,H);
  const top=ED_RULER+12, bottom=H-16, y=db=>bottom-(Math.max(MET_MIN,Math.min(0,db))-MET_MIN)/-MET_MIN*(bottom-top);
  g.font='10px "Segoe UI", system-ui, sans-serif'; g.textBaseline='middle';
  MET.names.forEach((name,k)=>{
    const x=k*(MET_W+MET_GAP);
    g.fillStyle=MET.clip[k]?'#ef5a52':'#2a2e35'; g.fillRect(x, ED_RULER+2, MET_W, 6);   // the clip light
    g.fillStyle='#0e1013'; g.fillRect(x, top, MET_W, bottom-top);
    const lv=MET.lv[k];
    for(const [a,b,col] of [[MET_MIN,-12,'#3fb56b'],[-12,-3,'#e8c93a'],[-3,0,'#ef5a52']]){
      if(lv<=a) break;
      g.fillStyle=col; g.fillRect(x, y(Math.min(lv,b)), MET_W, y(a)-y(Math.min(lv,b)));
    }
    const h=MET.hold[k];
    if(h>MET_MIN){ g.fillStyle=h>-3?'#ef5a52':h>-12?'#e8c93a':'#3fb56b'; g.fillRect(x, Math.round(y(h))-1, MET_W, 2); }
    g.fillStyle='#9aa1ad'; g.textAlign='center'; g.fillText(name, x+MET_W/2, H-7);
  });
  g.textAlign='left'; g.fillStyle='#9aa1ad';
  const sx=n*(MET_W+MET_GAP)+1;
  for(const db of [0,-6,-12,-18,-24,-36,-48,-60]){ g.fillText(String(db), sx, y(db)); }
  g.fillText('dB', sx, H-7);
}
$('ed-meters').addEventListener('click', ()=>{ MET.clip=MET.names.map(()=>false); edDrawMeters(); });
// the cuts of the timeline: edges of the segments and of the audio clips
function edActive(k){ return ED.trk[k].tg!==false; }   // the track is active (its badge in blue)
function edCuts(){   // the edit points of the active tracks (↑ / ↓)
  const D=ED.data, c=new Set();
  if(edActive('picture')) for(const [a,b] of D.segments){ c.add(a); c.add(b); }
  if(edActive('source')){ for(const [a,b] of D.audio){ c.add(a); c.add(b); } for(const [a,b] of ED.model.blanks){ c.add(a); c.add(b); } }
  return [...c].sort((x,y)=>x-y);
}
// Ctrl+K: what lies under the playhead on the active tracks is split there
function edSplitActive(){
  const D=ED.data, t=ED.pos, f=0.5/D.fps, jobs=[];
  if(edActive('picture') && !edLocked('picture')){ const i=D.segments.findIndex(([a,b])=>a<t-f && t<b-f); if(i>=0) jobs.push(['segment', ED.model.segments[i]]); }
  if(edActive('source') && !edLocked('source')){ const i=D.audio.findIndex(([a,b])=>a<t-f && t<b-f); if(i>=0) jobs.push(['clip', ED.groups[i].frags[0]]); }
  if(!jobs.length){ toast(T(edActive('picture')||edActive('source') ? 'The playhead is not inside a clip of the active tracks.' : 'No track is active: click V2 or A1 to activate it.')); return; }
  edDo(()=>{ for(const [k,o] of jobs) edSplitAt(k, o, t); });
}

// the editor is a screen of its own over the main one (Back returns without losing anything)
function openEditor(){
  if(!ED.data) return;
  ED.on=true; $('editor-screen').hidden=false;
  $('ed-name').textContent=(V.target||ED.data.target_path).split(/[\\/]/).pop();
  ED.pos=edFrame(MARK ?? PLAYHEAD ?? ED.pos ?? 0);
  edView(); edKeepInView(); edDraw(); edTimes();
  requestAnimationFrame(()=>edCmd({cmd:'open', source:V.source, target:V.target, analysis:analysisPathValue(), pitch:V.pitch||'keep',
    silent_gaps:!!V.silent_gaps, lang:LANG, t:ED.pos, mode:ED.mode, alpha:ED.alpha, rect:edStageRect(), tracks:edTrackState()}));
  edPoll();
}
function closeEditor(){
  if(!ED.on) return;
  if(ED.dirty) toast(T('The changes of the editor are not saved yet: the exports use the saved analysis.'), 6000);
  ED.on=false; $('editor-screen').hidden=true;
  edCmd({cmd:'close'});
  MARK=ED.pos; renderMarks();   // the main view keeps where the editor was
}
edSetup();
$('edit-open').onclick=openEditor;
// the new editor, in Qt (ui/editor.py): a window of its own; when it saves, the page reads the analysis again
let QT_SAVES=null, QT_POLL=null;
async function qtEditorPoll(){
  try{
    const j=await (await fetch('/api/editor')).json();
    if(QT_SAVES!==null && j.qt_saves!==QT_SAVES){ QT_SAVES=j.qt_saves; checkAnalysis(); }
    QT_SAVES=j.qt_saves;
    if(!j.qt_open){ clearInterval(QT_POLL); QT_POLL=null; }
  }catch(e){}
}
$('edit-qt').onclick=async ()=>{
  if(!ED.data) return;
  if(ED.on) closeEditor();
  if(ED.dirty) toast(T('The changes of the other editor are not saved: the new editor opens the saved analysis.'), 6000);
  try{ QT_SAVES=(await (await fetch('/api/editor')).json()).qt_saves; }catch(e){ QT_SAVES=null; }
  await edCmd({cmd:'qtopen', source:V.source, target:V.target, analysis:analysisPathValue(), pitch:V.pitch||'keep',
    silent_gaps:!!V.silent_gaps, lang:LANG});
  if(!QT_POLL) QT_POLL=setInterval(qtEditorPoll, 1000);
};
$('ed-back').onclick=closeEditor;
$('ed-play').onclick=()=>{ if(ED.data) edCmd({cmd:'toggle'}); };
document.querySelectorAll('#ed-modes button').forEach(b=>b.onclick=()=>{ ED.mode=b.dataset.mode; edView(); edCmd({cmd:'view', mode:ED.mode, alpha:ED.alpha}); });
$('ed-alpha').oninput=e=>{ ED.alpha=e.target.value/100; edView(); edCmd({cmd:'view', mode:ED.mode, alpha:ED.alpha}); };
new ResizeObserver(()=>{ if(ED.on) edCmd({cmd:'rect', rect:edStageRect()}); }).observe($('ed-stage'));
window.addEventListener('resize', ()=>{ if(ED.on) edCmd({cmd:'rect', rect:edStageRect()}); });
document.addEventListener('keydown', e=>{
  if(!ED.on || !ED.data || $('ed-gaindlg')) return;
  if(e.target.closest && e.target.closest('input,select,textarea')) return;
  if(document.querySelector('#modal:not([hidden])')) return;
  const D=ED.data, f=1/D.fps;
  const keys={
    ' ': ()=>{ if(e.ctrlKey && e.shiftKey){ edLoopInOut(); return; } const rev=!!ED.rev; edStopRev(); ED.loop=0; if(!rev) edCmd({cmd:'toggle'}); },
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

// --- editing (phase E2). The editor changes a copy of what the analysis keeps (ED.model): the picture
// segments (source frames a0..a1 shown at target frame round(ratio·a + offset)) and the source audio clips
// (target start..end, offset A: target time t plays source time t - A). The timeline is drawn from that copy;
// Save writes it in the analysis, which works out the rest again (differences, joins between clips).
function edN(s, a){ return Math.round(ED.data.raw.ratio*a + s.offset_frames); }
function edSort(){
  ED.model.segments.sort((x,y)=>edN(x,x.a0)-edN(y,y.a0));
  ED.model.audio.sort((x,y)=>x.start-y.start);
}
function edDerive(){
  const D=ED.data, fps=D.fps, R=D.raw, M=ED.model;
  edSort();
  M.markers=M.markers||[]; M.markers.sort((x,y)=>x.t-y.t); M.gap_gains=M.gap_gains||[];
  D.segments=M.segments.map(s=>[edN(s,s.a0)/fps, (edN(s,s.a1)+1)/fps, s.offset_frames/fps]);
  D.segments_info=M.segments.map(s=>[s.offset_frames, s.shots||0, s.confidence||0, s.a1-s.a0+1]);
  D.segments_edited=M.segments.map(s=>!!s.edited);
  // the analysis keeps the source audio in pieces (one per way it was checked: waveform, picture only,
  // unverified); pieces in a row with the same offset are one clip in the editor (as in the project export).
  // A split (S) marks the piece where a clip starts (cut), so the two halves stay apart.
  const groups=[];
  for(const g of M.audio){
    const G=groups[groups.length-1], p=G && G.frags[G.frags.length-1];
    if(p && Math.abs(g.start-p.end)<1e-6 && Math.abs(g.A-p.A)<=1e-6 && !g.cut) G.frags.push(g); else groups.push({frags:[g]});
  }
  ED.groups=groups;
  const kind=f=>f.some(x=>x.measured==='waveform')?'waveform':f.every(x=>x.measured==='unverified')?'unverified':(f.find(x=>x.measured!=='unverified')||f[0]).measured;
  D.audio=groups.map(G=>[G.frags[0].start, G.frags[G.frags.length-1].end, kind(G.frags), G.frags[0].A]);
  D.audio_info=groups.map(G=>[Math.max(...G.frags.map(x=>x.confidence||0))]);
  D.audio_edited=groups.map(G=>G.frags.some(x=>x.edited));
  D.audio_gain=groups.map(G=>+G.frags[0].gain_db||0);
  D.audio_fades=groups.map(G=>[G.frags[0].fade_in, G.frags[G.frags.length-1].fade_out]);
  D.audio_parts=groups.map(G=>G.frags.length>1 ? G.frags.filter(x=>x.measured!=='waveform').map(x=>[x.start,x.end,x.measured]) : []);
  // A1 where there is no source clip: the target audio, or silence where it was left blank (Delete)
  M.blanks=edTrimBlanks(M.blanks||[]);
  D.a1gaps=[];
  for(const [p0,p1] of edGaps(D.audio)){
    let p=p0;
    for(const [s0,s1] of M.blanks){ const a=Math.max(s0,p), b=Math.min(s1,p1); if(b-a<=1e-6) continue; if(a-p>1e-6) D.a1gaps.push([p,a,false]); D.a1gaps.push([a,b,true]); p=b; }
    if(p1-p>1e-6) D.a1gaps.push([p,p1,false]);
  }
  D.xfades=edXfades();
  // what lies between two segments (as the analysis classifies it, without looking at the pictures)
  const diffs=[], segs=M.segments;
  for(let k=0;k<=segs.length;k++){
    const L=segs[k-1], Rt=segs[k];
    const fa=(Rt?Rt.a0-1:R.source_frames-1)-(L?L.a1+1:0)+1;
    const n0=L?edN(L,L.a1)+1:0, fn=(Rt?edN(Rt,Rt.a0)-1:R.target_frames-1)-n0+1;
    if(fa<=0 && fn===0) continue;
    const kind = fn<0 ? 'repeated_in_source' : fa<=0 ? 'missing_from_source' : fn<=0 ? 'extra_in_source' : 'replaced';
    diffs.push([n0/fps, (n0+Math.max(fn,0))/fps, kind]);
  }
  D.differences=diffs;
}
// the ranges left blank: sorted and joined, and only where no source clip plays (a clip put there fills it)
function edTrimBlanks(list){
  const D=ED.data, joined=[];
  for(const [a,b] of [...list].map(x=>[+x[0],+x[1]]).filter(([a,b])=>b-a>1e-6).sort((x,y)=>x[0]-y[0])){
    const L=joined[joined.length-1]; if(L && a<=L[1]+1e-6) L[1]=Math.max(L[1],b); else joined.push([a,b]);
  }
  const out=[];
  for(let [a,b] of joined){
    for(const [s,e] of D.audio){ if(e<=a || s>=b) continue; if(s>a) out.push([a,s]); a=Math.max(a,e); if(a>=b) break; }
    if(b-a>1e-6) out.push([a,b]);
  }
  return out;
}
function edBlankAdd(a, b){ ED.model.blanks.push([a,b]); }   // (joined and trimmed by edDerive)
function edBlankRemove(a, b){   // the target audio again in [a, b)
  const out=[];
  for(const [s,e] of ED.model.blanks){ if(e<=a || s>=b){ out.push([s,e]); continue; } if(s<a) out.push([s,a]); if(e>b) out.push([b,e]); }
  ED.model.blanks=out;
}
// the crossfades of A1 as the export makes them: the fades set in the editor (in, out) and the automatic
// crossfades at the cuts (x): 10 ms between two different source clips, 80 ms with the target audio or a
// blank; the length of an automatic one can be changed (xfade_in on the clip that starts at the cut,
// xfade_out on a clip with no clip after it)
function edXfades(){
  const D=ED.data, out=[], f=1e-3;
  const room=t=>{ const p=D.a1gaps.find(([a])=>Math.abs(a-t)<f); return p ? p[1]-p[0] : 0; };
  const xf=(t, auto, i, key, len)=>{ const fr=key==='xfade_in'?ED.groups[i].frags[0]:ED.groups[i].frags[ED.groups[i].frags.length-1], user=fr[key]!=null, ms=user?+fr[key]:auto, max=Math.max(0, Math.min(2000, Math.floor(len*1000)));
    return {t0:t, t1:t+Math.min(ms,max)/1000, kind:'x', i, key, auto, ms:Math.min(ms,max), user, max}; };
  for(let i=0;i<D.audio.length;i++){
    const [a,b,,A]=D.audio[i], [fi,fo]=D.audio_fades[i]||[], prev=D.audio[i-1], next=D.audio[i+1];
    if(fi) out.push({t0:a, t1:Math.min(b, a+fi/1000), kind:'in'});
    if(fo) out.push({t0:Math.max(a, b-fo/1000), t1:b, kind:'out'});
    if(prev && Math.abs(prev[1]-a)<f){
      const same=Math.abs(prev[3]-A)<1e-6 && D.audio_gain[i-1]===D.audio_gain[i];
      if(!same && !(D.audio_fades[i-1]||[])[1] && !fi) out.push(xf(a, 10, i, 'xfade_in', b-a));
    }else if(a>0.02 && !fi) out.push(xf(a, 80, i, 'xfade_in', b-a));
    if(!(next && Math.abs(next[0]-b)<f) && D.duration-b>0.02 && !fo) out.push(xf(b, 80, i, 'xfade_out', room(b)));
  }
  return out;
}
function edXfadeOf(sel){ return sel && sel.kind==='xfade' ? ED.data.xfades.find(x=>x.kind==='x' && x.i===sel.i && x.key===sel.key) : null; }
function edXfadeFrag(i, key){ const G=ED.groups[i]; return G && (key==='xfade_in' ? G.frags[0] : G.frags[G.frags.length-1]); }
function edXfadeAt(x, y){   // the automatic crossfade box under the mouse (A1, below the strip of the clips)
  const r=edRows().source, D=ED.data; if(!D || !D.xfades || y<r.y+ED_STRIP+1 || y>r.y+r.h-2) return null;
  let best=null;
  for(const b of D.xfades){ if(b.kind!=='x') continue; let x0=edX(b.t0), x1=edX(b.t1); if(x1-x0<3){ const m=(x0+x1)/2; x0=m-1.5; x1=m+1.5; }
    if(x>=x0-1 && x<=x1+1 && (!best || x1-x0<best.w)) best={b, w:x1-x0}; }
  return best ? best.b : null;
}
// several items selected at once (Shift / Ctrl + click, a box dragged over empty space, Ctrl+A): ED.msel
// holds them ({kind:'segment'|'clip', obj}); with one item or none, ED.sel alone as always
ED.msel=[];
function edValid(it){ return it.kind==='segment' ? ED.model.segments.includes(it.obj) : it.kind==='clip' ? !!ED.groups && edGroupIndex(it.obj)>=0 && ED.groups[edGroupIndex(it.obj)].frags[0]===it.obj : false; }
function edSelList(){
  const m=ED.msel.filter(edValid);
  if(m.length>1 && ED.sel && m.some(q=>edSameItem(q, ED.sel))) return m;   // (another item chosen alone: the group is over)
  return ED.sel && (ED.sel.kind==='segment' || ED.sel.kind==='clip') && edValid(ED.sel) ? [ED.sel] : [];
}
function edMulti(){ return edSelList().length>1; }
function edSelIdx(list){   // the indexes of the items, by track
  const o={picture:[], source:[]};
  for(const it of list){ if(it.kind==='segment') o.picture.push(ED.model.segments.indexOf(it.obj)); else o.source.push(edGroupIndex(it.obj)); }
  return o;
}
function edSetMulti(list){
  ED.msel = list.length>1 ? list : [];
  ED.sel = list.length ? list[list.length-1] : null;
  ED.tools=''; edInfo();
}
function edSelectAll(){
  const list=[];
  if(!edLocked('picture')) for(const s of ED.model.segments) list.push({kind:'segment', obj:s});
  if(!edLocked('source')) for(const G of ED.groups) list.push({kind:'clip', obj:G.frags[0]});
  edSetMulti(list); edDraw();
}
// the items under a box dragged over the tracks (only the tracks it covers, and not the locked ones)
function edBoxItems(x0, y0, x1, y1){
  const D=ED.data, rows=edRows(), t0=edT(Math.min(x0,x1)), t1=edT(Math.max(x0,x1)), ya=Math.min(y0,y1), yb=Math.max(y0,y1), out=[];
  const hit=r=>yb>=r.y && ya<=r.y+r.h;
  if(hit(rows.picture) && !edLocked('picture')) D.segments.forEach(([a,b],i)=>{ if(b>t0 && a<t1) out.push({kind:'segment', obj:ED.model.segments[i]}); });
  if(hit(rows.source) && !edLocked('source')) D.audio.forEach(([a,b],i)=>{ if(b>t0 && a<t1) out.push({kind:'clip', obj:ED.groups[i].frags[0]}); });
  return out;
}
function edSameItem(p, q){ return p.kind===q.kind && p.obj===q.obj; }
// everything selected moved by the same time (the picture by whole frames)
function edMultiMoveTo(d, x){
  const D=ED.data, rows=['picture','source'].filter(r=>d.idx[r].length);
  const spans={}; for(const r of rows) spans[r]=d.idx[r].map(i=>edSpan(r,i));
  const all=rows.flatMap(r=>spans[r]);
  const s0=Math.min(...all.map(s=>s[0])), s1=Math.max(...all.map(s=>s[1]));
  const clamp=v=>Math.max(-s0, Math.min(D.duration-s1, v));
  let dt=clamp(edSnapMove(clamp(edT(x)-edT(d.x)), all, null, null, d.idx));
  dt = rows.includes('picture') ? Math.round(dt*D.fps)/D.fps : Math.round(dt*ED_SR)/ED_SR;
  dt=clamp(dt);
  const list=[];
  for(const r of rows){
    const objs=edObjs(r, d.idx[r]);
    for(const i of d.idx[r]) list.push(r==='picture' ? {kind:'segment', obj:ED.model.segments[i]} : {kind:'clip', obj:ED.groups[i].frags[0]});
    edShiftItems(r, d.idx[r], dt);
    for(const [a,b] of spans[r]) edOverwrite(r, objs, a+dt, b+dt);
  }
  ED.msel=list; ED.sel=list[list.length-1];
  d.label=edDeltaText(rows.includes('picture')?'picture':'source', dt);
}
function edMultiRemove(ripple){
  const list=edSelList(), idx=edSelIdx(list);
  const locked=['picture','source'].filter(r=>idx[r].length && edLocked(r));
  if(locked.length){ toast(T('The track is locked.')); return; }
  edDo(()=>{
    for(const row of ['picture','source']){
      // from the last to the first: what comes later moves back first, the earlier ones keep their place
      const items=list.filter(it=>(it.kind==='segment')===(row==='picture'));
      const at=it=>{ const i=row==='picture'?ED.model.segments.indexOf(it.obj):edGroupIndex(it.obj); return edSpan(row,i); };
      items.sort((p,q)=>at(q)[0]-at(p)[0]);
      for(const it of items){
        const r=at(it);
        if(ripple){
          const later=edItemsFrom(row, r[1]).filter(j=>edSpan(row,j)[0]>=r[0]+0.5/ED.data.fps);
          edShiftItems(row, later, -(r[1]-r[0]));
          if(row==='source'){ const d=r[1]-r[0]; edBlankRemove(r[0], r[1]); ED.model.blanks=ED.model.blanks.map(([a,b])=>a>=r[1]-1e-6?[a-d,b-d]:[a,b]); }
        }
        if(row==='picture') ED.model.segments.splice(ED.model.segments.indexOf(it.obj),1);
        else{ for(const x of edGroup(it.obj).frags) ED.model.audio.splice(ED.model.audio.indexOf(x),1); if(!ripple) edBlankAdd(r[0], r[1]); }
        edDerive();
      }
      if(ripple) edClampFilm(row);
    }
    ED.sel=null; ED.msel=[];
  });
}
function edGaps(items){
  const D=ED.data, out=[], half=0.5/D.fps; let pos=0;
  for(const [a,b] of [...items].sort((x,y)=>x[0]-y[0])){ if(a-pos>half) out.push([pos,a]); pos=Math.max(pos,b); }
  if(D.duration-pos>half) out.push([pos,D.duration]);
  return out;
}
function edSelIndex(){
  const s=ED.sel; if(!s || !ED.model) return -1;
  return s.kind==='segment' ? ED.model.segments.indexOf(s.obj) : s.kind==='clip' ? edGroupIndex(s.obj) : -1;
}
function edGroupIndex(frag){ return ED.groups ? ED.groups.findIndex(G=>G.frags.includes(frag)) : -1; }
function edGroup(frag){ return ED.groups[edGroupIndex(frag)];
}
function edSnapshot(){ return JSON.stringify(ED.model); }

// --- dragging the edges of segments and clips
function edEdgeAt(x, y){
  const rows=edRows(), D=ED.data; if(!D || x<ED_LABEL) return null;
  let track=null;
  if(y>=rows.picture.y && y<rows.picture.y+rows.picture.h) track='picture';
  else if(y>=rows.source.y && y<rows.source.y+rows.source.h) track='source';
  if(!track) return null;
  const items = track==='picture' ? D.segments : D.audio;
  const objOf=(i,side)=> track==='picture' ? ED.model.segments[i] : ED.groups[i].frags[side==='start'?0:ED.groups[i].frags.length-1];
  let best=null;
  items.forEach(([a,b],i)=>{
    for(const [t,side] of [[a,'start'],[b,'end']]){
      const d=Math.abs(edX(t)-x);
      if(d>5) continue;
      // two items that touch: the one on the side of the mouse
      const pref = (side==='end' && x<edX(t)) || (side==='start' && x>edX(t)) ? -0.1 : 0;
      if(!best || d+pref<best.d) best={d:d+pref, track:track==='picture'?'picture':'audio', obj:objOf(i,side), side, t};
    }
  });
  return best;
}
function edSnap(t, edge){
  const D=ED.data, near=8;
  if(!ED.snap) return Math.round(t*D.fps)/D.fps;
  const cands=[ED.pos];
  D.segments.forEach(([a,b],i)=>{ if(ED.model.segments[i]!==edge.obj){ cands.push(a,b); } });
  D.audio.forEach(([a,b],i)=>{ if(!ED.groups[i].frags.includes(edge.obj)){ cands.push(a,b); } });
  let best=null;
  for(const c of cands){ const d=Math.abs(edX(c)-edX(t)); if(d<=near && (!best || d<best.d)) best={d,c}; }
  return best ? best.c : Math.round(t*D.fps)/D.fps;
}
function edMoveEdge(edge, t){
  // an edge shared with the next or previous item (they touch) moves both: the cut changes place
  const D=ED.data, fps=D.fps, R=D.raw, M=ED.model;
  let near;
  if(edge.track==='picture'){ const j=M.segments.indexOf(edge.obj); near=[M.segments[j-1], M.segments[j], M.segments[j+1]].filter(Boolean); }
  else{ const j=edGroupIndex(edge.obj); near=[ED.groups[j-1], ED.groups[j], ED.groups[j+1]].filter(Boolean).flatMap(G=>G.frags); }
  const was=near.map(x=>JSON.stringify(x));
  edMoveEdgeOnly(edge, t);
  near.forEach((x,k)=>{ if(M.audio.includes(x) || M.segments.includes(x)){ if(JSON.stringify(x)!==was[k]) x.edited=true; } });   // only what really changed counts as edited
  edDerive();
  const k = edge.track==='picture' ? M.segments.indexOf(edge.obj) : edGroupIndex(edge.obj);
  const items = edge.track==='picture' ? D.segments : D.audio;
  edge.t = items[k][edge.side==='start'?0:1];
  edDraw();
}
function edMoveEdgeOnly(edge, t, rollOk=true){
  const D=ED.data, fps=D.fps, R=D.raw, M=ED.model;
  if(edge.track==='picture'){
    const s=edge.obj, i=M.segments.indexOf(s), prev=M.segments[i-1], next=M.segments[i+1];
    const r=R.ratio, aOf=(seg,n)=>Math.round((n - seg.offset_frames)/r);
    if(edge.side==='start'){
      const roll = rollOk && prev && edN(prev,prev.a1)+1===edN(s,s.a0);
      let a=aOf(s, Math.round(t*fps));
      const lo = roll ? edN(prev,prev.a0) : (prev? edN(prev,prev.a1) : -1);
      while(edN(s,a)<=lo) a++;
      a=Math.max(0, Math.min(s.a1, a));
      s.a0=a;
      if(roll){ let b=aOf(prev, edN(s,a)-1); while(edN(prev,b)>=edN(s,a)) b--; prev.a1=Math.max(prev.a0, b); }
    }else{
      const roll = rollOk && next && edN(s,s.a1)+1===edN(next,next.a0);
      let a=aOf(s, Math.round(t*fps)-1);
      const hi = roll ? edN(next,next.a1) : (next? edN(next,next.a0) : R.target_frames);
      while(edN(s,a)>=hi) a--;
      a=Math.min(R.source_frames-1, Math.max(s.a0, a));
      s.a1=a;
      if(roll){ let b=aOf(next, edN(s,a)+1); while(edN(next,b)<=edN(s,a)) b++; next.a0=Math.min(next.a1, b); }
    }
  }else{
    // on whole clips (pieces in a row with the same offset): what the new edge leaves out of a clip goes away
    const gi=edGroupIndex(edge.obj), G=ED.groups[gi], P=ED.groups[gi-1], N=ED.groups[gi+1], f=1/fps;
    const first=X=>X.frags[0], last=X=>X.frags[X.frags.length-1];
    const setStart=(X,v)=>{ const cut=first(X).cut;
      for(const x of [...X.frags]) if(x.end<=v+1e-9 && x!==last(X)) M.audio.splice(M.audio.indexOf(x),1);
      const y=X.frags.find(x=>M.audio.includes(x) && x.end>v+1e-9) || last(X); y.start=v; if(cut) y.cut=true; return y; };
    const setEnd=(X,v)=>{ for(const x of [...X.frags]) if(x.start>=v-1e-9 && x!==first(X)) M.audio.splice(M.audio.indexOf(x),1);
      const y=[...X.frags].reverse().find(x=>M.audio.includes(x) && x.start<v-1e-9) || first(X); y.end=v; return y; };
    if(edge.side==='start'){
      const roll = rollOk && P && Math.abs(last(P).end-first(G).start)<1e-6;
      const v=Math.max(roll ? first(P).start+f : (P?last(P).end:0), Math.min(last(G).end-f, t));
      edge.obj=setStart(G, v);
      if(roll) setEnd(P, v);
    }else{
      const roll = rollOk && N && Math.abs(first(N).start-last(G).end)<1e-6;
      const v=Math.min(roll ? last(N).end-f : (N?first(N).start:D.duration), Math.max(first(G).start+f, t));
      edge.obj=setEnd(G, v);
      if(roll) setStart(N, v);
    }
  }
}

// --- the changes: undo, redo, and what follows each one
function edDo(fn){
  const before=edSnapshot();
  const msg=fn();
  if(typeof msg==='string'){ toast(msg, 4000); return; }
  if(edSnapshot()===before) return;
  ED.undo.push(before); ED.redo=[];
  edChanged();
}
function edChanged(){
  edDerive(); ED.dirty=edSnapshot()!==ED.saved; ED.tools=''; edDraw(); edButtons(); edSendModel(); edMeasure();
}
function edUndo(){
  if(!ED.undo.length) return;
  ED.redo.push(edSnapshot()); ED.model=JSON.parse(ED.undo.pop()); ED.sel=null; ED.msel=[]; edChangedNoSel();
}
function edRedo(){
  if(!ED.redo.length) return;
  ED.undo.push(edSnapshot()); ED.model=JSON.parse(ED.redo.pop()); ED.sel=null; ED.msel=[]; edChangedNoSel();
}
function edChangedNoSel(){ edDerive(); ED.dirty=edSnapshot()!==ED.saved; ED.tools=''; edDraw(); edButtons(); edSendModel(); }
let ED_MODEL_TIMER=null;
function edSendModel(){   // the viewer plays the changes before they are saved
  clearTimeout(ED_MODEL_TIMER);
  ED_MODEL_TIMER=setTimeout(()=>{ if(ED.on && ED.model) edCmd({cmd:'model', segments:ED.model.segments, audio:ED.model.audio, gap_gains:ED.model.gap_gains, blanks:ED.model.blanks}); }, 350);
}
function edButtons(){
  const has=!!ED.model;
  $('ed-save').disabled=!(has && ED.dirty);
  $('ed-undo').disabled=!ED.undo.length; $('ed-redo').disabled=!ED.redo.length;
  $('ed-dirty').hidden=!ED.dirty;
}

// --- markers: a flag on the ruler and a line over the tracks; drag the flag to move it, double click to name it
function edMarkers(g, rows, W){
  const M=ED.model; if(!M) return;
  M.markers.forEach(m=>{
    if(m.t<ED.a || m.t>ED.b) return;
    const x=Math.round(edX(m.t))+0.5, col=m.color||ED_MARKER_COLORS[0], sel=ED.sel && ED.sel.obj===m;
    g.save(); g.strokeStyle=col; g.globalAlpha=sel?0.95:0.6; g.setLineDash([4,3]); g.lineWidth=sel?2:1;
    g.beginPath(); g.moveTo(x, ED_RULER); g.lineTo(x, rows.height-ED_GAP); g.stroke(); g.restore();
    g.fillStyle=col; g.beginPath(); g.moveTo(x-6, 1); g.lineTo(x+6, 1); g.lineTo(x+6, 9); g.lineTo(x, ED_RULER-2); g.lineTo(x-6, 9); g.closePath(); g.fill();
    if(sel){ g.strokeStyle='#fff'; g.lineWidth=1.5; g.stroke(); }
    if(m.text){ const w=g.measureText(m.text).width; g.fillStyle='rgba(20,22,26,.85)'; g.fillRect(x+8, 1, w+8, 15); g.fillStyle=col; g.fillText(m.text, x+12, 9); }
  });
}
function edMarkerAt(x, y){
  if(!ED.model || y>ED_RULER+2 || x<ED_LABEL-6) return null;
  let best=null;
  for(const m of ED.model.markers){ const d=Math.abs(edX(m.t)-x); if(d<=7 && (!best || d<best.d)) best={d,m}; }
  return best && best.m;
}
function edAddMarker(){
  const t=edFrame(ED.pos), f=0.5/ED.data.fps;
  const cl=edClipUnder(ED.sel, t);
  if(cl){   // a clip selected and the playhead inside it: a marker of the clip (it goes with what is seen or heard)
    let m=(cl.obj.markers||[]).find(x=>Math.abs(edClipMarkerT(cl.row, cl.obj, x)-t)<f);
    if(!m) edDo(()=>{ m=cl.row==='picture' ? {a:Math.round((Math.round(t*ED.data.fps)-cl.obj.offset_frames)/ED.data.raw.ratio)} : {s:Math.round((t-cl.obj.A)*1e6)/1e6};
      Object.assign(m, {text:'', color:ED_MARKER_COLORS[0]}); (cl.obj.markers=cl.obj.markers||[]).push(m); });
    ED.sel={kind:'marker', obj:m, clip:cl}; ED.tools=''; edDraw(); return;
  }
  let m=ED.model.markers.find(x=>Math.abs(x.t-t)<f);
  if(!m) edDo(()=>{ m={t, text:'', color:ED_MARKER_COLORS[0]}; ED.model.markers.push(m); });
  ED.sel={kind:'marker', obj:m}; ED.tools=''; edDraw();
}
function edGoMarker(dir){
  const f=0.5/ED.data.fps, list=edAllMarkers();
  const m = dir>0 ? list.find(x=>x.t>ED.pos+f) : [...list].reverse().find(x=>x.t<ED.pos-f);
  if(m){ ED.sel=m.sel; edSeek(m.t); }
}
// --- markers of the clips: on a picture segment at a source frame (a), on an audio piece at a time of its
// source audio (s = t - A); they stay with what is seen or heard there when the clip is moved or slipped
function edClipMarkerT(row, obj, m){ return row==='picture' ? edN(obj, m.a)/ED.data.fps : m.s + obj.A; }
function edMarkerT(sel){ return sel.clip ? edClipMarkerT(sel.clip.row, sel.clip.obj, sel.obj) : sel.obj.t; }
function edClipUnder(sel, t){   // the piece of the selected clip under time t (where a marker of it goes)
  if(!sel || !ED.model) return null;
  const f=0.5/ED.data.fps;
  if(sel.kind==='segment'){ const s=sel.obj; return t>=edN(s,s.a0)/ED.data.fps-f && t<(edN(s,s.a1)+1)/ED.data.fps ? {row:'picture', obj:s} : null; }
  if(sel.kind==='clip'){ const G=edGroup(sel.obj); const x=G && G.frags.find(x=>t>=x.start-f && t<x.end); return x ? {row:'source', obj:x} : null; }
  return null;
}
function edClipMarks(){   // every clip marker that can be seen (inside its clip): {t, m, row, obj}
  const out=[], D=ED.data; if(!ED.model) return out;
  for(const s of ED.model.segments) for(const m of s.markers||[]){ if(m.a>=s.a0 && m.a<=s.a1) out.push({t:edClipMarkerT('picture', s, m), m, row:'picture', obj:s}); }
  for(const x of ED.model.audio) for(const m of x.markers||[]){ const t=edClipMarkerT('source', x, m); if(t>=x.start-1e-9 && t<x.end) out.push({t, m, row:'source', obj:x}); }
  return out;
}
function edAllMarkers(){
  return [...ED.model.markers.map(m=>({t:m.t, sel:{kind:'marker', obj:m}})),
          ...edClipMarks().map(c=>({t:c.t, sel:{kind:'marker', obj:c.m, clip:{row:c.row, obj:c.obj}}}))].sort((a,b)=>a.t-b.t);
}
function edDrawClipMarks(g, rows){
  for(const c of edClipMarks()){
    if(c.t<ED.a || c.t>ED.b) continue;
    const r=rows[c.row], x=Math.round(edX(c.t))+0.5, col=c.m.color||ED_MARKER_COLORS[0], sel=ED.sel && ED.sel.obj===c.m;
    g.save(); g.strokeStyle=col; g.globalAlpha=sel?0.9:0.5; g.lineWidth=1; g.beginPath(); g.moveTo(x, r.y+ED_STRIP+2); g.lineTo(x, r.y+r.h-2); g.stroke(); g.restore();
    const y=r.y+2.5; g.fillStyle=col; g.beginPath(); g.moveTo(x-5, y); g.lineTo(x+5, y); g.lineTo(x+5, y+7); g.lineTo(x, y+11); g.lineTo(x-5, y+7); g.closePath(); g.fill();
    if(sel){ g.strokeStyle='#fff'; g.lineWidth=1.5; g.stroke(); }
    if(c.m.text){ const w=g.measureText(c.m.text).width; if(edX(c.t)+10+w<edCanvas().clientWidth-10){ g.fillStyle='rgba(20,22,26,.85)'; g.fillRect(x+7, y, w+8, 12); g.fillStyle=col; g.font='10px "Segoe UI", system-ui, sans-serif'; g.fillText(c.m.text, x+11, y+6.5); } }
  }
}
function edClipMarkerAt(x, y){
  const rows=edRows(); let best=null;
  for(const c of edClipMarks()){
    const r=rows[c.row]; if(y<r.y || y>r.y+ED_STRIP+4) continue;
    const d=Math.abs(edX(c.t)-x); if(d<=6 && (!best || d<best.d)) best={d, ...c};
  }
  return best;
}
function edMoveClipMarker(c, t){
  const D=ED.data, o=c.obj;
  if(c.row==='picture'){ const a=Math.round((Math.round(t*D.fps)-o.offset_frames)/D.raw.ratio); c.m.a=Math.max(o.a0, Math.min(o.a1, a)); }
  else c.m.s=Math.round((Math.max(o.start, Math.min(o.end-1/D.fps, t))-o.A)*1e6)/1e6;
}
// when a clip is split, each half keeps the markers that fall in it
function edSplitMarks(left, right, row){
  if(!left.markers) return;
  const all=left.markers;
  if(row==='picture'){ left.markers=all.filter(m=>m.a<=left.a1); right.markers=JSON.parse(JSON.stringify(all.filter(m=>m.a>=right.a0))); }
  else{ left.markers=all.filter(m=>m.s+left.A<right.start); right.markers=JSON.parse(JSON.stringify(all.filter(m=>m.s+right.A>=right.start))); }
}
// --- the cut tool (C): a click on a segment or a clip cuts it there; V goes back to the normal tool
function edCutTarget(x, y){
  const it=edItemAt(x, y); if(!it || (it.kind!=='segment' && it.kind!=='clip')) return null;
  return {kind:it.kind, obj:it.obj, t:edSnap(edT(x), {obj:it.obj})};
}
function edSetTool(tool){
  ED.tool=tool; ED.cutAt=null; ED.edge=null;
  document.querySelectorAll('#ed-tool button').forEach(b=>b.classList.toggle('sel', b.dataset.tool===tool));
  edCursor();   // at once, where the mouse already is (without waiting for it to move)
  edDraw();
}
function edInside(x, y){ const c=edCanvas(); return x>=ED_LABEL && x<=c.clientWidth-8 && y>=0 && y<=c.clientHeight; }
// the cursor and what the tool would do at the mouse: the edge to drag, or where the cut tool would cut
function edCursor(){
  const c=edCanvas(), m=ED.mouse;
  if(!m || !ED.data){ c.style.cursor='default'; return; }
  const inside=edInside(m.x, m.y);
  const tracks=inside && m.y>=edRows().picture.y, row=edRowAt(m.y);
  ED.edge = tracks && (ED.tool==='select' || ED.tool==='ripple') ? edEdgeAt(m.x, m.y) : null;
  ED.trackSel = tracks && ED.tool==='track' && row && !edLocked(row) ? {row, idx:edItemsFrom(row, edT(m.x))} : null;
  if(ED.edge && edLocked(ED.edge.track==='picture'?'picture':'source')) ED.edge=null;
  ED.cutAt = tracks && ED.tool==='cut' ? edCutTarget(m.x, m.y) : null;
  if(ED.cutAt && edLocked(ED.cutAt.kind==='segment'?'picture':'source')) ED.cutAt=null;
  ED.hoverClip = tracks && row==='source' && ED.tool==='select' ? (()=>{ const t=edT(m.x); return ED.data.audio.findIndex(([a,b])=>a<=t && t<b); })() : -1;
  const fh = ED.tool==='select' && tracks && edFadeHandleAt(m.x, m.y);
  if(fh) ED.edge=null;
  ED.xfHover = ED.tool==='select' && tracks && !ED.edge && !fh ? edXfadeAt(m.x, m.y) : null;
  const hd=edHeaderAt(m.x, m.y);
  c.style.cursor = hd && hd.what ? 'pointer' : edMarkerAt(m.x, m.y) ? 'pointer' : fh || ED.xfHover ? 'ew-resize' : ED.tool==='select' && tracks && edClipMarkerAt(m.x, m.y) ? 'pointer' : !tracks ? 'default'
    : ED.edge ? (ED.tool==='ripple' ? ED_RIPPLE_CURSOR : ED_TRIM_CURSOR) : ED.tool==='cut' ? ED_CUT_CURSOR : ED.tool==='hand' ? (ED.drag?'grabbing':'grab')
    : ED.tool==='zoom' ? 'zoom-in' : ED.tool==='track' ? (ED.trackSel && ED.trackSel.idx.length ? ED_TRACK_CURSOR : 'default')
    : ED.tool==='slip' && row && edItemAt(m.x, m.y) ? ED_SLIP_CURSOR : 'default';
}
// next or previous item of the same track (Tab / Shift+Tab)
function edNextItem(dir){
  const D=ED.data, s=ED.sel;
  const track = s && (s.kind==='clip' || s.track==='audio') ? 'audio' : 'picture';
  const items = track==='picture' ? D.segments : D.audio;
  if(!items.length) return;
  const ref = s ? (edSelRange()||[ED.pos,ED.pos]) : [ED.pos,ED.pos];
  let i = dir>0 ? items.findIndex(([a])=>a>ref[0]+1e-6) : items.map(x=>x[0]).reduce((k,a,j)=>a<ref[0]-1e-6?j:k,-1);
  if(i<0) return;
  ED.sel = track==='picture' ? {kind:'segment', obj:ED.model.segments[i]} : {kind:'clip', obj:ED.groups[i].frags[0]};
  const [a,b]=items[i]; if(a<ED.a || a>ED.b) { const span=ED.b-ED.a; ED.a=edViewA(a-span*0.1, span); ED.b=ED.a+span; }
  edSeek(a); edMeasure();
}
// --- J/K/L, in and out points, ripple trim and ripple delete (as in Premiere)
function edStep(k){ edStopRev(); const f=1/ED.data.fps; ED.pos=Math.max(0, Math.min(ED.data.duration-f, ED.pos+k*f)); edDraw(); edTimes(); edCmd({cmd:'step', k}); }
function edStopRev(){ if(ED.rev){ clearInterval(ED.rev); ED.rev=null; } }
function edStartRev(){   // backwards at normal speed, without sound: the picture every 100 ms
  if(ED.rev) return;
  ED.loop=0; edCmd({cmd:'pause'});
  let last=performance.now();
  ED.rev=setInterval(()=>{
    if(!ED.on || !ED.data){ edStopRev(); return; }
    const now=performance.now(), t=edFrame(Math.max(0, ED.pos-(now-last)/1000)); last=now;
    ED.pos=t; edKeepInView(); edDraw(); edTimes(); edCmd({cmd:'seek', t});
    if(t<=0) edStopRev();
  }, 100);
}
function edSetInOut(side){
  const t=edFrame(ED.pos);
  if(side==='in'){ ED.inP=t; if(ED.outP!=null && ED.outP<=t) ED.outP=null; }
  else{ ED.outP=t+1/ED.data.fps; if(ED.inP!=null && ED.inP>=ED.outP) ED.inP=null; }
  edDraw();
}
function edInOutRange(){ if(ED.inP==null && ED.outP==null) return null; return [ED.inP??0, ED.outP??ED.data.duration]; }
function edLoopInOut(){
  const r=edInOutRange(); if(!r){ toast(T('Set an in point (I) and an out point (O) first.')); return; }
  edStopRev(); ED.inP=r[0]; ED.outP=r[1]; ED.loop=Date.now(); edCmd({cmd:'play', t:r[0]});
}
function edInOut(g, rows){   // the range between the in and out points: lighter on the ruler and over the tracks
  const r=edInOutRange(); if(!r) return;
  const x0=edX(r[0]), x1=edX(r[1]);
  g.fillStyle='rgba(255,255,255,.035)'; g.fillRect(x0, ED_RULER, x1-x0, rows.height-ED_RULER);
}
function edInOutTracks(g, rows){
  const r=edInOutRange(); if(!r) return;
  const x0=Math.max(ED_LABEL, edX(r[0])), x1=Math.min(ED_LABEL+edWidth(), edX(r[1]));
  if(x1>x0){ g.fillStyle='rgba(255,255,255,.16)'; g.fillRect(x0, ED_RULER-9, x1-x0, 9); }
  g.strokeStyle='#e8e8e8'; g.lineWidth=1.5;
  const bracket=(t, dir)=>{ if(t<ED.a || t>ED.b) return; const x=Math.round(edX(t))+0.5; g.beginPath(); g.moveTo(x+dir*5, ED_RULER-10); g.lineTo(x, ED_RULER-10); g.lineTo(x, ED_RULER); g.lineTo(x+dir*5, ED_RULER); g.stroke(); };
  if(ED.inP!=null) bracket(ED.inP, 1);
  if(ED.outP!=null) bracket(ED.outP, -1);
}
function edSelRow(){ const k=edSelTrack(); return k==='picture' ? 'picture' : k==='source' ? 'source' : null; }
function edObjAt(row){ return (i,side)=> row==='picture' ? ED.model.segments[i] : (side==='end' ? ED.groups[i].frags[ED.groups[i].frags.length-1] : ED.groups[i].frags[0]); }
// Q / W: the clip under the playhead (on the track of the selection) loses its part before / after the
// playhead, and what comes after it moves to close the gap
function edRippleTrim(side){
  const row=edSelRow(); if(!row){ toast(T('Select a clip or a segment of the track first.')); return; }
  if(edLocked(row)){ toast(T('The track is locked.')); return; }
  const D=ED.data, items=row==='picture'?D.segments:D.audio, t=Math.round(ED.pos*D.fps)/D.fps, f=0.5/D.fps;
  const i=items.findIndex(([a,b])=>a<t-f && t<b-f);
  if(i<0){ toast(T('The playhead is not inside a clip of that track.')); return; }
  const a=items[i][0], objAt=edObjAt(row);
  edDo(()=>{ edRipple(row, i, side, t, objAt); edDerive(); ED.sel={kind:row==='picture'?'segment':'clip', obj:objAt(i,'start')}; });
  if(side==='start') edSeek(a);
}
// Shift+Delete: the selection goes and what comes after it on its track moves back to close the gap
function edRippleDelete(){
  const s=ED.sel; if(!s || !ED.model) return;
  if(edMulti()){ edMultiRemove(true); return; }
  if(s.kind==='marker'){ edOp('remove'); return; }
  const row=edSelRow(), r=edSelRange(); if(!row || !r) return;
  if(edLocked(row)){ toast(T('The track is locked.')); return; }
  const later=edItemsFrom(row, r[1]).filter(j=>edSpan(row,j)[0]>=r[0]+0.5/ED.data.fps);
  edDo(()=>{
    edShiftItems(row, later, -(r[1]-r[0]));
    if(row==='source'){ const d=r[1]-r[0]; edBlankRemove(r[0], r[1]); ED.model.blanks=ED.model.blanks.map(([a,b])=>a>=r[1]-1e-6?[a-d,b-d]:[a,b]); }
    if(s.kind==='segment') ED.model.segments.splice(ED.model.segments.indexOf(s.obj),1);
    else if(s.kind==='clip') for(const x of edGroup(s.obj).frags) ED.model.audio.splice(ED.model.audio.indexOf(x),1);
    ED.sel=null; edDerive(); edClampFilm(row);
  });
}
// the Audio gain window (as in Premiere), for the selected source clips: set, adjust, normalize the highest
// peak of all of them (the same change for all) or each one's peak; the peaks of the original audio, measured
// when the window opens
// shown by the program (a window above the viewer, which a page cannot cover); this page's own window only
// when the viewer is not there
async function edGainDialog(){
  const D=ED.data; if(!D || !ED.model) return;
  if(edLocked('source')){ toast(T('The track is locked.')); return; }
  const clips=edSelList().filter(q=>q.kind==='clip'); if(!clips.length) return;
  const groups=clips.map(q=>edGroup(q.obj)), gains=groups.map(G=>+(G.frags[0].gain_db||0));
  const w=ED.wave.source, k=w ? D.audio_speed/(w.speed||D.audio_speed) : 1, ranges=[], owner=[];
  groups.forEach((G,i)=>{ for(const x of G.frags){ ranges.push([(x.start-x.A)*k, (x.end-x.A)*k]); owner.push(i); } });
  let st={open:false}; try{ st=await (await fetch('/api/editor')).json(); }catch(e){}
  if(!st.open){ edGainDialogPage(); return; }
  const id=Date.now()+'-'+Math.random().toString(36).slice(2,7);
  ED.gainReq={id, groups};
  const text={title:T('Audio gain'), set:T('Set gain to:'), adjust:T('Adjust gain by:'), max:T('Normalize max peak to:'), all:T('Normalize all peaks to:'),
    peak:T('Peak amplitude:'), calc:T('Calculating…'), ok:T('OK'), cancel:T('Cancel'), silence:T('silence'), nopeak:T('could not be measured'), comma:LANG==='es'};
  edCmd({cmd:'gaindlg', id, gains, ranges, owner, source:V.source||D.source_path, target:V.target||D.target_path||'', text});
}
// what the program's window decided (read with the viewer's state)
function edGainResult(r){
  const q=ED.gainReq; if(!r || !q || r.id!==q.id) return;
  ED.gainReq=null;
  if(r.cancel || !r.gains) return;
  if(!q.groups.every(G=>G.frags.every(x=>ED.model.audio.includes(x)))){ toast(T('The clips changed meanwhile: nothing was done.')); return; }
  edDo(()=>{ q.groups.forEach((G,i)=>{ const v=r.gains[i]; for(const x of G.frags){ if(v) x.gain_db=v; else delete x.gain_db; x.edited=true; } }); });
  if(r.clamped) toast(T('Some clips needed more than ±20 dB: they were left at the limit.'), 5000);
  ED.tools=''; edInfo(); edDraw();
}
function edGainDialogPage(){
  const D=ED.data; if(!D || !ED.model) return;
  if(edLocked('source')){ toast(T('The track is locked.')); return; }
  const clips=edSelList().filter(q=>q.kind==='clip'); if(!clips.length) return;
  const old=$('ed-gaindlg'); if(old) old.remove();
  const groups=clips.map(q=>edGroup(q.obj)), gains=groups.map(G=>+(G.frags[0].gain_db||0));
  const w=ED.wave.source, k=w ? D.audio_speed/(w.speed||D.audio_speed) : 1;
  const ranges=[], owner=[];
  groups.forEach((G,i)=>{ for(const x of G.frags){ ranges.push([(x.start-x.A)*k, (x.end-x.A)*k]); owner.push(i); } });
  const el=document.createElement('div'); el.id='ed-gaindlg';
  el.style.cssText='position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;font:13px "Segoe UI",system-ui,sans-serif;color:#ddd';
  const row=(v, label, val)=>`<label style="display:flex;align-items:center;gap:10px;margin:10px 0;cursor:pointer"><input type="radio" name="gm" value="${v}"${v==='adjust'?' checked':''}><span style="flex:1">${esc(T(label))}</span><input type="number" step="0.1" data-v="${v}" value="${val}" style="width:64px;background:#111;color:#fff;border:1px solid #555;border-radius:4px;padding:3px 6px"><span>dB</span></label>`;
  const same=gains.every(g=>g===gains[0]);
  el.innerHTML=`<div style="background:#232323;border:1px solid #444;border-radius:8px;min-width:380px;box-shadow:0 10px 40px rgba(0,0,0,.6)">
    <div style="display:flex;align-items:center;padding:12px 16px;border-bottom:1px solid #383838;font-size:15px"><span style="flex:1">${esc(T('Audio gain'))}</span><button data-x="cancel" style="background:none;border:0;color:#bbb;font-size:18px;cursor:pointer">✕</button></div>
    <div style="padding:8px 20px 4px">
      ${row('set','Set gain to:', same?gains[0]:0)}${row('adjust','Adjust gain by:', 0)}${row('max','Normalize max peak to:', 0)}${row('all','Normalize all peaks to:', 0)}
      <div style="margin:14px 0 6px;color:#aaa">${esc(T('Peak amplitude:'))} <span id="ed-gd-peak">${esc(T('Calculating…'))}</span></div>
      <div id="ed-gd-note" style="color:#e0b050;min-height:16px;font-size:12px"></div>
    </div>
    <div style="display:flex;justify-content:flex-end;gap:10px;padding:10px 16px 16px">
      <button data-x="ok" style="background:#2d8ceb;color:#fff;border:0;border-radius:16px;padding:6px 20px;cursor:pointer">${esc(T('OK'))}</button>
      <button data-x="cancel" style="background:none;color:#ddd;border:1px solid #666;border-radius:16px;padding:6px 18px;cursor:pointer">${esc(T('Cancel'))}</button></div></div>`;
  document.body.appendChild(el);
  let peaks=null;   // the peak of each clip with its gain (dBFS; null: silence)
  const radios=[...el.querySelectorAll('input[name=gm]')];
  const mode=()=>radios.find(r=>r.checked).value, val=m=>parseFloat(String(el.querySelector(`input[data-v=${m}]`).value).replace(',','.'));
  const refresh=()=>{ for(const r of radios) if(r.value==='max' || r.value==='all'){ r.disabled=!peaks; el.querySelector(`input[data-v=${r.value}]`).disabled=!peaks; } };
  refresh();
  for(const inp of el.querySelectorAll('input[data-v]')) inp.addEventListener('focus', ()=>{ const r=radios.find(q=>q.value===inp.dataset.v); if(!r.disabled) r.checked=true; inp.select(); });
  const close=()=>{ el.remove(); document.removeEventListener('keydown', keys, true); };
  const apply=()=>{
    const m=mode(), v=val(m); if(isNaN(v)) return;
    let want;
    if(m==='set') want=gains.map(()=>v);
    else if(m==='adjust') want=gains.map(g=>g+v);
    else if(!peaks) return;
    else if(m==='max'){ const top=Math.max(...peaks.filter(p=>p!=null)); want=gains.map(g=>g+(v-top)); }
    else want=gains.map((g,i)=>peaks[i]==null ? g : g+(v-peaks[i]));
    const out=want.map(g=>Math.round(Math.max(-20, Math.min(20, g))*10)/10);
    const clamped=want.some((g,i)=>Math.abs(g-out[i])>0.05);
    edDo(()=>{ groups.forEach((G,i)=>{ for(const x of G.frags){ if(out[i]) x.gain_db=out[i]; else delete x.gain_db; x.edited=true; } }); });
    if(clamped) toast(T('Some clips needed more than ±20 dB: they were left at the limit.'), 5000);
    ED.tools=''; edInfo(); edDraw(); close();
  };
  const keys=e=>{ if(e.key==='Escape'){ close(); e.preventDefault(); e.stopImmediatePropagation(); } else if(e.key==='Enter'){ apply(); e.preventDefault(); e.stopImmediatePropagation(); } else e.stopImmediatePropagation(); };
  document.addEventListener('keydown', keys, true);
  el.addEventListener('click', e=>{ const b=e.target.closest('button[data-x]'); if(b){ if(b.dataset.x==='ok') apply(); else close(); } else if(e.target===el) close(); });
  setTimeout(()=>{ const i=el.querySelector('input[data-v=adjust]'); i.focus(); i.select(); }, 0);
  fetch('/api/clip_peaks', {method:'POST', body:JSON.stringify({path:V.source||D.source_path, target:V.target||D.target_path||'', ranges})})
    .then(r=>r.json()).then(j=>{
      if(!document.body.contains(el)) return;
      const per=groups.map(()=>null);
      (j.peaks||[]).forEach((p,n)=>{ if(p!=null){ const i=owner[n]; per[i]=per[i]==null ? p : Math.max(per[i], p); } });
      peaks=per.map((p,i)=>p==null ? null : Math.round((p+gains[i])*10)/10);
      const vals=peaks.filter(p=>p!=null);
      $('ed-gd-peak').textContent = vals.length ? `${Math.max(...vals).toFixed(1).replace('.',',')} dB` : T('silence');
      if(!vals.length) peaks=null;
      refresh();
    }).catch(()=>{ const p=$('ed-gd-peak'); if(p) p.textContent=T('could not be measured'); });
}
function edFocusGain(){ const el=$('ed-gain'); if(el){ el.focus(); el.select(); } }

// --- the menu of the right button
function edCloseMenu(){ const m=$('ed-ctx'); if(m) m.remove(); }
function edMenu(ev){
  const D=ED.data; if(!D || !ED.model) return;
  const c=$('ed-canvas'), rect=c.getBoundingClientRect(), x=ev.clientX-rect.left, y=ev.clientY-rect.top;
  if(x<ED_LABEL) return;
  ev.preventDefault(); edCloseMenu();
  const t=edFrame(edT(x)), items=[], sep=()=>items.push(null);
  const add=(label, key, fn, ok=true)=>items.push({label:T(label), key, fn, ok});
  const mk=edMarkerAt(x, y);
  if(y<=ED_RULER+2 || mk){
    if(mk){ ED.sel={kind:'marker', obj:mk}; add('Delete marker', 'Supr', ()=>edOp('remove')); sep(); }
    add('Add marker', 'M', ()=>{ ED.sel=null; edSeek(t); edAddMarker(); });
    sep();
    add('Mark in', 'I', ()=>{ ED.pos=t; edSetInOut('in'); });
    add('Mark out', 'O', ()=>{ ED.pos=t; edSetInOut('out'); });
    add('Clear in and out', 'Ctrl+Mayús+X', ()=>{ ED.inP=ED.outP=null; ED.loop=0; edDraw(); }, edInOutRange()!=null);
    add('Play from in to out (loop)', 'Ctrl+Mayús+Espacio', edLoopInOut, edInOutRange()!=null);
  }else{
    const it=edItemAt(x, y); if(!it) return;
    ED.sel=it; ED.tools=''; edDraw(); edMeasure();
    const row=edSelRow(), locked=edLocked(row), r=edSelRange(), inside=r && ED.pos>r[0]+0.5/D.fps && ED.pos<r[1]-0.5/D.fps;
    if(edMulti()){   // the item is one of several selected: what applies to all of them
      const l=edSelList(), lk=['picture','source'].some(k=>l.some(q=>(q.kind==='segment')===(k==='picture')) && edLocked(k));
      add('Audio gain…', 'G', edGainDialog, l.some(q=>q.kind==='clip') && !edLocked('source'));
      sep();
      add('Delete (silence)', 'Supr', ()=>edOp('remove'), !lk);
      add('Ripple delete', 'Mayús+Supr', edRippleDelete, !lk);
    }else if(it.kind==='clip'){
      const G=edGroup(it.obj), fi=G.frags[0].fade_in, fo=G.frags[G.frags.length-1].fade_out;
      add('Split at the playhead', 'Ctrl+K', ()=>edOp('split'), inside && !locked);
      add('Add clip marker', 'M', edAddMarker, inside);
      sep();
      add(fi?'Remove fade in':'Fade in', '', ()=>edOp('fadetoggle', 0), !locked);
      add(fo?'Remove fade out':'Fade out', '', ()=>edOp('fadetoggle', 1), !locked);
      add('Remove fades', '', ()=>edDo(()=>{ edSetFade('in', null); edSetFade('out', null); }), (fi!=null || fo!=null) && !locked);
      add('Audio gain…', 'G', edGainDialog, !locked);
      sep();
      const m=ED.match, fit=m && m.obj===it.obj && m.res && m.res.deviation!=null && Math.abs(m.res.deviation)>=0.0005;
      add('Delete (silence)', 'Supr', ()=>edOp('remove'), !locked);
      add('Use the target audio here', '', ()=>edOp('cliptarget'), !locked);
      add('Adjust to the waveform', '', ()=>edOp('fit'), !!fit && !locked);
      add('Zoom to the clip', 'F', edZoomToSelection);
      sep();
      add('Delete and close the gap', 'Mayús+Supr', edRippleDelete, !locked);
    }else if(it.kind==='segment'){
      add('Split at the playhead', 'Ctrl+K', ()=>edOp('split'), inside && !locked);
      add('Add clip marker', 'M', edAddMarker, inside);
      sep();
      add('Source picture one frame earlier', 'Alt+←', ()=>edOp('slip', -1), !locked);
      add('Source picture one frame later', 'Alt+→', ()=>edOp('slip', 1), !locked);
      add('Zoom to the segment', 'F', edZoomToSelection);
      sep();
      add('Delete and close the gap', 'Mayús+Supr', edRippleDelete, !locked);
      add('Delete', 'Supr', ()=>edOp('remove'), !locked);
    }else if(it.kind==='xfade'){
      const b=edXfadeOf(it);
      add('Length…', '', ()=>{ const el=$('ed-xfade'); if(el){ el.focus(); el.select(); } }, !locked);
      add('Hard cut (0 ms)', 'Supr', ()=>edOp('xfset', 0), !locked && !!b && b.ms!==0);
      add(T('Automatic')+` (${b?b.auto:''} ms)`, '', ()=>edOp('xfauto'), !locked && !!b && b.user);
    }else{   // a gap
      if(it.track==='audio' && it.blank){
        add('Use the target audio here', '', ()=>edOp('target'), !locked);
        add('Put the source audio here', '', ()=>edOp('fill'), !locked);
        sep();
      }else if(it.track==='audio'){
        add('Put the source audio here', '', ()=>edOp('fill'), !locked);
        add('Leave in silence', 'Supr', ()=>edOp('remove'), !locked);
        add('Gain…', 'G', edFocusGain, !locked);
        sep();
      }
      add('Close the gap', 'Mayús+Supr', edRippleDelete, !locked);
      add('Zoom to the gap', 'F', edZoomToSelection);
    }
  }
  const menu=document.createElement('div'); menu.id='ed-ctx';
  for(const x of items){
    if(!x){ const d=document.createElement('div'); d.className='sep'; menu.appendChild(d); continue; }
    const d=document.createElement('div'); d.className='it'+(x.ok?'':' off');
    const l=document.createElement('span'); l.textContent=x.label; const k=document.createElement('span'); k.className='k'; k.textContent=x.key||'';
    d.append(l, k);
    if(x.ok) d.addEventListener('mousedown', e=>{ e.preventDefault(); e.stopPropagation(); edCloseMenu(); x.fn(); edDraw(); });
    menu.appendChild(d);
  }
  document.body.appendChild(menu);
  const w=menu.offsetWidth, h=menu.offsetHeight;
  menu.style.left=Math.min(ev.clientX, window.innerWidth-w-4)+'px';
  menu.style.top=Math.max(4, Math.min(ev.clientY, window.innerHeight-h-4))+'px';
}
document.addEventListener('mousedown', e=>{ if(!e.target.closest || !e.target.closest('#ed-ctx')) edCloseMenu(); }, true);
document.addEventListener('keydown', e=>{ if(e.key==='Escape' && $('ed-ctx')){ edCloseMenu(); e.stopImmediatePropagation(); e.preventDefault(); } }, true);
document.addEventListener('keyup', e=>{ if(e.key.toLowerCase()==='k') ED.kHeld=false; });
window.addEventListener('blur', ()=>{ ED.kHeld=false; edCloseMenu(); });
function edZoomToSelection(){
  const r = ED.sel && ED.sel.kind==='marker' ? [edMarkerT(ED.sel)-2, edMarkerT(ED.sel)+2] : ED.sel ? edSelRange() : edInOutRange(); if(!r) return;
  const D=ED.data, pad=Math.max((r[1]-r[0])*0.05, 0.5), span=Math.min(D.duration, Math.max(r[1]-r[0]+2*pad, edWidth()/40/D.fps));
  ED.a=edViewA((r[0]+r[1])/2-span/2, span); ED.b=ED.a+span; edDraw();
}

// splits a segment or an audio clip at time t (on the nearest frame boundary)
function edSplitAt(kind, obj, t0){
  const D=ED.data, fps=D.fps, t=Math.round(t0*fps)/fps, M=ED.model;
  if(kind==='segment'){
    const s=obj, r=D.raw.ratio, n=Math.round(t*fps), a=Math.round((n - s.offset_frames)/r);
    if(!(a>s.a0 && a<=s.a1)) return T('Place the playhead inside the segment to split it.');
    const right=JSON.parse(JSON.stringify(s));
    const inRange=(list,n0,n1)=>(list||[]).filter(v=>v[0]>=n0 && v[0]<=n1);
    s.a1=a-1; right.a0=a; s.edited=right.edited=true;
    edSplitMarks(s, right, 'picture');
    for(const k of ['non_matching_shots','different_length_shots']){
      if(s[k]){ s[k]=inRange(s[k], edN(s,s.a0), edN(s,s.a1)); right[k]=inRange(right[k], edN(right,right.a0), edN(right,right.a1)); }
    }
    M.segments.push(right);
  }else if(kind==='clip'){
    const G=edGroup(obj), a=G.frags[0].start, b=G.frags[G.frags.length-1].end;
    if(!(t>a+0.5/fps && t<b-0.5/fps)) return T('Place the playhead inside the clip to split it.');
    const at=G.frags.find(x=>Math.abs(x.start-t)<0.5/fps);
    if(at){ at.cut=true; at.edited=true; }   // already a piece boundary: the clip is cut there
    else{
      const g=G.frags.find(x=>x.start<t && t<x.end);
      const right={...g, start:t, edited:true, cut:true}; g.end=t; g.edited=true;
      delete right.xfade_in; delete g.xfade_out;
      edSplitMarks(g, right, 'source');
      M.audio.push(right);
    }
  }
}

// --- the operations on the selected segment or clip
const ED_OPS={
  slip(k){   // the picture of the segment k source frames later (+) or earlier (−), in the same place
    return ()=>{ const s=ED.sel.obj, R=ED.data.raw;
      if(s.a0-k<0 || s.a1-k>R.source_frames-1) return T('The source has no more frames there.');
      s.a0-=k; s.a1-=k; s.offset_frames+=k*R.ratio; s.edited=true; };
  },
  shift(sec){   // the audio of the clip (all its pieces) later (+) or earlier (−)
    return ()=>{ for(const g of edGroup(ED.sel.obj).frags){ g.A+=sec; g.edited=true; } };
  },
  split(){
    return edSplitAt(ED.sel.kind, ED.sel.obj, ED.pos);
  },
  remove(){
    if(ED.sel.kind==='marker'){ const list=ED.sel.clip ? ED.sel.clip.obj.markers : ED.model.markers; list.splice(list.indexOf(ED.sel.obj),1); ED.sel=null; return; }
    if(ED.sel.kind==='xfade'){ const fr=edXfadeFrag(ED.sel.i, ED.sel.key); if(fr) fr[ED.sel.key]=0; return; }   // a hard cut
    const M=ED.model, r=edSelRange(), track=ED.sel.kind==='segment'?'picture':'audio';
    if(ED.sel.kind==='gap'){ edBlankAdd(r[0], r[1]); ED.sel={kind:'gap', track, a:r[0], b:r[1], blank:true}; return; }   // the target audio there: silence
    if(ED.sel.kind==='segment') M.segments.splice(M.segments.indexOf(ED.sel.obj),1);
    else{ for(const x of edGroup(ED.sel.obj).frags) M.audio.splice(M.audio.indexOf(x),1); if(r) edBlankAdd(r[0], r[1]); }   // a source clip: silence there
    ED.sel = r ? {kind:'gap', track, a:r[0], b:r[1], blank:track==='audio'} : null;
  },
  cliptarget(){   // the source clip goes and the target audio plays there
    const M=ED.model, r=edSelRange();
    for(const x of edGroup(ED.sel.obj).frags) M.audio.splice(M.audio.indexOf(x),1);
    if(r){ edBlankRemove(r[0], r[1]); ED.sel={kind:'gap', track:'audio', a:r[0], b:r[1], blank:false}; } else ED.sel=null;
  },
  target(){   // a blank range: the target audio again
    const {a,b}=ED.sel; edBlankRemove(a, b); ED.sel={kind:'gap', track:'audio', a, b, blank:false};
  },
  fill(){   // the source audio in a range that had the target audio, at the offset of the nearest clip
    const M=ED.model, {a,b}=ED.sel;
    if(!M.audio.length) return T('There is no source audio clip to take the offset from.');
    const near=M.audio.reduce((p,g)=>{ const d=Math.min(Math.abs(g.end-a), Math.abs(g.start-b)); return !p||d<p.d?{d,g}:p; }, null).g;
    const clip={start:a, end:b, A:near.A, measured:'unverified', method:'added in the editor', confidence:0, visual:false, edited:true};
    M.audio.push(clip); ED.sel={kind:'clip', obj:clip};
  },
  fit(){   // the offset the waveform measurement found
    const m=ED.match; if(!m || m.obj!==ED.sel.obj || !m.res || m.res.deviation==null) return;
    return ()=>{ for(const g of edGroup(ED.sel.obj).frags){ g.A=m.A+m.res.deviation; g.edited=true; } };
  },
};
function edOp(name, ...args){
  if(!ED.sel || !ED.model) return;
  if(edMulti()){   // several items: delete, gain, slip / shift apply to all of them
    const list=edSelList(), idx=edSelIdx(list);
    if(name==='remove'){ edMultiRemove(false); return; }
    if(name==='ripple'){ edMultiRemove(true); return; }
    if(['picture','source'].some(r=>idx[r].length && edLocked(r))){ toast(T('The track is locked.')); return; }
    const clips=list.filter(it=>it.kind==='clip'), segs=list.filter(it=>it.kind==='segment');
    if(name==='gain' || name==='gainset'){ if(!clips.length) return;
      edDo(()=>{ for(const it of clips){ const fr=edGroup(it.obj).frags, now=+(fr[0].gain_db||0);
        let v=name==='gain' ? now+args[0] : args[0]; v=Math.round(Math.max(-20, Math.min(20, v))*10)/10;
        for(const x of fr){ if(v) x.gain_db=v; else delete x.gain_db; x.edited=true; } } }); ED.tools=''; edInfo(); return; }
    if(name==='slip' || name==='shift'){
      edDo(()=>{ const R=ED.data.raw, k=args[0];
        if(name==='slip') for(const it of segs){ const s=it.obj; if(s.a0-k<0 || s.a1-k>R.source_frames-1) continue; s.a0-=k; s.a1-=k; s.offset_frames+=k*R.ratio; s.edited=true; }
        else for(const it of clips) for(const g of edGroup(it.obj).frags){ g.A+=args[0]; g.edited=true; } });
      return; }
    return;
  }
  if(edLocked(edSelTrack())){ toast(T('The track is locked.')); return; }
  if(name==='slip' || name==='shift'){ edDo(ED_OPS[name](...args)); return; }
  if(name==='fit'){ const f=ED_OPS.fit(); if(f) edDo(f); return; }
  if(name==='remove' && ED.sel.kind==='gap' && (ED.sel.track!=='audio' || ED.sel.blank)) return;
  if(name==='xfset' || name==='xfauto'){ if(ED.sel.kind!=='xfade') return;
    const s=ED.sel, b=edXfadeOf(s), fr=edXfadeFrag(s.i, s.key); if(!b || !fr) return;
    edDo(()=>{ if(name==='xfauto') delete fr[s.key]; else fr[s.key]=Math.max(0, Math.min(b.max, Math.round(args[0]))); }); ED.tools=''; edInfo(); return; }
  if(name==='gain' || name==='gainset'){
    const s=ED.sel; if(!(s.kind==='clip' || (s.kind==='gap' && s.track==='audio'))) return;
    const now = s.kind==='clip' ? D_gain() : edGapGain(s);
    edDo(()=>edSetGain(name==='gain' ? now+args[0] : args[0])); ED.tools=''; edInfo(); return;
  }
  if(name==='fade'){ if(ED.sel.kind!=='clip') return; edDo(()=>edSetFade(args[0], args[1])); ED.tools=''; edInfo(); return; }
  if(name==='fadetoggle'){ if(ED.sel.kind!=='clip') return;
    const side=args[0]?'out':'in', G=edGroup(ED.sel.obj), x=side==='in'?G.frags[0]:G.frags[G.frags.length-1];
    edDo(()=>edSetFade(side, x['fade_'+side] ? null : 500)); ED.tools=''; edInfo(); return; }
  if(name==='color'){ const m=ED.sel.obj; edDo(()=>{ m.color=ED_MARKER_COLORS[args[0]]; }); ED.tools=''; edInfo(); return; }
  edDo(()=>{ const before=ED.sel; const r=ED_OPS[name](...args); if(typeof r==='string') ED.sel=before; return r; });
}

// --- the tools of the selection (under the pictures) and the waveform check of an audio clip
function edTools(){
  const s=ED.sel, m=ED.match;
  if(ED.data && ED.model && edMulti()){
    const l=edSelList(), clips=l.filter(it=>it.kind==='clip'), sig2=JSON.stringify(['multi', l.length, clips.map(it=>+(it.obj.gain_db||0)), LANG]);
    if(sig2===ED.tools) return; ED.tools=sig2;
    const b=(op,label,tip)=>`<button data-op="${op}" title="${esc(T(tip||''))}">${esc(label)}</button>`;
    const g0=clips.length && clips.every(it=>+(it.obj.gain_db||0)===+(clips[0].obj.gain_db||0)) ? +(clips[0].obj.gain_db||0) : '';
    $('ed-tools').innerHTML=(clips.length?edGainControls('Gain of the selected clips', g0):'')
      +`<span class="ed-group">${b('remove',T('Delete'),'Removes everything selected (Delete)')}${b('ripple',T('Ripple delete'),'Removes everything selected and closes the gaps (Shift+Delete)')}</span>`
      +`<span class="ed-hint">${esc(T('Shift or Ctrl + click adds or takes out an item. Ctrl+Shift+A: select nothing.'))}</span>`;
    const gi=$('ed-gain');
    if(gi){ gi.addEventListener('change', ()=>{ const v=parseFloat(String(gi.value).replace(',','.')); if(!isNaN(v)) edOp('gainset', v); });
      gi.addEventListener('keydown', e=>{ if(e.key==='Enter' || e.key==='Escape'){ gi.blur(); e.preventDefault(); e.stopPropagation(); } }); }
    return;
  }
  const sig=JSON.stringify([s&&s.kind, s&&s.track, s&&s.a, s&&s.blank, s&&s.kind==='xfade'?[s.i, s.key, (edXfadeOf(s)||{}).ms]:null, edSelIndex(), s&&s.kind==='clip'&&ED.data?[ED.data.audio_fades[edSelIndex()], ED.data.audio_gain[edSelIndex()]]:null, s&&s.kind==='marker'?[ED.model.markers.indexOf(s.obj), edMarkerT(s), s.obj.color, !!s.clip]:null, m&&m.obj===(s&&s.obj)?[m.pending, m.res]:null, LANG]);
  if(sig===ED.tools) return;
  ED.tools=sig;
  const el=$('ed-tools'), b=(op,label,tip)=>`<button data-op="${op}" title="${esc(T(tip||''))}">${esc(label)}</button>`;
  let h='';
  if(s && s.kind==='marker'){
    const m=s.obj;
    h=`<span class="ed-group"><span class="ed-label">${esc(T(s.clip?'Clip marker':'Marker'))} ${tc(edMarkerT(s))}</span><input type="text" id="ed-marker-text" value="${esc(m.text||'')}" placeholder="${esc(T('Text of the marker'))}">`
      +ED_MARKER_COLORS.map(c=>`<button class="ed-swatch${c===(m.color||ED_MARKER_COLORS[0])?' sel':''}" data-op="color:${ED_MARKER_COLORS.indexOf(c)}" style="background:${c}" title="${esc(T('Colour'))}"></button>`).join('')
      +`</span><span class="ed-group">${b('remove',T('Delete'),'Removes the marker (Delete)')}</span>`;
    el.innerHTML=h;
    const inp=$('ed-marker-text');
    inp.addEventListener('input', ()=>{ if(!ED.markerEdit){ ED.undo.push(edSnapshot()); ED.redo=[]; ED.markerEdit=true; } m.text=inp.value; ED.dirty=edSnapshot()!==ED.saved; edButtons(); edDraw(); });
    inp.addEventListener('blur', ()=>{ ED.markerEdit=false; });
    inp.addEventListener('keydown', e=>{ if(e.key==='Enter' || e.key==='Escape'){ inp.blur(); e.preventDefault(); e.stopPropagation(); } });
    return;
  }
  if(!s || !ED.model){ h=`<span class="ed-hint">${esc(T('Click a segment, an audio clip or a gap to edit it; drag their edges to move them.'))}</span>`; }
  else if(s.kind==='segment'){
    h=`<span class="ed-group"><span class="ed-label">${esc(T('Picture offset'))}</span>${b('slip:-1','−1 '+T('fr'),'The source picture one frame earlier (Alt+←)')}${b('slip:1','+1 '+T('fr'),'The source picture one frame later (Alt+→)')}</span>`
      +`<span class="ed-group">${b('split',T('Split'),'Splits the segment at the playhead (Ctrl+K)')}${b('remove',T('Delete'),'Removes the segment: there, no source picture (Delete)')}</span>`;
  }else if(s.kind==='clip'){
    const f=1/ED.data.fps;
    h=`<span class="ed-group"><span class="ed-label">${esc(T('Audio offset'))}</span>${b('shift:'+(-f),'−1 '+T('fr'),'Alt+←')}${b('shift:-0.01','−10 ms')}${b('shift:-0.001','−1 ms')}${b('shift:'+(-1/ED_SR),'−1 '+T('smp'),'One audio sample earlier (1/48000 s)')}${b('shift:'+(1/ED_SR),'+1 '+T('smp'),'One audio sample later (1/48000 s)')}${b('shift:0.001','+1 ms')}${b('shift:0.01','+10 ms')}${b('shift:'+f,'+1 '+T('fr'),'Alt+→')}</span>`
      +edGainControls('Gain', D_gain())
      +edFadeControls()
      +`<span class="ed-group">${b('split',T('Split'),'Splits the clip at the playhead (Ctrl+K)')}${b('remove',T('Delete'),'Removes the clip: there, silence (Delete)')}${b('cliptarget',T('Use the target audio'),'Removes the clip: there, the target audio plays')}</span>`;
    let txt='';
    if(m && m.obj===s.obj){
      if(m.pending) txt=T('Measuring the waveform…');
      else if(!m.res || !m.res.ok) txt=T(m.res && m.res.error==='short' ? 'Too short to measure the waveform' : 'The waveform cannot be measured (analyse again to keep the audio)');
      else if(m.res.deviation==null) txt=T('The waveform does not match clearly here ({0} of {1} windows above the noise)', m.res.windows, m.res.measured);
      else{
        const dv=m.res.deviation*1000, ms=v=>(v>=0?'+':'')+(v*1000).toFixed(0);
        txt=T('Waveform: deviation {0} ms · reliability {1} · {2} of {3} windows', (dv>=0?'+':'')+dv.toFixed(1), m.res.reliability.toFixed(1), m.res.windows, m.res.measured);
        if(m.res.high-m.res.low>0.02) txt+=' · '+T('varies from {0} to {1} ms inside the clip', ms(m.res.low), ms(m.res.high));
        if(Math.abs(dv)>=0.5) txt+=`</span>${b('fit',T('Adjust ({0} ms)', (dv>=0?'+':'')+dv.toFixed(1)),'Applies the offset that matches the waveform best over the whole clip')}<span>`;
      }
    }
    h+=`<span class="ed-match"><span>${txt}</span></span>`;
  }else if(s.kind==='xfade'){
    const x=edXfadeOf(s); if(!x){ el.innerHTML=''; return; }
    const opts='<datalist id="ed-xf-list">'+[0,10,20,40,80,200,500,1000].filter(v=>v<=x.max).map(v=>`<option value="${v}">`).join('')+'</datalist>';
    h=`<span class="ed-group" title="${esc(T('Length of the crossfade at this cut, in ms (it starts at the cut)'))}"><span class="ed-label">${esc(T('Crossfade'))}</span>`
      +`<input type="number" class="ed-fade" id="ed-xfade" list="ed-xf-list" min="0" max="${x.max}" step="10" value="${x.ms}"><span class="ed-label">ms</span>${opts}</span>`
      +`<span class="ed-group">${b('xfset:0',T('Hard cut'),'No crossfade at this cut (Delete)')}${b('xfauto',T('Automatic')+` (${x.auto} ms)`,'Back to the usual crossfade')}</span>`
      +`<span class="ed-hint">${esc(T('Drag the box to change its length.'))}</span>`;
  }else if(s.track==='audio' && s.blank){
    h=`<span class="ed-group">${b('target',T('Use the target audio'),'The target audio plays in this range again')}${b('fill',T('Use the source audio'),'Fills this range with the source audio, at the offset of the nearest clip')}</span>`
      +`<span class="ed-hint">${esc(T('Silence: nothing plays here.'))}</span>`;
  }else if(s.track==='audio'){
    h=edGainControls('Level over the automatic one', edGapGain(s))
      +`<span class="ed-group">${b('fill',T('Use the source audio'),'Fills this range with the source audio, at the offset of the nearest clip')}${b('remove',T('Silence'),'Leaves this range silent: no target audio (Delete)')}</span>`;
  }else{
    h=`<span class="ed-hint">${esc(T('No source picture in this range.'))}</span>`;
  }
  el.innerHTML=h;
  const gi=$('ed-gain');
  if(gi) gi.addEventListener('change', ()=>{ const v=parseFloat(String(gi.value).replace(',','.')); if(!isNaN(v)) edOp('gainset', v); });
  if(gi) gi.addEventListener('keydown', e=>{ if(e.key==='Enter' || e.key==='Escape'){ gi.blur(); e.preventDefault(); e.stopPropagation(); } });
  const xi=$('ed-xfade');
  if(xi) xi.addEventListener('change', ()=>{ const v=parseFloat(String(xi.value).replace(',','.')); if(!isNaN(v)) edOp('xfset', v); });
  if(xi) xi.addEventListener('keydown', e=>{ if(e.key==='Enter' || e.key==='Escape'){ xi.blur(); e.preventDefault(); e.stopPropagation(); } });
  for(const side of ['in','out']){
    const f=$('ed-fade-'+side);
    if(f) f.addEventListener('change', ()=>{ const t=String(f.value).trim(); const v=t===''?null:parseFloat(t.replace(',','.')); if(v===null || !isNaN(v)) edOp('fade', side, v); });
    if(f) f.addEventListener('keydown', e=>{ if(e.key==='Enter' || e.key==='Escape'){ f.blur(); e.preventDefault(); e.stopPropagation(); } });
  }
}
// the level controls of a clip (gain) or of a target audio range (correction of the automatic level)
function edGainControls(label, value){
  const b=(op,txt,tip)=>`<button data-op="${op}" title="${esc(T(tip||''))}">${esc(txt)}</button>`;
  return `<span class="ed-group"><span class="ed-label">${esc(T(label))}</span>${b('gain:-1','−1 dB','Ctrl+−')}`
    +`<input type="number" id="ed-gain" min="-20" max="20" step="0.5" value="${value}"><span class="ed-label">dB</span>${b('gain:1','+1 dB','Ctrl++')}${b('gainset:0','0 dB','Back to the original level')}</span>`;
}
// the crossfades of the clip: empty = the usual ones (10 ms between source clips, 80 ms with the target audio)
function edFadeControls(){
  const G=edGroup(ED.sel.obj), fi=G.frags[0].fade_in, fo=G.frags[G.frags.length-1].fade_out;
  const opts='<datalist id="ed-fade-list">'+[0,10,40,80,200,500].map(v=>`<option value="${v}">`).join('')+'</datalist>';
  return `<span class="ed-group" title="${esc(T('Crossfade at the start and at the end of the clip, in ms; empty: the usual one'))}"><span class="ed-label">${esc(T('Fades'))}</span>`
    +`<span class="ed-label">${esc(T('in'))}</span><input type="number" class="ed-fade" id="ed-fade-in" list="ed-fade-list" min="0" max="5000" step="10" placeholder="auto" value="${fi??''}">`
    +`<span class="ed-label">${esc(T('out'))}</span><input type="number" class="ed-fade" id="ed-fade-out" list="ed-fade-list" min="0" max="5000" step="10" placeholder="auto" value="${fo??''}"><span class="ed-label">ms</span>${opts}`
    +`<button data-op="fadetoggle:0" class="${fi?'sel':''}" title="${esc(T(fi?'Removes the fade in':'A fade in of 500 ms (or drag the handle at the top left corner of the clip)'))}">${esc(T('Fade in'))}</button>`
    +`<button data-op="fadetoggle:1" class="${fo?'sel':''}" title="${esc(T(fo?'Removes the fade out':'A fade out of 500 ms (or drag the handle at the top right corner of the clip)'))}">${esc(T('Fade out'))}</button></span>`;
}
function edSetFade(side, v){
  const G=edGroup(ED.sel.obj), x = side==='in' ? G.frags[0] : G.frags[G.frags.length-1], k='fade_'+side;
  if(v==null) delete x[k]; else x[k]=Math.max(0, Math.min(5000, Math.round(v)));
  x.edited=true;
}
function D_gain(){ const G=edGroup(ED.sel.obj); return +(G.frags[0].gain_db||0); }
function edGapGain(gap){ return ED.model.gap_gains.filter(e=>e.t>=gap.a && e.t<gap.b).reduce((t,e)=>t+(+e.gain_db),0); }
function edSetGain(v){
  v=Math.round(Math.max(-20, Math.min(20, v))*10)/10;
  const s=ED.sel;
  if(s.kind==='clip'){ for(const x of edGroup(s.obj).frags){ if(v) x.gain_db=v; else delete x.gain_db; x.edited=true; } }
  else if(s.kind==='gap' && s.track==='audio'){
    const M=ED.model; M.gap_gains=M.gap_gains.filter(e=>!(e.t>=s.a && e.t<s.b));
    if(v) M.gap_gains.push({t:(s.a+s.b)/2, gain_db:v});
  }
}
let ED_MATCH_TIMER=null;
function edMeasure(){
  clearTimeout(ED_MATCH_TIMER);
  const s=ED.sel; if(!ED.on || !s || s.kind!=='clip'){ ED.match=null; return; }
  const G=edGroup(s.obj); if(!G){ ED.match=null; return; }
  const g={start:G.frags[0].start, end:G.frags[G.frags.length-1].end, A:G.frags[0].A};
  if(ED.match && ED.match.obj===s.obj && ED.match.A===g.A && ED.match.start===g.start && ED.match.end===g.end && !ED.match.pending) return;
  ED.match={obj:s.obj, A:g.A, start:g.start, end:g.end, pending:true, res:null}; edInfo();
  ED_MATCH_TIMER=setTimeout(async()=>{
    const want=ED.match;
    try{
      const res=await (await fetch('/api/audio_match',{method:'POST',body:JSON.stringify({analysis:analysisPathValue(), source:V.source, target:V.target, start:g.start, end:g.end, A:g.A})})).json();
      if(ED.match===want){ want.res=res; want.pending=false; edInfo(); }
    }catch(e){ if(ED.match===want){ want.pending=false; want.res={ok:false}; edInfo(); } }
  }, 300);
}

// --- save
async function edSave(){
  if(!ED.dirty || !ED.model) return;
  $('ed-save').disabled=true;
  try{
    const j=await (await fetch('/api/editor_save',{method:'POST',body:JSON.stringify({analysis:analysisPathValue(), target:V.target, source:V.source, segments:ED.model.segments, audio:ED.model.audio, markers:ED.model.markers, gap_gains:ED.model.gap_gains, blanks:ED.model.blanks})})).json();
    if(!j.ok){ toast(T(j.error||'The analysis cannot be saved now.'), 6000); edButtons(); return; }
    ED.saving=true; ED.dirty=false;
    toast(j.original ? T('Saved in the analysis. The analysis as it was made is kept in {0}', j.original) : T('Saved in the analysis.'), 6000);
    await checkAnalysis();   // the date of the analysis, the sync bar and what to review, from the saved analysis
    ED.saving=false;
  }catch(e){ toast(T('Cannot read: {0}', e.message), 6000); edButtons(); }
}

$('ed-tools').addEventListener('click', e=>{
  const btn=e.target.closest('button[data-op]'); if(!btn) return;
  const [op,arg]=btn.dataset.op.split(':');
  edOp(op, arg!==undefined ? +arg : undefined);
  btn.blur();
});
$('ed-save').onclick=edSave;
document.querySelectorAll('#ed-tool button').forEach(b=>b.onclick=()=>{ edSetTool(b.dataset.tool); b.blur(); });
$('ed-undo').onclick=edUndo;
$('ed-redo').onclick=edRedo;
document.addEventListener('keydown', e=>{
  if(!ED.on || !ED.data || !ED.model || $('ed-gaindlg')) return;
  if(e.target.closest && e.target.closest('input,select,textarea')) return;
  const k=e.key.toLowerCase(), ctrl=e.ctrlKey||e.metaKey;
  let done=true;
  if(ctrl && k==='z' && !e.shiftKey) edUndo();
  else if(ctrl && (k==='y' || (k==='z' && e.shiftKey))) edRedo();
  else if(ctrl && k==='s') edSave();
  else if(ctrl && (e.key==='+' || e.key==='=')) edOp('gain', 1);
  else if(ctrl && e.key==='-') edOp('gain', -1);
  else if(ctrl && k==='k') edSplitActive();
  else if(!ctrl && k==='s') edToggleSnap();
  else if(!ctrl && k==='c') edSetTool('cut');
  else if(!ctrl && k==='v') edSetTool('select');
  else if(!ctrl && k==='h') edSetTool('hand');
  else if(ctrl && k==='a' && e.shiftKey){ ED.sel=null; ED.msel=[]; ED.tools=''; edInfo(); edDraw(); }
  else if(ctrl && k==='a') edSelectAll();
  else if(!ctrl && k==='a') edSetTool('track');
  else if(!ctrl && k==='b') edSetTool('ripple');
  else if(!ctrl && k==='y') edSetTool('slip');
  else if(!ctrl && k==='z') edSetTool('zoom');
  else if(!ctrl && e.key==='\\'){ ED.a=0; ED.b=ED.data.duration; edDraw(); }
  else if(!ctrl && k==='m') edAddMarker();
  else if(!ctrl && e.key===',') edGoMarker(-1);
  else if(!ctrl && e.key==='.') edGoMarker(1);
  else if(!ctrl && !e.altKey && /^[1-5]$/.test(e.key)){ const mode=['side','pip','wipe','overlay','diff'][+e.key-1]; ED.mode=mode; edView(); edCmd({cmd:'view', mode, alpha:ED.alpha}); }
  else if(!ctrl && k==='f') edZoomToSelection();
  else if(k==='tab') edNextItem(e.shiftKey?-1:1);
  else if(e.shiftKey && (k==='delete' || k==='backspace')) edRippleDelete();
  else if(k==='delete' || k==='backspace') edOp('remove');
  else if(!ctrl && k==='l'){ if(ED.kHeld) edStep(1); else{ edStopRev(); ED.loop=0; if(!ED.playing) edCmd({cmd:'play', t:ED.pos}); } }
  else if(!ctrl && k==='k'){ ED.kHeld=true; edStopRev(); ED.loop=0; edCmd({cmd:'pause'}); }
  else if(!ctrl && k==='j'){ if(ED.kHeld) edStep(-1); else edStartRev(); }
  else if(!ctrl && k==='i'){ if(e.shiftKey){ if(ED.inP!=null) edSeek(ED.inP); } else edSetInOut('in'); }
  else if(!ctrl && k==='o'){ if(e.shiftKey){ if(ED.outP!=null) edSeek(ED.outP); } else edSetInOut('out'); }
  else if(ctrl && e.shiftKey && k==='x'){ ED.inP=ED.outP=null; ED.loop=0; edDraw(); }
  else if(!ctrl && k==='q') edRippleTrim('start');
  else if(!ctrl && k==='w') edRippleTrim('end');
  else if(!ctrl && k==='g'){ if(edSelList().some(q=>q.kind==='clip')) edGainDialog(); else edFocusGain(); }
  else if(e.altKey && (k==='arrowleft' || k==='arrowright') && ED.sel){
    const d=k==='arrowleft'?-1:1;
    if(edMulti()){ const l=edSelList(); if(l.some(it=>it.kind==='segment')) edOp('slip', d); if(l.some(it=>it.kind==='clip')) edOp('shift', d/ED.data.fps); }
    else if(ED.sel.kind==='segment') edOp('slip', d); else if(ED.sel.kind==='clip') edOp('shift', d/ED.data.fps);
  }
  else done=false;
  if(done){ e.preventDefault(); e.stopImmediatePropagation(); }
}, true);
