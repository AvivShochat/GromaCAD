// Frames plugin, window side: the Frame dialog (beams from standard profiles along sketch lines and edges), the dots on
// its corners, and the cut list.
import { activeTab, app, el, icons, modal, partName, regenStudio, tabById, toast } from '/js/plugin-sdk.js';

const LINES = ['skline', 'skcurve', 'edge'];
const CORNERS = [['miter', 'Mitre: both cut at an angle'], ['butt', 'One runs past the other'], ['buttAlt', 'The other one runs past'], ['none', 'Leave square']];
let G = null;                // the plugin's groma
let KINDS = [], MATERIALS = [];
const kindOf = (f) => KINDS.find((k) => k.kind === f.kind) || KINDS[0];
const near = (a, b, tol = 1) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) < tol;
const beamsOf = (res, fid) => (res?.parts || []).filter((p) => p.info?.beam && String(p.id).startsWith(fid + '.')).map((p) => p.info.beam);

// the points where beams of this frame share an end: [{ p, ends: [{ n, d }] }]
function cornersOf(res, fid) {
  const out = [];
  for (const b of beamsOf(res, fid)) {
    for (const e of b.ends) {
      let c = out.find((x) => near(x.p, e.p, 0.1));
      if (!c) out.push((c = { p: e.p, ends: [] }));
      c.ends.push({ n: b.number, d: e.d, joint: e.joint });
    }
  }
  return out.filter((c) => c.ends.length > 1 && c.ends.some((e) => e.joint !== 'tee'));
}

// refs to every line of the sketches already used, as picking them one by one would give
function restOfSketches(d) {
  const have = new Set(d.f.path.map((r) => r.key)), add = [];
  for (const sid of new Set(d.f.path.map((r) => r.sketch).filter(Boolean))) {
    const f = d.studio.features.find((x) => x.id === sid);
    for (const c of f?.sketch?.curves || []) {
      const key = `l|${sid}|${c.id}`;
      if (!c.construction && !have.has(key) && ['line', 'arc', 'spline'].includes(c.type)) add.push({ kind: c.type === 'line' ? 'skline' : 'skcurve', sketch: sid, entity: c.id, key, label: c.type === 'line' ? 'Sketch line' : 'Sketch curve' });
    }
  }
  return add;
}

// ---- the picture of the profile, with the nine points that can lie on the line
function preview(d) {
  const box = el('div', { class: 'frame-section' });
  d.body.append(box);
  d._section = box;
  drawSection(d);
}

async function drawSection(d) {
  const f = d.f, box = d._section;
  const num = (k) => { const v = d.num(k); return Number.isFinite(v) ? v : undefined; };
  const ask = { kind: f.kind, size: f.size, material: f.material, mirror: !!f.mirror, angle: num('angle') || 0, profileName: f.profileName };
  if (f.size === 'custom') for (const [k] of kindOf(f).fields) ask[k] = num(k);
  const turn = (d._sectionTurn = (d._sectionTurn || 0) + 1);
  let r;
  try { r = await G.api('section', ask); } catch { return; }
  if (turn !== d._sectionTurn || d._section !== box) return;
  box.innerHTML = '';
  if (r.error) return;                    // the dialog already says it
  const b = r.box || [-20, -20, 20, 20], w = b[2] - b[0], h = b[3] - b[1], m = Math.max(w, h) * 0.12 + 1, R = Math.max(w, h) * 0.035;
  const dots = [];
  for (const [vi, v] of ['t', 'm', 'b'].entries()) for (const [hi, c] of ['l', 'c', 'r'].entries()) {
    const on = (f.anchor || 'mc') === v + c;
    dots.push(`<circle class="pt${on ? ' on' : ''}" data-a="${v + c}" cx="${b[0] + w * hi / 2}" cy="${-b[3] + h * vi / 2}" r="${R * (on ? 1.5 : 1)}"><title>This point lies on the line</title></circle>`);
  }
  const shape = r.path ? `<path class="shape" fill-rule="evenodd" transform="rotate(${-ask.angle})${ask.mirror ? ' scale(-1 1)' : ''}" d="${r.path}"/>`
    : `<rect class="shape own" x="${b[0]}" y="${-b[3]}" width="${w}" height="${h}"/>`;
  box.innerHTML = `<svg viewBox="${b[0] - m} ${-b[3] - m} ${w + 2 * m} ${h + 2 * m}">${shape}${dots.join('')}</svg>`;
  box.querySelectorAll('.pt').forEach((c) => c.addEventListener('click', () => { d.set('anchor', c.dataset.a); drawSection(d); }));
  box.append(el('div', { class: 'frame-facts' }, el('b', {}, r.name), r.standard ? el('span', {}, r.standard) : '',
    r.box ? el('span', {}, `${+w.toFixed(1)} × ${+h.toFixed(1)} mm`) : '', r.kgPerM ? el('span', {}, `${r.kgPerM} kg per metre`) : '',
    el('span', { class: 'muted' }, 'Click the point that lies on the line')));
}

// ---- one corner that is different
function cornerField(d) {
  const c = d._corner && d._corners?.find((x) => near(x.p, d._corner));
  if (!c) return;
  const edits = (d.f.cornerEdits ||= []);
  const now = edits.find((e) => near(e.p, c.p));
  const sel = el('select', { onchange: (e) => {
    const v = e.target.value, rest = edits.filter((x) => x !== now);
    if (v === 'miter' || v === 'none') rest.push({ p: c.p, type: v });
    else if (v) rest.push({ p: c.p, type: 'run', d: c.ends[+v.slice(3)].d });
    d.set('cornerEdits', rest, { rebuild: true });
  } });
  const running = now?.type === 'run' ? c.ends.reduce((best, e, i) => (dotp(e.d, now.d) > dotp(c.ends[best].d, now.d) ? i : best), 0) : -1;
  for (const [v, l, on] of [['', 'Like the others', !now], ['miter', 'Mitre', now?.type === 'miter'],
    ...c.ends.map((e, i) => ['run' + i, `Beam ${e.n} runs through`, running === i]), ['none', 'Leave square', now?.type === 'none']]) sel.append(el('option', { value: v, selected: on }, l));
  d.body.append(el('div', { class: 'field frame-corner' }, el('label', {}, 'This corner'), el('div', { class: 'grow' }, sel)));
}
const dotp = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

const beamFrame = {
  label: 'Frame', icon: '',
  defaults: () => {
    const k = KINDS[0];
    return { path: [], kind: k.kind, size: k.first, material: k.material, corner: 'miter', many: 'level', fit: 'auto', gap: 0, anchor: 'mc', angle: 0, mirror: false,
      joinStraight: false, trimTo: [], cornerEdits: [], profile: null };
  },
  build(d) {
    const f = d.f, k = kindOf(f);
    d.selField('Lines (the middle of each beam)', 'path', LINES, { placeholder: 'Select sketch lines or edges…' });
    const rest = restOfSketches(d);
    if (rest.length) d.body.append(el('button', { class: 'btn frame-all', onclick: () => d.set('path', [...d.f.path, ...restOfSketches(d)], { rebuild: true }) },
      `Add the sketch's other ${rest.length === 1 ? 'line' : rest.length + ' lines'}`));
    d.select('Profile', 'kind', KINDS.map((x) => [x.kind, x.label]));
    if (f.kind === 'sketch') {
      d.selField('Profile (a closed region in a sketch)', 'profile', ['region'], { single: true, placeholder: 'Select a region…' });
      d.text('Name', 'profileName', { placeholder: 'For the cut list' });
    } else {
      d.select('Size', 'size', [...k.sizes.map((s) => [s.id, s.label]), ...(k.fields.length ? [['custom', 'Another size…']] : [])]);
      if (f.size === 'custom') for (const [key, label] of k.fields) d.number(label, key);
    }
    d.select('Material', 'material', MATERIALS);
    preview(d);
    d.number('Turn', 'angle', { unit: 'deg', min: -360 });
    d.checkbox('Mirror the profile', 'mirror');
    d.select('Corners', 'corner', CORNERS);
    cornerField(d);
    if (d._corners?.some((c) => c.ends.length > 2)) d.select('Three or more', 'many', [['level', 'Flat beams joined, others end on them'], ['upright', 'The upright one runs through']]);
    d.select('Ends on a beam', 'fit', [['auto', 'Automatic'], ['flat', 'Flat cut'], ['shaped', 'Shaped to fit']]);
    d.number('Gap (for welding)', 'gap');
    d.selField('End on these parts too (optional)', 'trimTo', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Parts made before…' });
    d.checkbox('Lines that carry straight on are one beam', 'joinStraight');
    d._note = el('div', { class: 'fd-note' });
    d.body.append(d._note);
    summary(d);
  },
  onChange(d, key) {
    const f = d.f;
    if (key === 'kind') {
      const k = kindOf(f);
      f.size = k.first;
      f.material = k.material;
    }
    if (key === 'size' && f.size !== 'custom') d._last = f.size;
    if (key === 'size' && f.size === 'custom') {
      const from = kindOf(f).sizes.find((s) => s.id === (d._last || kindOf(f).first)) || kindOf(f).sizes[0];
      for (const [q] of kindOf(f).fields) f[q] = from.dims[q];
    }
    if (key === 'path') setTimeout(() => d.body.isConnected && d.rebuild(), 0);
    else if (['angle', 'mirror', 'material', 'b', 'h', 't', 'd', 'tw', 'tf', 'r'].includes(key)) drawSection(d);
  },
  onOpen(d) { d._last = d.f.size; },
  onResult(d, res) {
    if (res.errors?.[d.f.id]) return;
    const had = JSON.stringify((d._corners || []).map((c) => c.ends.length));
    d._corners = cornersOf(res, d.f.id);
    d._beams = beamsOf(res, d.f.id);
    d._warn = res.notes?.[d.f.id] || '';
    if (had !== JSON.stringify(d._corners.map((c) => c.ends.length)) && !d.body.contains(document.activeElement)) d.rebuild(); else summary(d);
  },
  // a dot on every corner: click it to change that corner alone
  manipulators(d, res) {
    return cornersOf(res, d.f.id).map((c) => ({ kind: 'dot', o: c.p, on: !(d.f.cornerEdits || []).some((e) => near(e.p, c.p)), onClick() {
      d._corner = c.p;
      d._corners = cornersOf(res, d.f.id);
      d.rebuild();
      d.body.querySelector('.frame-corner select')?.focus();
    } }));
  },
};

function summary(d) {
  if (!d._note) return;
  const b = d._beams || [];
  d._note.innerHTML = '';
  if (b.length) d._note.append(`${b.length} beam${b.length === 1 ? '' : 's'}, ${+(b.reduce((s, x) => s + x.length, 0) / 1000).toFixed(2)} m, ${+b.reduce((s, x) => s + x.mass, 0).toFixed(2)} kg. `);
  if (d._corners?.length) d._note.append('Click a dot in the view to change one corner.');
  if (d._warn) d._note.append(el('div', { class: 'mate-warn' }, d._warn));
}

// ------------------------------------------------------------------ cut list

// every beam of a Part Design, or of each copy in an assembly
async function collect(tab) {
  const out = [], built = new Map();
  const parts = async (st) => {
    if (!built.has(st.id)) built.set(st.id, app.results[st.id] || await regenStudio(st, { features: st.features }) || { parts: [] });
    return built.get(st.id).parts || [];
  };
  const add = (st, p) => p.info?.beam && out.push({ name: partName(st, p.id, built.get(st.id)), qty: 1, now: p.volume, beam: p.info.beam, material: st.partDetails?.[p.id]?.material });
  if (tab.type === 'partStudio') for (const p of await parts(tab)) add(tab, p);
  else for (const i of tab.instances || []) {
    const st = !i.suppressed && tabById(i.studio);
    if (!st) continue;
    for (const p of await parts(st)) if (i.whole ? !st.hidden?.[p.id] : p.id === i.part) add(st, p);
  }
  return out;
}

const kept = (k) => { try { return localStorage.getItem('groma.frames.' + k) || ''; } catch { return ''; } };
const keep = (k, v) => { try { localStorage.setItem('groma.frames.' + k, v); } catch { /* private window */ } };

export async function showCutList(tab) {
  const beams = await collect(tab);
  if (!beams.length) { toast('There are no beams here yet. Draw the lines of a frame in a sketch, then use Frame.', 4500); return; }
  let list = null;
  const body = el('div', { class: 'cut-list' }), out = el('div');
  const field = (label, key, placeholder) => {
    const inp = el('input', { type: 'text', value: kept(key), placeholder });
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.stopImmediatePropagation(); inp.blur(); } });
    inp.addEventListener('change', () => { const v = parseFloat(inp.value.replace(',', '.')); inp.value = v > 0 || (key === 'kerf' && v === 0) ? v : ''; keep(key, inp.value); fill(); });
    return [el('label', {}, label), inp, el('span', { class: 'muted' }, 'mm')];
  };
  body.append(el('div', { class: 'cl-opts' }, ...field('Bar length you buy', 'stock', 'usual'), ...field('Saw cut', 'kerf', '3')), out);
  async function fill() {
    const mine = (fill.n = (fill.n || 0) + 1);
    let r;
    try { r = await G.api('cutlist', { beams, stock: kept('stock'), kerf: kept('kerf') }); } catch (e) { out.textContent = e.message; return; }
    if (mine !== fill.n) return;
    list = r;
    out.innerHTML = '';
    const th = (...c) => el('tr', {}, c.map((x) => el('th', {}, x)));
    out.append(el('table', {}, th('', 'Profile', 'Length', 'Ends', 'Qty', 'Weight'), ...r.rows.map((x) => el('tr', { title: x.names.filter(Boolean).join(', ') },
      el('td', {}, x.item), el('td', {}, x.profile, el('div', { class: 'muted' }, [x.standard, x.materialName, x.bent ? 'bent' : '', x.worked ? 'with holes or cuts' : ''].filter(Boolean).join(', '))),
      el('td', { class: 'n' }, `${x.length} mm`), el('td', {}, x.ends[0] === x.ends[1] ? x.ends[0] : x.ends.join(' / ')), el('td', { class: 'n' }, x.qty), el('td', { class: 'n' }, `${+(x.mass * x.qty).toFixed(2)} kg`)))));
    out.append(el('h4', {}, 'Bars to buy'));
    for (const k of r.totals) {
      out.append(el('div', { class: 'cl-total' }, el('b', {}, `${k.barCount} × ${k.stock} mm`), ` ${k.profile}, ${k.materialName}`,
        el('span', { class: 'muted' }, ` ${k.pieces} pieces, ${+(k.length / 1000).toFixed(2)} m, ${+k.mass.toFixed(2)} kg, ${k.waste} % left over`)));
      for (const b of k.bars) {
        out.append(el('div', { class: 'cl-bar' }, el('span', { class: 'cl-n' }, `${b.count} ×`), el('div', { class: 'cl-track' },
          b.pieces.map(([len, item]) => el('span', { style: { width: `${100 * len / k.stock}%` }, title: `Item ${item}: ${len} mm` }, len / k.stock > 0.06 ? `${item}: ${len}` : ''))),
        el('span', { class: 'muted cl-left' }, `${Math.round(b.left)} left`)));
      }
    }
    for (const n of r.notes) out.append(el('p', { class: 'muted' }, n));
  }
  await fill();
  const pick = await modal(`Cut list: ${tab.name}`, body, [{ label: 'Save as CSV', value: 'csv' }, { label: 'Close', primary: true, value: null }]);
  if (pick === 'csv' && list) {
    const a = el('a', { href: URL.createObjectURL(new Blob(['\ufeff' + list.csv], { type: 'text/csv' })), download: `${tab.name} cut list.csv` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
}

export async function activate(groma) {
  G = groma;
  const r = await groma.api('catalog');
  KINDS = r.kinds;
  MATERIALS = r.materials;
  const A = 'var(--accent)';
  groma.addStyles('ui/frames.css');
  groma.addIcon('beamFrame', `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"><path d="M3 5h18v14H3z"/><path d="M7 9h10v6H7z"/><path d="M3 5l4 4M21 5l-4 4M3 19l4-4M21 19l-4-4" stroke="${A}"/></svg>`);
  groma.addIcon('cutList', `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"><path d="M3 5h10l-3 4H3zM16 5h5v4h-8M3 15h6l3 4H3zM15 15h6v4h-3z"/><path d="M15 3l-7 9M14 21l-3-9" stroke="${A}"/></svg>`);
  beamFrame.icon = icons.beamFrame;
  groma.registerFeatureDialog('beamFrame', beamFrame);
  groma.addAction('frames.cutlist', (t) => { if (!['partStudio', 'assembly'].includes(t?.type)) return false; showCutList(t); return true; });
  groma.addTool('partStudio', { group: [
    ['tool.beamFrame', 'beamFrame', 'Frame: beams from standard profiles along sketch lines or edges, with trimmed corners'],
    ['frames.cutlist', 'cutList', 'Cut list: lengths, angles and how many bars to buy'],
  ] }, { after: 'tool.deleteFace' });      // next to the sheet metal tools
  groma.addTool('assembly', ['frames.cutlist', 'cutList', 'Cut list of the beams in this assembly']);
  groma.addMenuItem('part', { label: 'Cut list…', icon: 'cutList', when: (st, pid, part) => !!part?.info?.beam, action: () => showCutList(activeTab()) });
  groma.addGuide({ id: 'frames', group: 'Modelling', title: 'Frames from standard beams', summary: 'Tubes, angles, I-beams and slot profiles along sketch lines, with trimmed corners and a cut list.', file: 'guides/frames.md' });
}
