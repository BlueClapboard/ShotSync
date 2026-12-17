// ShotSync launcher page: the two videos, the sync bar (drawn live while the analysis runs), what to review,
// the outputs to export and the advanced settings.
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let OPTS={}, ORDER=[], V={}, PROGRAM='', PYTHON='python', INFO={source:null,target:null};

// --- where each option is shown
const EXPORTS=[
  {d:'mkv', title:'Synced MKV', opts:['mkv','mkv_subs','codec_mkv','bitrate_mkv','bits_mkv','mkvmerge']},
  {d:'audio', title:'Synced audio', opts:['audio','codec','bitrate','bits']},
  {d:'subs_output', title:'Synced subtitles', opts:['subs_output','srt_subs']},
  {d:'project', title:'Project for editing applications', opts:['project','project_format','project_no_media','project_source_video','project_source_container','project_target_video','project_target_container','project_gpu','project_gpu_quality','project_audio_format','project_hz','project_bits','project_bitrate','project_pip_size','project_pip_corner']},
];
const TABS=[
  ['Input', ['analysis','audio_language']],
  ['Picture', ['framing','speed','ivtc','analog','no_unverified']],
  ['Audio sync', ['waveform_sync','correct_drift','splice_max','splice_search']],
  ['Audio building', ['silent_gaps','target_fade','crossfade']],
  ['Reports', ['csv','snapshots']],
  ['Performance', ['hw_decode','gpu_compute','threads','priority']],
];
// what goes into the analysis is chosen on the video cards; the export windows only have how to save it
const ON_CARDS=['source','target','source_track','target_track','external_subs_only','sub','target_sub','pitch'];  // + pitch: under the Export title
const HIDDEN=['analysis_only','subs'];   // analysis_only: the Analyse button; subs: implied by any subtitle output
const LABELS={hw_decode:'Hardware decoding',gpu_compute:'GPU calculations (CUDA)',threads:'Processor threads',priority:'Analysis priority',
  source:'Source version',target:'Target version',source_track:'Source audio track',target_track:'Target audio track',
  audio_language:'Source audio language',analysis:'Use a saved analysis (do not analyse)',
  framing:'Framing',speed:'Speed',ivtc:'Remove telecine (IVTC)',analog:'Analogue source',no_unverified:'Target audio in the unverified ranges',
  waveform_sync:'Sync the audio by waveform',correct_drift:'Correct slow drift',
  splice_max:'Splice unmatched ranges up to (s)',splice_search:'Search for silence to splice (s)',
  silent_gaps:'Silent unmatched ranges',target_fade:'Crossfade with the target audio (ms)',crossfade:'Crossfade between segments (ms)',
  mkv:'File name',audio:'File name',subs_output:'Folder',codec:'Audio codec',bitrate:'Audio bitrate',codec_mkv:'Audio codec',bitrate_mkv:'Audio bitrate',bits_mkv:'Bit depth',
  bits:'Bit depth',mkvmerge:'mkvmerge path',mkv_subs:'Subtitles to include',srt_subs:'Subtitles to export',
  subs:'Sync the source embedded subtitles',sub:'Source external subtitles',target_sub:'Subtitles already matching the target',
  external_subs_only:'External subtitles only',project_format:'Project format',project:'Folder',project_no_media:'Do not generate the media (project only)',project_source_video:'Source video',project_source_container:'Source container',project_target_video:'Target video',project_target_container:'Target container',project_gpu:'GPU',project_gpu_quality:'GPU quality',
  project_audio_format:'Audio format',project_hz:'Sample rate',project_bits:'Bit depth',project_bitrate:'AAC bitrate',project_pip_size:'Source size (% of width)',project_pip_corner:'Source corner',
  csv:'CSV report',snapshots:'Snapshots folder'};
const VIDEO_MODES={copy:'Copy without re-encoding (-c copy)',prores:'ProRes 422 (MOV, CPU)',dnxhr:'DNxHR HQ (MOV, CPU)',
  h264:'H.264 CRF 16 (MP4, CPU)','gpu-h264':'H.264 on the GPU (MP4)','gpu-hevc':'HEVC on the GPU (MP4)'};
const CONTAINERS={auto:'Automatic (MP4 for H.264/HEVC, MPG for MPEG-2, MOV otherwise)',same:'Same as the file',
  mp4:'MP4',mov:'MOV (QuickTime)',mkv:'MKV (not every editor opens it)',avi:'AVI',mxf:'MXF',m2ts:'M2TS (AVCHD / MPEG-TS)',
  ts:'TS (MPEG-TS)',mpg:'MPG (MPEG-1/2 only)',webm:'WebM (VP8/VP9/AV1 only)'};
const PROJECT_FORMATS={fcp7xml:'FCP7 XML (Premiere Pro, DaVinci Resolve)',fcpxml:'FCPXML (Final Cut Pro, DaVinci Resolve)',otio:'OTIO · OpenTimelineIO (DaVinci Resolve and others)',aaf:'AAF (Avid, Pro Tools, Premiere Pro, DaVinci Resolve)'};
const CHOICE_NAMES={
  hw_decode:{auto:'Automatic',off:'Off (processor)'}, gpu_compute:{auto:'Automatic',off:'Off (processor)'},
  priority:{normal:'Normal',low:'Low (gives way to the other programs)'},
  pitch:{keep:'With pitch correction', speed:'Without pitch correction'},
  project_source_video:VIDEO_MODES, project_target_video:VIDEO_MODES,
  project_source_container:CONTAINERS, project_target_container:CONTAINERS,
  project_pip_corner:{'bottom-right':'Bottom right','bottom-left':'Bottom left','top-right':'Top right','top-left':'Top left'},
  project_gpu:{auto:'Automatic (the first one that works)',nvidia:'NVIDIA (NVENC)',amd:'AMD (AMF)',intel:'Intel (Quick Sync)',apple:'Apple (VideoToolbox)'},
  project_audio_format:{wav:'WAV (PCM)',aiff:'AIFF (PCM)',aac:'AAC (M4A)'},
  project_format:PROJECT_FORMATS,
  project_hz:{'44100':'44.1 kHz','48000':'48 kHz','96000':'96 kHz'},
  project_bits:{'16':'16 bits','24':'24 bits','32':'32-bit floating point'},
  bits:{'16':'16 bits','24':'24 bits'}, bits_mkv:{'16':'16 bits','24':'24 bits'},
  ivtc:{auto:'Automatic',yes:'Yes',no:'No'},
};
const DIALOGS={source:'video',target:'video',analysis:'analysis',csv:'save:.csv',snapshots:'folder',
  mkv:'save:.mkv',audio:'save:.wav',project:'folder',subs_output:'folder',mkvmerge:'exe',sub:'sub',target_sub:'sub'};
const NAME_HINTS={analysis:'empty = the one of this pair of videos (<target>.shotsync\\analysis.<id>.json)',project:'empty = folder named after the format next to the target',subs_output:'empty = next to the target',mkv:'empty = <target>.synced.mkv',audio:'empty = automatic name next to the target'};
const TRACKS={source_track:'source',target_track:'target'};
const NO_BITRATE=['wav','flac'];
const WITH_PIP=['fcp7xml','fcpxml'];   // formats that describe the picture-in-picture
// when each option makes sense
const DEPENDS={
  project_pip_size:()=>WITH_PIP.includes(V.project_format), project_pip_corner:()=>WITH_PIP.includes(V.project_format),
  project_gpu:()=>[V.project_source_video,V.project_target_video].some(m=>String(m).startsWith('gpu')),
  project_gpu_quality:()=>[V.project_source_video,V.project_target_video].some(m=>String(m).startsWith('gpu')),
  project_source_container:()=>V.project_source_video==='copy',
  project_target_container:()=>V.project_target_video==='copy',
  project_bits:()=>V.project_audio_format!=='aac',
  project_bitrate:()=>V.project_audio_format==='aac',
  bitrate:()=>!NO_BITRATE.includes(V.codec), bits:()=>NO_BITRATE.includes(V.codec),
  bitrate_mkv:()=>!NO_BITRATE.includes(V.codec_mkv), bits_mkv:()=>NO_BITRATE.includes(V.codec_mkv),
  target_track:()=>V.waveform_sync, correct_drift:()=>V.waveform_sync,
};
const DIFF_KINDS={missing_from_source:'Missing from the source',extra_in_source:'Extra in the source',repeated_in_source:'Repeated frames in the source',
  replaced:'Replaced material',black_longer:'Longer black in the target',black_shorter:'Shorter black in the target'};

// --- options: values and controls
function kindOf(o){ // how its value is stored
  if(o.positional) return 'pos';
  if(o.type==='bool') return 'bool';
  if(o.repeatable) return 'list';
  if(o.optional_value) return 'named';          // --mkv [path]
  if(o.default===null || o.default===undefined) return 'toggle';
  return 'value';
}
function initialValue(o){
  switch(kindOf(o)){
    case 'pos': return '';
    case 'bool': return !!o.default;
    case 'list': return [];
    case 'named': case 'toggle': return {on:false, val:o.choices? o.choices[0] : ''};
    default: return String(o.default);
  }
}
function isActive(d){ return DEPENDS[d] ? DEPENDS[d]() : true; }
function isUsed(d){
  const o=OPTS[d], v=V[d];
  switch(kindOf(o)){
    case 'bool': return v!==!!o.default;
    case 'value': return String(v)!==String(o.default);
    case 'named': case 'toggle': return v.on;
    case 'list': return v.length>0;
    default: return !!v;
  }
}
function rowHTML(d){
  const o=OPTS[d]; if(!o) return '';
  return `<div class="row" id="f_${d}"><div class="label"><span>${esc(T(LABELS[d]||d))}</span><code>${o.flag? esc(o.flag):''}</code></div><div id="c_${d}"></div></div>`;
}
function selectHTML(d, val){
  const o=OPTS[d];
  return `<select data-d="${d}">`+o.choices.map(x=>`<option value="${esc(x)}" ${String(val)===x?'selected':''}>${esc(T((CHOICE_NAMES[d]||{})[x]||x))}</option>`).join('')+'</select>';
}
function tracksHTML(d, val){
  const info=INFO[TRACKS[d]];
  if(!info || !info.audio || !info.audio.length) return `<input type="number" min="0" data-d="${d}" value="${esc(val)}">`;
  const opts=info.audio.map(a=>`<option value="${a.n}" ${String(val)===String(a.n)?'selected':''}>${a.n} · ${esc(a.language)} · ${esc(a.codec)} ${a.channels||''}ch${a.title?' · '+esc(a.title):''}</option>`).join('');
  return `<select data-d="${d}">${opts}</select>`;
}
const EXPORT_MAIN=EXPORTS.map(e=>e.d);
function renderControl(d){
  const o=OPTS[d], el=$('c_'+d); if(!o || !el) return;
  const c=kindOf(o), v=V[d]; let h='';
  const pick = DIALOGS[d] ? `<button data-pick="${d}" aria-label="${esc(T('Choose'))}">…</button>` : '';
  if(SUB_LISTS[d]){ el.innerHTML=subListHTML(SUB_LISTS[d]); return; }
  if(d==='pitch'){   // under the Export title: the choice alone, marked when it is not the usual one
    h=`<div class="line${v!==o.default?' changed':''}" title="${esc(o.help)}">${selectHTML(d, v)}</div>`;
  } else if(c==='pos'){
    h=`<div class="line"><input type="text" data-d="${d}" value="${esc(v)}" placeholder="${T('video path')}">${pick}</div>`;
  } else if(c==='bool'){
    h=`<label class="line"><input type="checkbox" data-d="${d}" ${v?'checked':''}> ${T('enable')}</label>`;
  } else if(d==='threads'){   // 0: automatic (half of the logical processors of this computer)
    const max=Math.max(SYS.processors||1, +v||0);
    h=`<div class="line"><input type="range" min="0" max="${max}" step="1" data-d="threads" value="${esc(v)}" style="flex:1" aria-label="${esc(T(LABELS[d]))}"><span id="threads_out" class="threads-out">${esc(threadsText(v))}</span></div>`;
  } else if(c==='value'){
    const changed = String(v)!==String(o.default);
    let input;
    if(TRACKS[d]) input=tracksHTML(d, v);
    else if(o.choices) input=selectHTML(d, v);
    else if(o.type==='int'||o.type==='float') input=`<input type="number" step="${o.type==='int'?1:'any'}" data-d="${d}" value="${esc(v)}">`;
    else input=`<input type="text" data-d="${d}" value="${esc(v)}">`;
    h=`<div class="line">${input}${changed?`<span class="modified">●</span> <button data-reset="${d}" title="${T('Back to the default value')}">↺ ${esc(o.default)}</button>`:''}</div>`;
  } else if(c==='toggle'){
    let input;
    if(o.choices) input=selectHTML(d, v.val);
    else if(o.type==='int'||o.type==='float') input=`<input type="number" data-d="${d}" value="${esc(v.val)}">`;
    else input=`<input type="text" data-d="${d}" value="${esc(v.val)}" placeholder="${o.type==='path'?T('path'):T('value')}">${pick}`;
    h=`<div class="line"><input type="checkbox" data-on="${d}" ${v.on?'checked':''} aria-label="${esc(T('enable'))}"> ${input}</div>`;
  } else if(c==='named'){
    const box = EXPORT_MAIN.includes(d) ? '' : `<input type="checkbox" data-on="${d}" ${v.on?'checked':''} aria-label="${esc(T('enable'))}">`;
    h=`<div class="line">${box}<input type="text" data-d="${d}" value="${esc(v.val)}" placeholder="${esc(T(NAME_HINTS[d]||'empty = automatic name next to the target'))}">${pick}</div>`;
  } else if(c==='list'){
    const card=ON_CARDS.includes(d);   // on a video card: the file name only (the full path in its tooltip)
    h=v.map((x,i)=>{ const [path,lang,forced]=splitSub(x);
      const name=card ? `<span class="subname" title="${esc(path)}">${esc(path.split(/[\\/]/).pop())}</span>`
                      : `<input type="text" data-li="${d}" data-i="${i}" data-k="path" value="${esc(path)}">`;
      return `<div class="subrow${card?' card':''}">${name}
        <input type="text" class="lang" data-li="${d}" data-i="${i}" data-k="lang" value="${esc(lang)}" placeholder="${T('language')}" maxlength="3">
        <label><input type="checkbox" data-li="${d}" data-i="${i}" data-k="forced" ${forced?'checked':''}> ${T('forced')}</label>
        <button data-remove="${d}" data-i="${i}" aria-label="${esc(T('Remove'))}">✕</button></div>`; }).join('');
    const add=`<button data-pick="${d}" title="${esc(o.help)}">${T('+ Add file…')}</button>`;
    // on the cards both rows look the same: the button and a note next to it, then the files added
    h = card ? `<div class="line">${add}</div><div class="note">${cardNote(d)}</div>` + h : h + `<div class="line">${add}</div>`;
  }
  if(!ON_CARDS.includes(d)) h+=`<div class="help">${esc(o.help)}</div>`;
  el.innerHTML=h;
}
function cardNote(d){   // next to the add button on the video cards
  if(d==='sub'){   // the embedded subtitles: which ones go into each output is chosen in its options
    const n=INFO.source && INFO.source.text_subs;
    if(INFO.source && !n) return T('no embedded text subtitles');
    return n ? T('{0} embedded (text) · chosen in each output', n) : T('embedded ones · chosen in each output');
  }
  return T('already synced with the target');
}
// subtitles that go into the MKV and into the separate files: one list each, all of them ticked unless
// unticked (V.subs_off keeps the unticked ones by a key that does not change when files are added or removed:
// 's:<n>' embedded track, 'f:<path>' external file, 't:<path>' file already synced with the target)
const SUB_LISTS={mkv_subs:'mkv', srt_subs:'srt'};
function subItems(){
  const out=[];
  for(const s of ((INFO.source&&INFO.source.sub_tracks)||[]))
    out.push({key:'s:'+s.n, id:'s'+s.n, text:s.text, label:[T('Track {0}', s.n), s.language, s.title?'«'+s.title+'»':'', s.forced?T('forced'):'', String(s.codec).toUpperCase()].filter(Boolean).join(' · ')});
  const files=(d,c,extra)=>V[d].map(x=>splitSub(x)).filter(([p])=>p.trim()).forEach(([p,lang,forced],i)=>
    out.push({key:c+':'+p, id:c+(i+1), text:true, label:[T('File'), p.split(/[\\/]/).pop(), lang, forced?T('forced'):'', extra].filter(Boolean).join(' · ')}));
  files('sub','f',''); files('target_sub','t',T('already synced'));
  return out;
}
function subListHTML(which){
  const items=subItems(), off=V.subs_off[which]||[];
  if(!items.length) return `<div class="note">${T('The source has no subtitles and none have been added.')}</div>`;
  return items.map(it=>it.text
    ? `<label class="line subpick"><input type="checkbox" data-subsel="${which}" data-key="${esc(it.key)}" ${off.includes(it.key)?'':'checked'}> ${esc(it.label)}</label>`
    : `<div class="line subpick off" title="${esc(T('Convert them to SRT with OCR first (e.g. Subtitle Edit).'))}"><input type="checkbox" disabled> ${esc(it.label)} <span class="note">(${T('picture: cannot be synced')})</span></div>`
  ).join('') + `<div class="help">${esc(T(which==='mkv'?'The target\'s own subtitles always stay in the MKV.':'Saved as separate SRT/ASS files.'))}</div>`;
}
// the ones ticked, as the program's list (s<n>, f<n>, t<n>); null when all are ticked (nothing to add)
function subChoice(which){
  const items=subItems().filter(it=>it.text), off=V.subs_off[which]||[];
  const on=items.filter(it=>!off.includes(it.key));
  return on.length===items.length ? null : on.map(it=>it.id).join(',');
}
function subCount(which){
  const items=subItems().filter(it=>it.text), off=V.subs_off[which]||[];
  return items.length ? T('{0} of {1} subtitles', items.filter(it=>!off.includes(it.key)).length, items.length) : '';
}
function splitSub(x){
  const m=/^(.*?)(?::([a-zA-Z]{2,3}))?(?::(forced))?$/i.exec(x)||[];
  return [m[1]||x, m[2]||'', !!m[3]];
}
function joinSub(path,lang,forced){ return path + (lang?':'+lang:'') + (forced?':forced':''); }
function setValue(d, val){
  const c=kindOf(OPTS[d]);
  if(c==='named'||c==='toggle'){ V[d].val=val; if(val!=='' && c==='toggle') V[d].on=true; }
  else V[d]=val;
}

// --- export cards and advanced settings
let OPTIONS_CARD=null;   // export card whose options window is open
function exportSummary(d){
  switch(d){
    case 'mkv': return `${String(V.codec_mkv||'').toUpperCase()}`+(NO_BITRATE.includes(V.codec_mkv)?` ${V.bits_mkv} bits`:(V.bitrate_mkv&&V.bitrate_mkv.on?` ${V.bitrate_mkv.val}`:''))+(subCount('mkv')?' · '+subCount('mkv'):'');
    case 'audio': return `${String(V.codec||'').toUpperCase()}`+(NO_BITRATE.includes(V.codec)?` ${V.bits} bits`:(V.bitrate&&V.bitrate.on?` ${V.bitrate.val}`:''));
    case 'subs_output': return 'SRT' + (subCount('srt')?' · '+subCount('srt'):'');
    case 'project': return T((PROJECT_FORMATS[V.project_format]||V.project_format||'').split(' (')[0]) + ' · ' + T(V.project_no_media?'project only':'with its media');
  }
  return '';
}
function renderExports(){
  $('export-cards').innerHTML=EXPORTS.filter(e=>OPTS[e.d]).map(e=>{
    const on=V[e.d].on;
    return `<div class="export-card ${on?'on':''}">
      <div class="export-head" data-card="${e.d}">
        <input type="checkbox" data-on="${e.d}" ${on?'checked':''} aria-label="${esc(T(e.title))}">
        <span class="texts"><span class="title">${esc(T(e.title))}</span><span class="sum">${esc(exportSummary(e.d))}</span></span>
        <button class="more" data-toggle="${e.d}">${T('Options')}</button>
      </div>
    </div>`; }).join('');
  renderOptionsWindow();
}
// options of one output, in their own window (the column is too narrow for them)
function renderOptionsWindow(){
  const e=EXPORTS.find(x=>x.d===OPTIONS_CARD), w=$('options-window');
  if(!e){ w.hidden=true; return; }
  const scroll=$('options-body').scrollTop;
  $('options-title').textContent=T(e.title);
  $('options-enable').innerHTML=`<label class="line"><input type="checkbox" data-on="${e.d}" ${V[e.d].on?'checked':''}> ${esc(T('Export this output'))}</label>`;
  $('options-body').innerHTML=e.opts.filter(d=>OPTS[d]).map(rowHTML).join('');
  for(const d of e.opts) renderControl(d);
  w.hidden=false; $('options-body').scrollTop=scroll;
  for(const d of e.opts){ const f=$('f_'+d); if(f) f.classList.toggle('off', !isActive(d)); }
}
function closeOptionsWindow(){ OPTIONS_CARD=null; $('options-window').hidden=true; }
let TAB=0;
function tabOptions(i){
  if(i<TABS.length) return TABS[i][1];
  const placed=new Set([...TABS.flatMap(t=>t[1]), ...EXPORTS.flatMap(e=>e.opts), ...ON_CARDS, ...HIDDEN]);
  return ORDER.filter(d=>!placed.has(d) && !OPTS[d].positional);
}
function renderTabs(){
  const names=[...TABS.map(t=>t[0])]; if(tabOptions(TABS.length).length) names.push('Other');
  $('tabs').innerHTML=names.map((n,i)=>{
    const dot=tabOptions(i).some(d=>OPTS[d] && isUsed(d));
    return `<button role="tab" data-tab="${i}" class="${i===TAB?'sel':''}" aria-selected="${i===TAB}">${esc(T(n))}${dot?'<span class="dot"></span>':''}</button>`; }).join('');
  $('tab-body').innerHTML=(TABS[TAB]&&TABS[TAB][0]==='Performance'?systemHTML():'')+tabOptions(TAB).filter(d=>OPTS[d]).map(rowHTML).join('');
  for(const d of tabOptions(TAB)) renderControl(d);
  refresh();
}
function advancedChanged(){ return TABS.flatMap(t=>t[1]).concat(tabOptions(TABS.length)).some(d=>OPTS[d] && isUsed(d)); }

// --- command
const OUTPUTS=['mkv','audio','subs_output','project','subs','sub','target_sub','external_subs_only','analysis','analysis_only','mkv_subs','srt_subs'];
function q(s){ s=String(s);   // quoted, trailing backslashes are doubled (otherwise a trailing backslash would escape the quote)
  return /[\s"&|<>^]/.test(s)||s==='' ? '"'+s.replace(/"/g,'\\"').replace(/(\\+)$/,'$1$1')+'"' : s; }
function selectedExports(){ return EXPORTS.filter(e=>OPTS[e.d] && V[e.d].on).map(e=>e.d); }
// mode 'analyse': analysis only; 'export': the selected outputs (from the saved analysis if there is one)
function build(mode){
  const args=[], errors=[];
  // the options of an output go in the command only if that output is chosen (none when only analysing)
  const chosen=mode==='analyse'?[]:selectedExports();
  const unused=new Set(EXPORTS.filter(e=>!chosen.includes(e.d)).flatMap(e=>e.opts));
  for(const d of ['source','target']){ if(!V[d]) errors.push(T(d==='source'?'The source version is missing':'The target version is missing')); else args.push(V[d]); }
  for(const d of ORDER){
    const o=OPTS[d]; if(o.positional || !isActive(d) || !isUsed(d)) continue;
    if(mode==='analyse' && OUTPUTS.includes(d)) continue;
    if(unused.has(d)) continue;
    if(d==='analysis' || d==='analysis_only' || SUB_LISTS[d]) continue;
    const v=V[d];
    switch(kindOf(o)){
      case 'bool': args.push(o.flag); break;
      case 'value': if(String(v).trim()==='') errors.push(T('{0}: empty', T(LABELS[d]||d))); else args.push(o.flag, String(v).trim()); break;
      case 'toggle': if(String(v.val).trim()==='') errors.push(T('{0}: the value is missing', T(LABELS[d]||d))); else args.push(o.flag, String(v.val).trim()); break;
      case 'named': args.push(o.flag); if(String(v.val).trim()) args.push(String(v.val).trim()); break;
      case 'list': for(const x of v){ if(splitSub(x)[0].trim()) args.push(o.flag, x); } break;
    }
  }
  for(const d in SUB_LISTS){   // the subtitles chosen for the MKV and the separate files (all: nothing added)
    if(!OPTS[d] || !chosen.includes(d==='mkv_subs'?'mkv':'subs_output')) continue;
    const c=subChoice(SUB_LISTS[d]); if(c!==null) args.push(OPTS[d].flag, c);
  }
  if(mode==='analyse') args.push(OPTS.analysis_only.flag);
  else if(HAS_ANALYSIS){ args.push(OPTS.analysis.flag); if(V.analysis.on && String(V.analysis.val).trim()) args.push(String(V.analysis.val).trim()); }
  if(mode==='export' && !selectedExports().length) errors.push(T('Choose at least one output'));
  return {args, errors};
}

// --- sync bar
const PHASES={read:'Reading the videos…',video:'Matching the shots…',refine:'Refining the cuts and finding the differences…',audio:'Measuring the audio…',output:'Writing the outputs…'};
let MODEL={fps:null, source_fps:null, duration:0, segments:[], provisional:[], refined:null, differences:[], audio:[], audioFinal:false, cursor:null, phase:null, progress:null, live:false};
function resetModel(){ MARK=null; MODEL={fps:null, source_fps:null, duration:0, segments:[], provisional:[], refined:null, differences:[], audio:[], audioFinal:false, cursor:null, phase:null, progress:null, live:false}; }
// times as timecode, like the editing applications: h:mm:ss:ff counting the nominal frame rate per second
// (non-drop-frame: 23.976 counts 24 frames per second); clock time while the frame rate is not known
function tc(s, fps){
  s=Math.max(0,s||0); fps=fps||MODEL.fps;
  const p2=x=>String(x).padStart(2,'0');
  if(!fps){ const h=Math.floor(s/3600), m=Math.floor(s/60)%60, x=Math.floor(s%60); return `${h}:${p2(m)}:${p2(x)}`; }
  const nom=Math.round(fps), n=Math.floor(s*fps+1e-6), sec=Math.floor(n/nom), f=n%nom;
  return `${Math.floor(sec/3600)}:${p2(Math.floor(sec/60)%60)}:${p2(sec%60)}:${p2(f)}`;
}
function ms(x){ return (x>=0?'+':'')+(x*1000).toFixed(0)+' ms'; }
// zoom: the part of the film shown in the bar, [VIEW.a, VIEW.b] in seconds (null: all of it)
let VIEW=null;
function view(){ const D=MODEL.duration||1; return VIEW ? VIEW : {a:0, b:D}; }
function xOf(t){ const v=view(); return (t-v.a)/(v.b-v.a)*100; }   // % of the lane width
function bar(cls, a, b, title){
  const v=view(); if(b<v.a || a>v.b) return '';
  const l=xOf(Math.max(a,v.a)), r=xOf(Math.min(b,v.b));
  // +1 px: bars that touch do not leave a line of background between them
  return `<div class="bar ${cls}" style="left:${l}%;width:calc(${Math.max(r-l,0)}% + 1px)" title="${esc(title)}"></div>`;
}
// touching ranges of the same kind (and the same offset) as one
function joined(list){
  const out=[];
  for(const x of [...list].sort((p,q)=>p[0]-q[0])){
    const last=out[out.length-1];
    if(last && x[0]-last[1]<0.01 && x[2]===last[2] && x[3]===last[3]) last[1]=Math.max(last[1],x[1]);
    else out.push([...x]);
  }
  return out;
}
// audio lane: where the source audio goes (validated by the waveform or not) and where the target audio stays
// the source audio is validated by the waveform or by the picture (synced picture: its audio is taken as valid)
const MEASURED={waveform:['ok','Source audio, validated by the waveform'], image:['ok','Source audio, validated by the picture'], unverified:['srcaudio','Source audio, not validated']};
// each sync segment as a thin frame over the picture and audio lanes (the lanes look as always underneath):
// the final segments, or while analysing the ones known so far
// three ways to see the bar (remembered): sync (as always), segments (each segment as a block, numbered,
// in both lanes) and overlaid (sync with each segment framed on top)
let VIEW_MODE='sync';
try{ VIEW_MODE=localStorage.getItem('shotsync_view_mode')||'sync'; }catch(e){}
function setViewMode(m){
  VIEW_MODE=m; try{ localStorage.setItem('shotsync_view_mode', m); }catch(e){}
  document.querySelectorAll('#view-mode button').forEach(b=>b.classList.toggle('sel', b.dataset.vm===m));
  $('legend').dataset.vm=m;
  renderTimeline();
}
function knownSegments(){ return MODEL.segments.length? MODEL.segments : (MODEL.refined||MODEL.provisional||[]); }
function segmentLanes(){
  let h='';
  knownSegments().forEach(([a,b,off],i)=>{
    const v=view(); if(b<=v.a || a>=v.b) return;
    const l=xOf(Math.max(a,v.a)), r=xOf(Math.min(b,v.b));
    h+=`<div class="bar ${i%2?'seg-b':'seg-a'}" style="left:${l}%;width:calc(${Math.max(r-l,0)}% + 1px)" title="${esc(`${T('Segment')} ${i+1} · ${tc(a)} – ${tc(b)} · ${T('offset')} ${off.toFixed(3)} s`)}">${i+1}</div>`;
  });
  return h;
}
function renderSegmentBoxes(){
  const el=$('seg-boxes'), D=MODEL.duration;
  const segs=knownSegments();
  if(!D || !segs.length || VIEW_MODE!=='overlay'){ el.innerHTML=''; return; }
  const box=el.getBoundingClientRect(), top=$('lane-picture').getBoundingClientRect(), bottom=$('lane-audio').getBoundingClientRect();
  const v=view(), W=top.width, x0=top.left-box.left, y0=top.top-box.top, h=bottom.bottom-top.top;
  el.innerHTML=segs.filter(([a,b])=>b>v.a && a<v.b).map(([a,b])=>{
    const l=xOf(Math.max(a,v.a))/100*W, r=xOf(Math.min(b,v.b))/100*W;
    return `<div class="seg-box" style="left:${x0+l}px;top:${y0}px;width:${Math.max(r-l,2)}px;height:${h}px"></div>`;
  }).join('');
}
function renderTimeline(){
  const D=MODEL.duration; let pic='', aud='';
  if(D){
    // phase 3 (frame by frame): its best result so far up to the cursor; after the cursor, still the phase 2 one
    const upto=MODEL.refined ? Math.max(MODEL.cursor||0, ...MODEL.refined.map(x=>x[1])) : null;
    if(MODEL.refined) for(const [a,b,off] of MODEL.refined) pic+=bar('provisional',a,b,`${tc(a)} – ${tc(b)} · ${T('offset')} ${off.toFixed(3)} s · ${T('provisional')}`);
    for(const [a0,b,off] of MODEL.provisional){ const a=upto==null?a0:Math.max(a0,upto); if(b>a) pic+=bar('provisional',a,b,`${tc(a0)} – ${tc(b)} · ${T('offset')} ${off.toFixed(3)} s · ${T('provisional')}`); }
    if(MODEL.live && MODEL.phase==='video' && MODEL.open!=null && MODEL.cursor>MODEL.open) pic+=bar('provisional',MODEL.open,MODEL.cursor,`${tc(MODEL.open)} – ${tc(MODEL.cursor)} · ${T('provisional')}`);
    for(const [a,b,off] of MODEL.segments) pic+=bar('ok',a,b,`${tc(a)} – ${tc(b)} · ${T('offset')} ${off.toFixed(3)} s`);
    for(const [a,b,kind] of MODEL.differences) pic+=bar('diff',a,Math.max(b,a+0.04),`${tc(a)} – ${tc(Math.max(b,a+0.04))} · ${T(DIFF_KINDS[kind]||kind)}`);
    for(const [a,b,m] of MODEL.audio) if(m==='unverified') pic+=bar('unverified',a,b,`${tc(a)} – ${tc(b)} · ${T('Range not confirmed')}`);
    // the markers put in the editor, over both lanes
    const v=view();
    for(const [t,text,color] of (MODEL.markers||[])){
      if(t<v.a || t>v.b) continue;
      const mk=`<div class="bar marker" style="left:${xOf(t)}%;background:${esc(color||'#f2c94c')}" title="${esc(`${tc(t)} · ${text||T('Marker')}`)}"></div>`;
      pic+=mk; aud+=mk;
    }
    if(MODEL.audioFinal || MODEL.audio.length){
      let pos=0; const parts=[];
      for(const [a,b,m,A] of [...MODEL.audio].sort((x,y)=>x[0]-y[0])){
        if(MODEL.audioFinal && a-pos>0.02) parts.push([pos,a,'targetaudio',null]);
        const cls=(MEASURED[m]||['ok',m])[0];   // each piece with its own colour: validated (waveform or picture) or not
        parts.push([a,b,cls,Math.round(A*1000)]);
        pos=Math.max(pos,b);
      }
      if(MODEL.audioFinal && D-pos>0.02) parts.push([pos,D,'targetaudio',null]);
      const LABEL={ok:'Source audio, validated', srcaudio:'Source audio, not validated', targetaudio:'Target audio'};
      for(const [a,b,cls,A] of joined(parts))
        aud+=bar(cls,a,b,`${tc(a)} – ${tc(b)} · ${T(LABEL[cls]||cls)}`+(A==null?'':` · ${T('offset')} ${(A/1000).toFixed(3)} s`));
    }
  }
  if(VIEW_MODE==='segments' && D){ pic=aud=segmentLanes(); }
  $('lane-picture').innerHTML=pic; $('lane-audio').innerHTML=aud;
  renderSegmentBoxes();
  renderPlayhead();
  renderMarks();
  $('play').disabled=!MODEL.duration || !HAS_ANALYSIS;
  // where the analysis is now
  const cur=$('cursor');
  let at=null;
  if(MODEL.live && D){
    if(MODEL.phase==='read' && MODEL.progress) at=MODEL.progress.fraction*D;   // reading each video
    else if((MODEL.phase==='video' || MODEL.phase==='refine') && MODEL.cursor!==null) at=MODEL.cursor;
    else if(MODEL.phase==='audio' && MODEL.progress && MODEL.progress.at!=null) at=MODEL.progress.at;
  }
  if(at!==null && (at<view().a || at>view().b)) at=null;
  cur.hidden=at===null;
  if(at!==null){ const lane=$('lane-picture'); cur.style.left=`calc(${xOf(at)/100} * ${lane.clientWidth}px)`; cur.style.top=MODEL.phase==='audio'?'34px':'0'; cur.style.height='28px'; }
  const v=view();
  $('axis').innerHTML=D? [0,0.25,0.5,0.75,1].map(f=>`<span style="left:${f*100}%">${tc(v.a+f*(v.b-v.a))}</span>`).join('') : '';
  $('zoom-reset').disabled=!VIEW;
  // summary
  let txt='';
  if(D && (MODEL.segments.length || MODEL.audio.length)){
    const covered=MODEL.audio.reduce((s,[a,b])=>s+(b-a),0);
    const review=reviewItems().items.filter(x=>x.cls!=='diff').reduce((s,x)=>s+(x.b-x.a),0);
    txt=T('{0} % with source audio · {1} differences · {2} min to review', Math.round(covered/D*100), MODEL.differences.length, (review/60).toFixed(1));
  } else if(!D) txt=T('No analysis yet');
  $('sync-summary').textContent=txt;
  renderReview();
}
// one audio clip per video segment: a clip that the waveform validated somewhere is validated as a whole
// --- what to review: a range validated by the picture OR by the waveform is validated and is not listed
let REVIEW_ALL=false;
function waveformOver(a, b){   // source audio validated by the waveform covers all of [a, b]
  let pos=a;
  for(const [x0,x1,m] of [...MODEL.audio].sort((x,y)=>x[0]-y[0])){
    if(x1<=pos+1e-3) continue;
    if(x0>pos+1e-3 || m!=='waveform') return false;
    pos=x1; if(pos>=b-1e-3) return true;
  }
  return pos>=b-1e-3;
}
function reviewItems(){
  const items=[], hidden=[], fps=MODEL.fps||24, half=0.5/fps;
  // a duration: in frames when it is shorter than a second (0.0 s would look like nothing)
  const dur=s=> s<1 ? T('{0} fr.', Math.max(1, Math.round(s*fps))) : `${s.toFixed(1)} s`;
  for(const [a,b,kind,fsrc] of MODEL.differences){
    const label=T(DIFF_KINDS[kind]||kind), item={a,b,cls:'diff',type:label,what:T('{0} s in the target',(b-a).toFixed(2))};
    const small=(kind==='missing_from_source' || kind==='extra_in_source') && fsrc!=null && Math.max(b-a, fsrc/fps)<=0.5+half;
    // the join of the source audio there may have been moved up to half a second, to the nearest quiet point
    const near=(MODEL.splices||[]).filter(([t])=>t>=Math.min(a,b)-0.5-1/fps && t<=Math.max(a,b)+0.5+1/fps);
    const audible=near.some(([,,sil])=>!sil);
    if(small && audible){ items.push({...item, cls:'audible', type:T('Audible splice'), what:T('{0}: the source audio is spliced at a point that is not silent; listen to it', label)}); continue; }
    // a few frames more or less in the source, covered by source audio that the waveform validated
    if(small && waveformOver(Math.min(a,b)-0.02, Math.max(a,b)+0.02)){ hidden.push(item); continue; }
    items.push(item);
  }
  const merged=[];
  for(const [a,b,m] of [...MODEL.audio].sort((x,y)=>x[0]-y[0])){
    if(m==='waveform') continue;
    const last=merged[merged.length-1];
    if(last && last.m===m && a-last.b<0.05) last.b=b; else merged.push({a,b,m});
  }
  for(const x of merged){
    if(x.m==='unverified') items.push({a:x.a,b:x.b,cls:'unverified',type:T('Range not confirmed'),
      what:T('Neither the picture nor the audio confirm it; same offset as around it ({0})', dur(x.b-x.a))});
    else hidden.push({a:x.a,b:x.b,cls:x.m,type:T('Picture only'),what:T('Synced picture; nothing in common in the audio to measure ({0})', dur(x.b-x.a))});
  }
  return {items:items.sort((x,y)=>x.a-y.a), hidden:hidden.sort((x,y)=>x.a-y.a)};
}
function renderReview(){
  const r=MODEL.audioFinal||MODEL.segments.length ? reviewItems() : {items:[], hidden:[]};
  const list = REVIEW_ALL ? [...r.items, ...r.hidden.map(x=>({...x, validated:true}))].sort((x,y)=>x.a-y.a) : r.items;
  $('review-count').innerHTML = (r.items.length? esc(T('{0} points',r.items.length)) : '')
    + (r.hidden.length? ` · <a href="#" id="review-all">${esc(T(REVIEW_ALL?'{0} validated ones shown · Hide':'{0} validated ones hidden · Show', r.hidden.length))}</a>` : '');
  const ra=$('review-all'); if(ra) ra.onclick=e=>{ e.preventDefault(); REVIEW_ALL=!REVIEW_ALL; renderReview(); };
  $('review-list').innerHTML=list.length? list.slice(0,400).map((x,i)=>`<div class="review-row${x.validated?' validated':''}" data-a="${x.a}" data-b="${x.b}"><span class="when">${tc(x.a)}</span><span>${esc(x.what)}</span><span class="chip ${x.validated?'ok':x.cls}">${esc(x.validated?T('Validated'):x.type)}</span>
    <span class="acts"><button data-see="${(x.a+x.b)/2}">${T('See')}</button><button data-hear="${x.a}">${T('Listen')}</button></span></div>`).join('')
    : `<div class="empty">${T(MODEL.duration?'Nothing to review':'The points to review will appear here after the analysis')}</div>`;
}
function applyEvent(e){
  switch(e.kind){
    case 'start': { const keep=MODEL.live; resetModel(); MODEL.live=keep; MODEL.duration=e.duration; MODEL.fps=e.fps||null; MODEL.source_fps=e.source_fps||null; VIEW=null; break; }
    case 'phase': MODEL.phase=e.name; MODEL.progress=null; if(e.name==='refine') MODEL.cursor=0; break;
    case 'progress': MODEL.progress=e; break;
    case 'video_position': MODEL.cursor=e.at; MODEL.open=e.open; break;
    case 'video_segment': MODEL.provisional.push(e.segment); break;
    case 'video_live': MODEL.refined=e.segments; MODEL.cursor=e.at; break;
    case 'video': MODEL.segments=e.segments; MODEL.differences=e.differences; MODEL.provisional=[]; MODEL.refined=null; break;
    case 'audio': MODEL.audio=e.ranges; MODEL.audioFinal=!!e.final; break;
  }
}
async function loadSavedModel(){
  if(running) return;
  try{
    const j=await (await fetch(`/api/analysis_data?path=${encodeURIComponent(analysisPathValue())}&target=${encodeURIComponent(V.target||'')}&source=${encodeURIComponent(V.source||'')}`)).json();
    resetModel();
    if(j.ok){ MODEL.fps=j.fps; MODEL.source_fps=j.source_fps; MODEL.duration=j.duration; MODEL.segments=j.segments; MODEL.differences=j.differences; MODEL.audio=j.audio; MODEL.markers=j.markers||[]; MODEL.splices=j.splices||[]; MODEL.audioFinal=true; }
    if(typeof editorData==='function') editorData(j);
  }catch(e){ resetModel(); if(typeof editorData==='function') editorData(null); }
  renderTimeline();
}

// --- saved analysis
let HAS_ANALYSIS=false, ANALYSIS_INFO=null;
function analysisPathValue(){ return (V.analysis && V.analysis.on && V.analysis.val) || ''; }
async function checkAnalysis(){
  HAS_ANALYSIS=false; ANALYSIS_INFO=null;
  if(V.target){
    try{
      const j=await (await fetch(`/api/analysis?path=${encodeURIComponent(analysisPathValue())}&target=${encodeURIComponent(V.target||'')}&source=${encodeURIComponent(V.source||'')}`)).json();
      HAS_ANALYSIS=!!j.ok; ANALYSIS_INFO=j;
    }catch(e){}
  }
  updateSubtitle(); refresh(); loadSavedModel();
}
function updateSubtitle(){
  const name=V.target? V.target.split(/[\\/]/).pop() : '';
  $('subtitle').textContent = !V.target ? T('Choose the two versions') :
    HAS_ANALYSIS ? (ANALYSIS_INFO.source ? T('{0} · analysis saved {1} (source: {2})', name, ANALYSIS_INFO.date, ANALYSIS_INFO.source) : T('{0} · analysis saved {1}', name, ANALYSIS_INFO.date))
      : T('{0} · not analysed yet', name);
}

// --- general refresh
function refresh(){
  for(const d of ORDER){ const f=$('f_'+d); if(f) f.classList.toggle('off', !isActive(d)); }
  const exp=build('export'), ana=build('analyse');
  const n=selectedExports().length;
  $('export-run').textContent = n===0 ? T('Choose what to export') : HAS_ANALYSIS ? T(n===1?'Export 1 item':'Export {0} items', n) : T(n===1?'Analyse and export 1 item':'Analyse and export {0} items', n);
  $('export-run').disabled = exp.errors.length>0 || running;
  $('analyze').textContent = T(HAS_ANALYSIS?'Analyse again':'Analyse');
  $('analyze').disabled = ana.errors.length>0 || running;
  $('cmd').textContent=[PYTHON, PROGRAM].concat((n?exp:ana).args).map(q).join(' ');
  $('errors').textContent=(n?exp:ana).errors.join(' · ');
  $('log-dot').hidden=!$('errors').textContent;   // a red dot on the log button when the command has errors
  $('advanced-dot').hidden=!advancedChanged();
  save();
}
function save(){ try{ localStorage.setItem('shotsync', JSON.stringify(V)); }catch(e){} sendPerformance(); }
// --- Performance: what this computer has, and the settings for what the window itself decodes (preview, editor)
let SYS={processors:0, auto_threads:0, gpus:[], decoders:[], cuda:null, ready:false}, PERF_SENT='';
function threadsText(v){ v=+v||0; return v>0 ? String(v) : T('Automatic ({0})', SYS.auto_threads||'…'); }
function sendPerformance(){
  if(!('hw_decode' in V)) return;
  const b=JSON.stringify({hw_decode:V.hw_decode, threads:V.threads}); if(b===PERF_SENT) return; PERF_SENT=b;
  fetch('/api/performance',{method:'POST',body:b}).catch(()=>{});
}
function systemHTML(){
  const hw=(SYS.decoders||[]).filter(x=>!['vulkan','opencl'].includes(x));
  const cuda = SYS.cuda===null ? T('checking…') : (SYS.cuda ? T('available ({0})', SYS.cuda) : T('not available (needs an NVIDIA card and CuPy)'));
  const rows=[[T('Graphics card'), (SYS.gpus||[]).join(' · ')||(SYS.ready?T('not found'):T('checking…'))],
    [T('Hardware decoders'), hw.join(', ')||(SYS.ready?T('none'):T('checking…'))],
    [T('CUDA calculations'), cuda],
    [T('Logical processors'), `${SYS.processors||'…'} · ${T('automatic: {0} threads', SYS.auto_threads||'…')}`]];
  let addon='';   // the optional CUDA component (only offered with an NVIDIA card on Windows or Linux)
  if(SYS.ready && SYS.cuda_addon) addon=`<div class="addon"><span>${esc(T('CUDA component installed in the program folder.'))}</span><button data-cuda="remove">${esc(T('Remove'))}</button></div>`;
  else if(SYS.ready && SYS.cuda_offer && !SYS.cuda) addon=`<div class="addon"><span>${esc(T('Optional component for NVIDIA cards: measures the audio and compares the signatures on the graphics card. Download of about 1.3 GB.'))}</span><button data-cuda="install">${esc(T('Install CUDA acceleration'))}</button></div>`;
  return `<div class="sysinfo">${rows.map(r=>`<div><span>${esc(r[0])}</span><span>${esc(r[1])}</span></div>`).join('')}${addon}</div>`;
}
let CUDA_JOB=false;
// confirmation in the program's own dialog: resolves true (confirm button) or false (Cancel, Escape, outside)
function confirmDialog(title, text, okLabel){
  return new Promise(resolve=>{
    const w=$('confirm-window'), ok=$('confirm-ok'), cancel=$('confirm-cancel');
    $('confirm-title').textContent=title; $('confirm-text').textContent=text; ok.textContent=okLabel; cancel.textContent=T('Cancel');
    const done=v=>{ w.hidden=true; ok.onclick=cancel.onclick=w.onclick=null; document.removeEventListener('keydown', key, true); resolve(v); };
    const key=e=>{ if(e.key==='Escape'){ e.stopPropagation(); e.preventDefault(); done(false); } else if(e.key==='Enter'){ e.stopPropagation(); e.preventDefault(); done(true); } };
    ok.onclick=()=>done(true); cancel.onclick=()=>done(false); w.onclick=e=>{ if(e.target===w) done(false); };
    document.addEventListener('keydown', key, true);
    w.hidden=false; ok.focus();
  });
}
async function cudaComponent(action){
  const ask = action==='install'
    ? [T('Install CUDA acceleration'), T('ShotSync will download CuPy and the NVIDIA CUDA libraries (about 1.3 GB, 2.5 GB once installed) into the program folder. The progress is shown in the log.'), T('Download and install')]
    : [T('Remove the CUDA component'), T('The CUDA component will be deleted from the program folder. The calculations will be done on the processor.'), T('Remove')];
  if(!await confirmDialog(...ask)) return;
  const j=await (await fetch('/api/cuda',{method:'POST',body:JSON.stringify({action, lang:LANG})})).json();
  if(!j.ok) return toast(j.error||T('Could not run'), 5000);
  if(action==='install'){ CUDA_JOB=true; lines=[]; since=0; eventsSince=0; $('log').textContent=''; startPolling(); toast(T('Installing the CUDA component… The progress is in the log.'), 6000); }
  else loadSystem(true);
}
async function loadSystem(refresh){
  try{ SYS=await (await fetch('/api/system'+(refresh?'?refresh=1':''))).json(); }catch(e){ return; }
  if($('drawer').hidden===false) renderTabs();
  if(!SYS.ready) setTimeout(loadSystem, 1500);
}
function loadSaved(){
  let g=null;
  try{ g=JSON.parse(localStorage.getItem('shotsync')||'null');
    if(g) for(const k in g){ if(k in V && typeof g[k]===typeof V[k]) V[k]=g[k]; } }catch(e){}
  if('subs' in V) V.subs=false;   // no longer chosen by hand (an old saved value would add an output)
  if('external_subs_only' in V) V.external_subs_only=false;   // replaced by the lists of each output
  if(!V.subs_off || !Array.isArray(V.subs_off.mkv) || !Array.isArray(V.subs_off.srt)) V.subs_off={mkv:[], srt:[]};
  // the default of the pitch changed to "with correction": a value saved before that is not kept (once)
  if(!(g && g.pitch_default_keep)) V.pitch='keep';
  V.pitch_default_keep=true;
  // the default priority changed to normal: a value saved before that is not kept (once)
  if('priority' in V && !(g && g.priority_default_normal)) V.priority='normal';
  V.priority_default_normal=true;
}
// the program always writes in English (its log); the progress labels shown in the status line are translated
// here with the program's own translations (locale/<language>.json), also those with values in them
let PROGRAM_TEXTS={}, PROGRAM_PATTERNS=[];
async function loadProgramTexts(){
  PROGRAM_TEXTS={}; PROGRAM_PATTERNS=[];
  if(LANG==='en') return;
  try{ PROGRAM_TEXTS=await (await fetch('/api/program_texts?lang='+LANG)).json(); }catch(e){ return; }
  for(const k in PROGRAM_TEXTS){
    if(!/\{\d+(:[^}]*)?\}/.test(k)) continue;
    const order=[]; const re=k.trim().replace(/[.*+?^$()|[\]\\]/g,'\\$&').replace(/\\?\{(\d+)(:[^}]*)?\\?\}/g,(m,n)=>{ order.push(+n); return '(.+?)'; });
    PROGRAM_PATTERNS.push({re:new RegExp('^'+re+'$'), order, out:PROGRAM_TEXTS[k].trim()});
  }
}
function programText(text){
  const t=String(text||'').trim();
  if(PROGRAM_TEXTS[t]) return PROGRAM_TEXTS[t].trim();
  for(const p of PROGRAM_PATTERNS){
    const m=t.match(p.re); if(!m) continue;
    const vals={}; p.order.forEach((n,i)=>vals[n]=m[i+1]);
    return p.out.replace(/\{(\d+)(:[^}]*)?\}/g,(x,n)=>vals[n]!==undefined?vals[n]:x);
  }
  return t;
}
function toast(t, ms_=2500){ const a=$('toast'); a.textContent=t; a.style.display='block'; clearTimeout(toast.t); toast.t=setTimeout(()=>a.style.display='none', ms_); }

// --- videos
async function videoInfo(d){
  const el=$('i_'+d), img=$('thumb-'+d); INFO[d]=null;
  if(!V[d]){ el.textContent=''; img.removeAttribute('src'); renderControl(d+'_track'); if(d==='source') renderControl('sub'); return; }
  try{
    const j=await (await fetch('/api/probe?path='+encodeURIComponent(V[d])+'&lang='+LANG)).json();
    if(j.error) throw new Error(j.error);
    INFO[d]=j;
    const v=j.video||{};
    el.innerHTML=`<b>${esc(v.codec||'?')}</b> · ${v.width||'?'}×${v.height||'?'} · ${v.fps||'?'} fps · ${tc(j.duration)} · ${T(j.audio.length===1?'1 audio':'{0} audio tracks',j.audio.length)} · ${T(j.subs===1?'1 subtitle':'{0} subtitles',j.subs)}`;
    el.title=el.textContent;   // the whole line, if it does not fit
    img.src='/api/thumb?path='+encodeURIComponent(V[d]);
  }catch(e){ el.innerHTML=`<span style="color:var(--bad)">${esc(T('Cannot read: {0}', e.message))}</span>`; img.removeAttribute('src'); }
  renderControl(d+'_track');
  if(d==='source'){ renderControl('sub'); renderExports(); }
  refresh();
}
const PREVIOUS_VIDEO={};
function videoChanged(d){
  const value=(V[d]||'').trim();
  if(PREVIOUS_VIDEO[d]===undefined){ PREVIOUS_VIDEO[d]=value; return; }
  if(value===PREVIOUS_VIDEO[d]) return;
  PREVIOUS_VIDEO[d]=value;
  const k=d+'_track';
  if(OPTS[k] && JSON.stringify(V[k])!==JSON.stringify(initialValue(OPTS[k]))){ V[k]=initialValue(OPTS[k]); toast(T('{0}: back to the default value', T(LABELS[k]))); }
  if(d==='source' && OPTS.audio_language) V.audio_language=initialValue(OPTS.audio_language);
  if(V.analysis && (V.analysis.on || String(V.analysis.val).trim())) V.analysis={on:false, val:''};
  checkAnalysis();
}

// --- events
document.addEventListener('input', e=>{
  const t=e.target;
  if(t.dataset.li){ const d=t.dataset.li, i=+t.dataset.i; const [r,lang,f]=splitSub(V[d][i]);
    const n={path:r,lang,forced:f}; n[t.dataset.k]= t.type==='checkbox'? t.checked : t.value.trim();
    V[d][i]=joinSub(n.path,n.lang,n.forced); refresh(); return; }
  if(t.dataset.inv){ V[t.dataset.inv]=!t.checked; renderExports(); refresh(); return; }
  if(t.dataset.subsel){ const w=t.dataset.subsel, k=t.dataset.key, off=V.subs_off[w]=(V.subs_off[w]||[]).filter(x=>x!==k);
    if(!t.checked) off.push(k); renderExports(); refresh(); return; }
  if(t.dataset.on){ V[t.dataset.on].on=t.checked;
    if(EXPORT_MAIN.includes(t.dataset.on)){ if(t.dataset.on==='project') updateProjectPath(); renderExports(); }
    else renderControl(t.dataset.on);
    if(t.dataset.on==='analysis') checkAnalysis();
    refresh(); return; }
  const d=t.dataset.d; if(!d) return;
  if(t.type==='checkbox') V[d]=t.checked; else setValue(d, t.value);
  if(d==='threads' && $('threads_out')) $('threads_out').textContent=threadsText(V[d]);
  if(t.tagName==='SELECT' || t.type==='checkbox'){ renderControl(d); if(EXPORTS.some(x=>x.opts.includes(d))) renderExports(); if($('drawer').hidden===false) renderTabs(); }
  if(d==='project_format') updateProjectPath();
  refresh();
});
document.addEventListener('change', e=>{
  const t=e.target, d=t.dataset.d;
  if(d && OPTS[d] && ['value','named','toggle'].includes(kindOf(OPTS[d])) && t.tagName!=='SELECT') renderControl(d);
  if(d==='source'||d==='target'){ videoInfo(d); videoChanged(d); }
  if(d==='target'){ updateProjectPath(); }
  if(d==='analysis') checkAnalysis();
});
document.addEventListener('click', async e=>{
  const t=e.target.closest('button,[data-card]'); if(!t) return;
  if(t.dataset.toggle){ e.stopPropagation(); OPTIONS_CARD=t.dataset.toggle; renderOptionsWindow(); return; }
  if(t.dataset.card && e.target.tagName!=='INPUT' && !e.target.closest('button')){ const d=t.dataset.card; V[d].on=!V[d].on; if(d==='project') updateProjectPath(); renderExports(); refresh(); return; }
  if(t.dataset.reset){ const d=t.dataset.reset; V[d]=String(OPTS[d].default); renderControl(d); refresh(); if(d==='project_format') updateProjectPath(); }
  else if(t.dataset.remove){ V[t.dataset.remove].splice(+t.dataset.i,1); renderControl(t.dataset.remove); renderExports(); refresh(); }
  else if(t.dataset.pick){ await choose(t.dataset.pick); }
  else if(t.dataset.tab){ TAB=+t.dataset.tab; renderTabs(); }
  else if(t.dataset.cuda){ await cudaComponent(t.dataset.cuda); }
  else if(t.dataset.see){ showFrames(+t.dataset.see); }
  else if(t.dataset.hear){ MARK=+t.dataset.hear; renderMarks(); play(MARK); }
});
async function choose(d){
  let type=DIALOGS[d];
  if(d==='audio'){ const ext={wav:'.wav',flac:'.flac',ac3:'.ac3',eac3:'.eac3',aac:'.m4a',opus:'.opus',mp3:'.mp3'}[V.codec]||'.wav'; type='save:'+ext; }
  const current = typeof V[d]==='string' ? V[d] : (V[d]&&V[d].val) || V.target || V.source || '';
  let initial = current;
  if(type.startsWith('save') && !current && V.target) initial=V.target.replace(/\.[^.\\/]+$/,'')+'.synced'+type.split(':')[1];
  try{
    const j=await (await fetch('/api/choose',{method:'POST',body:JSON.stringify({type,initial,lang:LANG})})).json();
    if(j.error) return toast(j.error, 5000);
    if(!j.path) return;
    if(kindOf(OPTS[d])==='list'){ V[d].push(j.path); renderExports(); } else setValue(d, j.path);
    renderControl(d);
    if(d==='source'||d==='target'){ videoInfo(d); videoChanged(d); }
    if(d==='target') updateProjectPath();
    if(d==='sub') renderControl('sub');
    if(d==='analysis'){ V.analysis.on=true; renderControl(d); checkAnalysis(); }
    refresh();
  }catch(err){ toast(T('The dialog could not be opened: {0}', err.message), 5000); }
}
// Project path: filled in automatically with '<target folder>\<FORMAT>\' (with the trailing slash, so that the
// program treats it as a folder). Until it is changed by hand, it follows the format and the target video.
const FORMAT_FOLDERS={fcp7xml:'FCP7XML',fcpxml:'FCPXML',otio:'OTIO',aaf:'AAF'};
let AUTO_PROJECT=null;
function autoProjectPath(fmt){
  const d=String(V.target||'').trim(); const i=Math.max(d.lastIndexOf('\\'),d.lastIndexOf('/'));
  if(!d || i<0 || !FORMAT_FOLDERS[fmt]) return '';
  return d.slice(0,i+1)+FORMAT_FOLDERS[fmt]+d[i];
}
function isAutoPath(v){
  const strip=x=>String(x||'').trim().replace(/[\\/]+$/,'');
  v=strip(v);
  if(v==='' || v===strip(AUTO_PROJECT)) return true;
  const d=String(V.target||'').trim(), i=Math.max(d.lastIndexOf('\\'),d.lastIndexOf('/'));
  return i>=0 && Object.values(FORMAT_FOLDERS).some(n=>v===d.slice(0,i+1)+n);
}
function updateProjectPath(){
  if(!V.project || typeof V.project!=='object') return;
  const auto=autoProjectPath(V.project_format);
  if(!auto || !isAutoPath(V.project.val)) return;
  V.project.val=auto; AUTO_PROJECT=auto;
  renderControl('project'); save();
}

// --- See and Listen
function openModal(title, html, cls=''){ $('modal-title').textContent=title; $('modal-body').innerHTML=html; $('modal').querySelector('.modal-panel').className='modal-panel '+cls; $('modal').hidden=false; }
function closeModal(){ $('modal').hidden=true; $('modal-body').innerHTML=''; }
// the frames window always has the same layout: two boxes of the same size (16:9) side by side, source on
// the left and target on the right, each picture fitted inside its box and centred, and a line for the note;
// so one window can be compared with another and the two pictures with each other
function framesHTML(src, dst, note){
  const box=(label, x)=>`<figure><div class="box">${x.img? `<img src="${x.img}" alt="">` : `<span>${esc(x.text||'')}</span>`}</div>`
    + `<figcaption><b>${label}</b>${x.when? ' · '+x.when : ''}</figcaption></figure>`;
  return `<div class="frames">${box(T('SOURCE'), src)}${box(T('TARGET'), dst)}</div><p class="note">${note||''}</p>`;
}
async function showFrames(t){
  openModal(T('Frames at {0}', tc(t)), framesHTML({text:T('Loading…')}, {text:T('Loading…')}), 'frames-window');
  try{
    const j=await (await fetch(`/api/frames?source=${encodeURIComponent(V.source)}&target=${encodeURIComponent(V.target)}&t=${t}&analysis=${encodeURIComponent(analysisPathValue())}`)).json();
    if(j.error) throw new Error(j.error);
    $('modal-body').innerHTML=framesHTML(
      j.source? {img:j.source, when:tc(j.source_t, MODEL.source_fps)} : {text:T('no source frame')},
      j.target? {img:j.target, when:tc(j.t)} : {text:T('the target frame could not be read'), when:tc(j.t)},
      j.source && !j.inside ? T('This part of the target is not synced with the source. The source picture is only a guide.') : '');
  }catch(e){ $('modal-body').innerHTML=framesHTML({text:''}, {text:''}, esc(T('Cannot read: {0}', e.message))); }
}
// preview: the preview window of the program plays the synced film from the original files
// to jump (clicking the bar, the buttons, or Listen in the list)
let PLAYER_POLL=null, PLAYHEAD=null;
async function play(t){
  if(!V.target) return;
  try{
    const j=await (await fetch('/api/play',{method:'POST',body:JSON.stringify({source:V.source, target:V.target,
      analysis:analysisPathValue(), t:Math.max(0,t), pitch:V.pitch||'keep', silent_gaps:!!V.silent_gaps, lang:LANG})})).json();
    if(!j.ok) return toast(j.error||T('The preview could not be started'), 6000);
    PLAYHEAD=Math.max(0,t); renderPlayhead(); pollPlayer();
  }catch(e){ toast(T('Cannot read: {0}', e.message), 6000); }
}
async function playJump(delta){ try{ await fetch('/api/play_jump',{method:'POST',body:JSON.stringify({delta})}); }catch(e){} }
function pollPlayer(){
  if(PLAYER_POLL) return;
  PLAYER_POLL=setInterval(async()=>{
    let j={running:false};
    try{ j=await (await fetch('/api/player')).json(); }catch(e){}
    PLAYHEAD=j.running? j.pos : null;
    if(!j.running){ clearInterval(PLAYER_POLL); PLAYER_POLL=null; MARK=null; renderMarks(); }   // the preview window closed: the marker goes too
    renderPlayhead();
  }, 400);
}
// start marker of the preview (placed with a click on the bar) and the line that follows the mouse
let MARK=null, HOVER=null;
function placeLine(el, t, label){
  const v=view();
  if(t==null || !MODEL.duration || t<v.a || t>v.b){ el.hidden=true; return; }
  const box=el.parentElement.getBoundingClientRect(), r=$('lane-picture').getBoundingClientRect(), bottom=$('lane-audio').getBoundingClientRect();
  el.style.left=(r.left-box.left+xOf(t)/100*r.width)+'px'; el.style.top=(r.top-box.top)+'px'; el.style.height=(bottom.bottom-r.top)+'px';
  el.querySelector('span').textContent=label;
  // the label stays inside the bar near the edges
  el.classList.toggle('at-left', xOf(t)<6); el.classList.toggle('at-right', xOf(t)>94);
  el.hidden=false;
}
function renderMarks(){
  placeLine($('mark'), MARK, MARK==null?'':tc(MARK));
  placeLine($('hoverline'), HOVER, HOVER==null?'':tc(HOVER));
  $('play').textContent=T('Preview');
  if(typeof edDraw==='function') edDraw();
}
function renderPlayhead(){
  const on=PLAYHEAD!=null;
  for(const id of ['play-back','play-fwd','play-fwd60']) $(id).disabled=!on;
  const el=$('playhead'), v=view();
  if(!on || !MODEL.duration || PLAYHEAD<v.a || PLAYHEAD>v.b){ el.hidden=true; return; }
  const lane=$('lane-picture'), box=el.parentElement.getBoundingClientRect(), r=lane.getBoundingClientRect(), bottom=$('lane-audio').getBoundingClientRect();
  el.style.left=(r.left-box.left+xOf(PLAYHEAD)/100*r.width)+'px'; el.style.top=(r.top-box.top)+'px'; el.style.height=(bottom.bottom-r.top)+'px';
  el.title=tc(PLAYHEAD);
  el.hidden=false;
}
$('modal-close').onclick=closeModal;
$('modal').addEventListener('click', e=>{ if(e.target===$('modal')) closeModal(); });
$('advanced-open').onclick=()=>{ $('drawer').hidden=false; renderTabs(); };
$('drawer-close').onclick=()=>{ $('drawer').hidden=true; };
$('drawer').addEventListener('click', e=>{ if(e.target===$('drawer')) $('drawer').hidden=true; });

// --- running
let running=false, since=0, eventsSince=0, lines=[], poller=null, jobId=null, ANALYSED=false;
function collapse(incoming){
  const step=l=>l.includes('%') ? l.split(':')[0] : null;
  for(const l of incoming){ const u=lines[lines.length-1]; if(u!==undefined && step(l) && step(l)===step(u)) lines[lines.length-1]=l; else lines.push(l); }
}
function setStatus(t, cl=''){ const e=$('status'); e.textContent=t; e.className=cl; }
async function launch(mode){
  const a=build(mode);
  if(a.errors.length) return toast(a.errors.join(' · '), 5000);
  ANALYSED = mode==='analyse' || !HAS_ANALYSIS;
  $('cmd').textContent=[PYTHON, PROGRAM].concat(a.args).map(q).join(' ');
  const j=await (await fetch('/api/run',{method:'POST',body:JSON.stringify({args:a.args,lang:LANG})})).json();
  if(!j.ok) return toast(j.error||T('Could not run'), 5000);
  lines=[]; since=0; eventsSince=0; $('log').textContent='';
  if(ANALYSED){ resetModel(); renderTimeline(); }
  startPolling();
}
function startPolling(){
  running=true; MODEL.live=true; $('cancel').disabled=false; setStatus(T('Running…'),'running'); refresh();
  clearInterval(poller); poller=setInterval(poll, 400);
}
$('analyze').onclick=()=>launch('analyse');
$('export-run').onclick=()=>launch('export');
$('cancel').onclick=()=>fetch('/api/cancel',{method:'POST',body:JSON.stringify({lang:LANG})});
$('copy').onclick=async()=>{ try{ await navigator.clipboard.writeText($('cmd').textContent); toast(T('Command copied')); }catch(e){ toast(T('Could not copy')); } };
$('reset').onclick=()=>{ const a=V.source, n=V.target; for(const d of ORDER) V[d]=initialValue(OPTS[d]); V.subs_off={mkv:[], srt:[]}; V.source=a; V.target=n; renderAll(); };
async function poll(){
  let j; try{ j=await (await fetch(`/api/log?since=${since}&events_since=${eventsSince}`)).json(); }catch(e){ return; }
  if(jobId!==null && j.id!==jobId){ since=0; eventsSince=0; lines=[]; }
  jobId=j.id;
  if(j.lines.length){
    collapse(j.lines); since=j.total;
    const el=$('log'), atBottom=el.scrollTop+el.clientHeight>=el.scrollHeight-30;
    el.textContent=lines.join('\n'); if(atBottom) el.scrollTop=el.scrollHeight;
  }
  if(j.events && j.events.length){
    for(const ev of j.events) applyEvent(ev);
    eventsSince=j.events_total; renderTimeline();
  }
  if(running){
    if(MODEL.progress && MODEL.progress.fraction<1) setStatus(`${programText(MODEL.progress.label)} · ${Math.round(MODEL.progress.fraction*100)} %`,'running');
    else if(PHASES[MODEL.phase]) setStatus(T(PHASES[MODEL.phase]),'running');
  }
  if(!j.running && j.code!==null){
    clearInterval(poller); running=false; MODEL.live=false; $('cancel').disabled=true;
    if(j.code===0) setStatus(T('Finished'),'ok'); else setStatus(T('Finished with an error (code {0})', j.code),'bad');
    renderTimeline();
    if(CUDA_JOB){ CUDA_JOB=false; toast(T(j.code===0?'CUDA component installed.':'The CUDA component could not be installed: see the log.'), 6000); loadSystem(true); return; }
    await checkAnalysis();
  }
}

// --- page language
function applyLanguage(){
  $('html').lang=LANG;
  document.querySelectorAll('[data-t]').forEach(el=>{ el.textContent=T(el.dataset.t); });
  document.querySelectorAll('[data-tt]').forEach(el=>{ el.title=T(el.dataset.tt); el.setAttribute('aria-label', T(el.dataset.tt)); });
  document.querySelectorAll('#language button').forEach(b=>b.classList.toggle('sel', b.dataset.lang===LANG));
}
async function setLanguage(l){
  if(l===LANG) return;
  LANG=l; try{ localStorage.setItem('shotsync_lang', l); }catch(e){}
  applyLanguage(); loadProgramTexts();
  try{   // the help of each option comes from the program itself, in the chosen language
    const j=await (await fetch('/api/options?lang='+LANG)).json();
    for(const o of (j.options||[])) if(OPTS[o.dest]) OPTS[o.dest].help=o.help;
  }catch(e){}
  renderAll();
  for(const d of ['source','target']) if(V[d]) videoInfo(d);
  updateSubtitle();
  if(!running && $('status').className) setStatus('', '');
}
$('language').addEventListener('click', e=>{ const b=e.target.closest('button'); if(b) setLanguage(b.dataset.lang); });

function renderAll(){
  for(const d of ON_CARDS) renderControl(d);
  renderExports();
  if(!$('drawer').hidden) renderTabs();
  renderTimeline();
  refresh();
}
window.addEventListener('resize', ()=>{ renderTimeline(); hideHighlight(); });
// a row of "To review" under the mouse: its range is marked on the sync bar
function showHighlight(a, b){
  const D=MODEL.duration, h=$('highlight'); if(!D) return;
  const v=view(); if(b<v.a || a>v.b){ h.hidden=true; return; }
  // the same position and width as the bars of that range (see bar()), measured on the lanes themselves; the
  // 2 px frame goes around it, so what is inside the frame is exactly the range
  const box=$('highlight').parentElement.getBoundingClientRect();
  const top=$('lane-picture').getBoundingClientRect(), bottom=$('lane-audio').getBoundingClientRect();
  const W=top.width, l=xOf(Math.max(a,v.a))/100*W, w=(xOf(Math.min(b,v.b))-xOf(Math.max(a,v.a)))/100*W+1;
  h.style.left=(top.left-box.left+l-2)+'px'; h.style.width=(w+4)+'px';
  h.style.top=(top.top-box.top-2)+'px'; h.style.height=(bottom.bottom-top.top+4)+'px';
  h.hidden=false;
}
// zoom: mouse wheel over the bar (around the pointer) or the buttons; drag to move
const MIN_SPAN=2;   // seconds shown at most zoom
function zoomAt(t, factor){
  const D=MODEL.duration; if(!D) return;
  const v=view(); let span=Math.min(D, Math.max(MIN_SPAN, (v.b-v.a)*factor));
  let a=t-(t-v.a)*(span/(v.b-v.a)); a=Math.max(0, Math.min(D-span, a));
  VIEW = span>=D-1e-6 ? null : {a, b:a+span};
  renderTimeline();
}
const LANES=$('sync').querySelector('.lanes');
function timeAtX(clientX){ const r=$('lane-picture').getBoundingClientRect(), v=view(); return v.a+(clientX-r.left)/r.width*(v.b-v.a); }
LANES.addEventListener('wheel', e=>{ if(!MODEL.duration) return; e.preventDefault(); zoomAt(timeAtX(e.clientX), e.deltaY<0 ? 0.8 : 1.25); }, {passive:false});
// a click (without moving the mouse) on the bar places the start marker of the preview; dragging moves the
// view when zoomed in; the mouse wheel and the buttons zoom
let CLICK=null, DRAG=null;
function laneTime(clientX){
  const r=$('lane-picture').getBoundingClientRect();
  if(clientX<r.left-2 || clientX>r.right+2) return null;
  return Math.max(0, Math.min(MODEL.duration, timeAtX(clientX)));
}
LANES.addEventListener('mousedown', e=>{
  if(e.button!==0) return;
  CLICK={x:e.clientX, y:e.clientY};
  if(VIEW){ DRAG={x:e.clientX, v:{...VIEW}}; }
  e.preventDefault();
});
window.addEventListener('mousemove', e=>{
  if(!DRAG) return;
  if(Math.abs(e.clientX-DRAG.x)>4) LANES.classList.add('dragging');
  const D=MODEL.duration, w=$('lane-picture').getBoundingClientRect().width, span=DRAG.v.b-DRAG.v.a;
  let a=DRAG.v.a-(e.clientX-DRAG.x)/w*span; a=Math.max(0, Math.min(D-span, a));
  VIEW={a, b:a+span}; renderTimeline();
});
window.addEventListener('mouseup', e=>{
  const c=CLICK; CLICK=null; DRAG=null; LANES.classList.remove('dragging');
  if(!c || Math.abs(e.clientX-c.x)>4 || Math.abs(e.clientY-c.y)>4 || !MODEL.duration || !LANES.contains(e.target)) return;
  const t=laneTime(e.clientX);
  if(t!=null){ MARK=t; renderMarks(); }
});
// the line that follows the mouse, with the time of that point
LANES.addEventListener('mousemove', e=>{ HOVER= MODEL.duration ? laneTime(e.clientX) : null; renderMarks(); });
LANES.addEventListener('mouseleave', ()=>{ HOVER=null; renderMarks(); });
document.querySelectorAll('#view-mode button').forEach(b=>b.onclick=()=>setViewMode(b.dataset.vm));
$('zoom-in').onclick=()=>{ const v=view(); zoomAt((v.a+v.b)/2, 0.5); };
$('zoom-out').onclick=()=>{ const v=view(); zoomAt((v.a+v.b)/2, 2); };
$('zoom-reset').onclick=()=>{ VIEW=null; renderTimeline(); };
$('play').onclick=()=>play(MARK??0);
$('play-back').onclick=()=>playJump(-10);
$('play-fwd').onclick=()=>playJump(10);
$('play-fwd60').onclick=()=>playJump(60);
function hideHighlight(){ $('highlight').hidden=true; }
$('review-list').addEventListener('mouseover', e=>{ const r=e.target.closest('.review-row'); if(r) showHighlight(+r.dataset.a, +r.dataset.b); });
$('review-list').addEventListener('mouseleave', hideHighlight);
document.addEventListener('keydown', e=>{ if(e.key==='Escape'){ if(!$('modal').hidden) closeModal(); else if(!$('options-window').hidden) closeOptionsWindow(); else if(!$('log-window').hidden) closeLog(); else $('drawer').hidden=true; } });
$('options-close').onclick=closeOptionsWindow;
// log and command: in their own window, opened from the button next to the language
function openLog(){ $('log-window').hidden=false; const l=$('log'); l.scrollTop=l.scrollHeight; }
function closeLog(){ $('log-window').hidden=true; }
$('log-open').onclick=openLog;
$('log-close').onclick=closeLog;
$('log-window').addEventListener('click', e=>{ if(e.target===$('log-window')) closeLog(); });
$('options-done').onclick=closeOptionsWindow;
$('options-window').addEventListener('click', e=>{ if(e.target===$('options-window')) closeOptionsWindow(); });

(async()=>{
  applyLanguage(); loadProgramTexts();
  document.querySelectorAll('#view-mode button').forEach(b=>b.classList.toggle('sel', b.dataset.vm===VIEW_MODE)); $('legend').dataset.vm=VIEW_MODE;
  const j=await (await fetch('/api/options?lang='+LANG)).json();
  if(j.error){ toast(T('Cannot read the options: {0}', j.error), 8000); return; }
  PROGRAM=j.program; PYTHON=j.python;
  for(const o of j.options){ OPTS[o.dest]=o; ORDER.push(o.dest); V[o.dest]=initialValue(o); }
  V.subs_off={mkv:[], srt:[]};
  loadSaved();
  loadSystem();
  renderAll();
  updateProjectPath();
  if(V.source) videoInfo('source');
  if(V.target) videoInfo('target');
  PREVIOUS_VIDEO.source=(V.source||'').trim(); PREVIOUS_VIDEO.target=(V.target||'').trim();
  await checkAnalysis();
  // if a run is already in progress (e.g. after reloading the page), follow it
  const l=await (await fetch('/api/log?since=0&events_since=0')).json();
  if(l.running){ for(const ev of (l.events||[])) applyEvent(ev); eventsSince=l.events_total||0; startPolling(); }
})();
