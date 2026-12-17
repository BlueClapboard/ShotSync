// The option logic of the launcher page (static/app.js, the part before the sync bar) run without a page:
// reads {options, steps: [{V, info, has_analysis}]} on stdin and prints, for each, what the page works out
// (the commands, the export summaries, the subtitle choices, the advanced tabs, the project folder).
// Used by tests/test_options.py to check ui/options.py.
const fs = require('fs');
const src = fs.readFileSync(__dirname + '/../../shotsync/launcher/static/app.js', 'utf8').split('\n');
const end = src.findIndex(l => l.startsWith('// --- sync bar'));
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const $ = () => null, T = (x, ...a) => String(x).replace(/\{(\d+)\}/g, (m, n) => a[n] !== undefined ? a[n] : m);
let HAS_ANALYSIS = false, AUTO_PROJECT = null;
const FORMAT_FOLDERS = {fcp7xml: 'FCP7XML', fcpxml: 'FCPXML', otio: 'OTIO', aaf: 'AAF'};
eval(src.slice(0, end).join('\n') + `
for (const o of input.options) { OPTS[o.dest] = o; ORDER.push(o.dest); }
const out = [];
for (const st of input.steps) {
  V = {}; for (const d of ORDER) V[d] = initialValue(OPTS[d]); V.subs_off = {mkv: [], srt: []};
  Object.assign(V, JSON.parse(JSON.stringify(st.V || {})));
  INFO = st.info || {source: null, target: null}; HAS_ANALYSIS = !!st.has_analysis;
  const r = {analyse: build('analyse'), export: build('export'), summary: {}, active: {}, used: {},
    subs: {mkv: subChoice('mkv'), srt: subChoice('srt')}, items: subItems(), tabs: [0,1,2,3,4,5,6].map(tabOptions),
    advanced: advancedChanged(), cmd: build('export').args.map(q).join(' ')};
  for (const e of EXPORTS) r.summary[e.d] = exportSummary(e.d);
  for (const d of ORDER) { r.active[d] = isActive(d); r.used[d] = isUsed(d); }
  out.push(r);
}
process.stdout.write(JSON.stringify(out));`);
