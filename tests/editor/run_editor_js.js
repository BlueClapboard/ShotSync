// Runs the web editor's own logic (launcher/static/editor.js) without a page, for tests/test_editmodel.py:
// reads {raw, fps, duration, steps} on stdin, applies the steps with the editor's functions and prints the
// model after each step (JSON lines). The page is replaced by do-nothing stand-ins.
const fs = require('fs'), path = require('path'), vm = require('vm');
const STATIC = path.join(__dirname, '..', '..', 'shotsync', 'launcher', 'static');
const nothing = new Proxy(function(){}, {
  get: (t, k) => k === Symbol.toPrimitive ? (() => 0) : k === 'classList' ? {add(){}, remove(){}, toggle(){}, contains(){ return false; }}
    : k === 'style' || k === 'dataset' ? {} : k === 'value' || k === 'textContent' || k === 'innerHTML' || k === 'title' ? '' : nothing,
  set: () => true, apply: () => nothing, construct: () => nothing,
});
const store = {};
const ctx = {
  console, Math, JSON, Date, Number, String, Array, Object, Set, Map, Promise, Symbol, isFinite, parseFloat, parseInt, setTimeout: () => 0, clearTimeout(){},
  localStorage: {getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }},
  navigator: {language: 'en'}, performance: {now: () => 0},
  document: {getElementById: () => nothing, querySelector: () => null, querySelectorAll: () => [], addEventListener(){}, createElement: () => nothing, body: nothing},
  window: {addEventListener(){}, devicePixelRatio: 1}, ResizeObserver: function(){ return {observe(){}}; },
  fetch: async () => ({json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0), headers: {get: () => null}}),
  requestAnimationFrame: () => 0, Path2D: function(){}, Image: function(){ return nothing; },
};
ctx.window.document = ctx.document; ctx.globalThis = ctx;
vm.createContext(ctx);
const prelude = "var $=id=>document.getElementById(id); var esc=s=>String(s); var toast=()=>{}; var V={}; var tc=()=>''; var MODEL={};";
vm.runInContext(prelude, ctx);
vm.runInContext(fs.readFileSync(path.join(STATIC, 'i18n.js'), 'utf8').replace(/^const /gm, 'var ').replace(/^let /gm, 'var '), ctx);
vm.runInContext(fs.readFileSync(path.join(STATIC, 'editor.js'), 'utf8').replace(/^const /gm, 'var ').replace(/^let /gm, 'var '), ctx);
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const drive = `
(function(input){
  LANG='en'; ED.snap=false; edT=x=>x/1000; edX=t=>t*1000; edDraw=()=>{}; edInfo=()=>{}; edButtons=()=>{}; edSendModel=()=>{}; edMeasure=()=>{}; edTools=()=>{};
  const fps=input.fps;
  ED.data={fps, duration:input.duration, raw:input.raw, audio_speed:1};
  ED.model=JSON.parse(JSON.stringify({segments:input.raw.segments, audio:input.raw.audio, markers:input.raw.markers||[], gap_gains:input.raw.gap_gains||[], blanks:input.raw.blanks||[]}));
  ED.undo=[]; ED.redo=[]; ED.sel=null; ED.msel=[]; ED.trk.picture.lock=false; ED.trk.source.lock=false;
  edDerive(); ED.saved=edSnapshot();
  const pick=s=>{
    if(s[0]==='segment') return {kind:'segment', obj:ED.model.segments[s[1]]};
    if(s[0]==='clip') return {kind:'clip', obj:ED.groups[s[1]].frags[0]};
    if(s[0]==='gap'){ const t=s[2]; const list=s[1]==='audio'?ED.data.a1gaps:edGaps(ED.data.segments).map(g=>[g[0],g[1],false]); const g=list.find(([a,b])=>a<=t && t<b); return {kind:'gap', track:s[1], a:g[0], b:g[1], blank:!!g[2]}; }
    if(s[0]==='xfade'){ const x=ED.data.xfades.filter(b=>b.kind==='x')[s[1]]; return {kind:'xfade', i:x.i, key:x.key}; }
  };
  const out=[];
  for(const st of input.steps){
    let msg=null;
    if(st.pos!=null) ED.pos=st.pos;
    if(st.sel){ ED.sel=pick(st.sel); ED.msel=[]; }
    if(st.multi){ const l=st.multi.map(pick); ED.msel=l.length>1?l:[]; ED.sel=l[l.length-1]; }
    if(st.op){ edOp(st.op, ...(st.args||[])); }
    if(st.ripple_delete) edRippleDelete();
    if(st.split_active){ ED.trk.picture.tg=st.split_active[0]; ED.trk.source.tg=st.split_active[1]; edSplitActive(); }
    if(st.move){ const base=edSnapshot(); const list=st.move.map(pick); const idx=edSelIdx(list);
      const d = list.length>1 ? {kind:'mmove', idx, x:0, base} : {kind:'move', row:list[0].kind==='segment'?'picture':'source', idx:list[0].kind==='segment'?idx.picture:idx.source, x:0, base};
      if(list.length>1){ ED.msel=list; ED.sel=list[list.length-1]; }
      edDragTo(d, st.dt*1000, {ctrlKey:false, metaKey:false}); if(edSnapshot()!==base){ ED.undo.push(base); ED.redo=[]; edChanged(); } }
    if(st.edge){ const [row,i,side,t,roll,ripple]=st.edge; const base=edSnapshot();
      const d={kind:'edge', row, i, side, t0:edSpan(row,i)[side==='start'?0:1], ripple:!!ripple, x:0, base};
      edDragTo(d, t*1000, {ctrlKey:!!roll, metaKey:false}); if(edSnapshot()!==base){ ED.undo.push(base); ED.redo=[]; edChanged(); } }
    if(st.slip){ const [row,i,dt]=st.slip; const base=edSnapshot(); const d={kind:'slip', row, idx:[i], x:0, base};
      edDragTo(d, dt*1000, {ctrlKey:false, metaKey:false}); if(edSnapshot()!==base){ ED.undo.push(base); ED.redo=[]; edChanged(); } }
    if(st.fade){ const [i,side,t]=st.fade; const base=edSnapshot(); const d={kind:'fade', row:'source', i, side, x:0, base};
      edDragTo(d, t*1000, {ctrlKey:false, metaKey:false}); if(edSnapshot()!==base){ ED.undo.push(base); ED.redo=[]; edChanged(); } }
    if(st.rtrim){ ED.pos=st.rtrim[2]; ED.sel=pick(st.rtrim[1]); edRippleTrim(st.rtrim[0]); }
    if(st.mark!=null){ ED.pos=st.mark; edAddMarker(); }
    if(st.undo) edUndo();
    if(st.redo) edRedo();
    out.push(JSON.stringify(ED.model));
  }
  return out.join('\\n');
})`;
const fn = vm.runInContext(drive, ctx);
process.stdout.write(fn(input) + '\n');
