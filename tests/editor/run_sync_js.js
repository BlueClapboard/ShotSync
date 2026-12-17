// The sync bar and "To review" of the launcher page (static/app.js) worked out without a page: reads
// {cases: [{model|events, ...}]} on stdin; for each, the bars of the two lanes, the summary and the review
// items as the page makes them. Used by tests/test_syncmodel.py to check ui/syncmodel.py.
const fs = require('fs');
const src = fs.readFileSync(__dirname + '/../../shotsync/launcher/static/app.js', 'utf8').split('\n');
const a = src.findIndex(l => l.startsWith('// --- sync bar')), b = src.findIndex(l => l.startsWith('async function loadSavedModel'));
const top = src.findIndex(l => l.startsWith('const DIFF_KINDS'));
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const T = (x, ...v) => String(x).replace(/\{(\d+)\}/g, (m, n) => v[n] !== undefined ? v[n] : m);
const esc = s => String(s ?? '');
const el = () => ({innerHTML: '', textContent: '', style: {}, hidden: false, disabled: false, clientWidth: 1000,
  classList: {toggle() {}, add() {}, remove() {}}, dataset: {}, getBoundingClientRect: () => ({left: 0, top: 0, width: 1000, bottom: 0}), querySelector: () => el()});
const ELS = {}; const $ = id => (ELS[id] = ELS[id] || el());
const localStorage = {getItem: () => null, setItem() {}};
let HAS_ANALYSIS = true, MARK = null, PLAYHEAD = null;
eval(src.slice(top, top + 2).join('\n') + '\n' + src.slice(a, b).join('\n') + `
function bar(cls, a, b, title){ return JSON.stringify([cls, a, b, title]) + '\\n'; }
function renderSegmentBoxes(){} function renderPlayhead(){} function renderMarks(){} function renderReview(){}
const out = [];
for (const c of input.cases) {
  resetModel();
  if (c.model) Object.assign(MODEL, JSON.parse(JSON.stringify(c.model)));
  for (const e of (c.events || [])) applyEvent(e);
  VIEW = null; renderTimeline();
  const lines = h => h.split('\\n').filter(l => l.startsWith('[')).map(l => JSON.parse(l));
  const r = reviewItems();
  out.push({pic: lines($('lane-picture').innerHTML), aud: lines($('lane-audio').innerHTML), summary: $('sync-summary').textContent,
            items: r.items, hidden: r.hidden, tc: [0, 1.5, 3725.04, 59.99].map(s => tc(s))});
}
process.stdout.write(JSON.stringify(out));`);
