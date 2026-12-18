// Feature dialogs: float top-left over the graphics area, live preview,
// green check / red X, selection boxes that take picks from the viewport.
import { app, clearPreview, commit, displayResult, dropPendingPreviews, engineFeatures, nextName, partName, regenStudio, rollbackIndex } from './state.js';
import { api, clone, debounce, el, ico, parseLength, toast, uid } from './util.js';
import { CATALOG } from './library.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { emptySketch } from './solver.js';
import { evaluate, evaluateQ, fieldKind, fieldText, fieldValue, isExpr, kindOfUnit, linkEnv, parseField, parseValue, variablesBefore } from './mathx.js';

export const FEATURES = {};
let current = null;
export const activeDialog = () => current;

export function refFromHit(hit, studio) {
  const d = hit.data;
  const pn = (pid) => partName(studio, pid);
  switch (d.kind) {
    case 'region': return { kind: 'region', sketch: d.sketch, c: d.c, a: d.a, key: d.key, label: d.label || 'Sketch region' };
    case 'face': return { kind: 'face', part: d.part, c: d.c, n: d.n, planar: d.planar, key: d.key, label: `Face of ${pn(d.part)}` };
    case 'edge': return { kind: 'edge', part: d.part, c: d.c, key: d.key, label: `Edge of ${pn(d.part)}` };
    case 'plane': return { kind: 'plane', name: d.name, datum: d.datum, key: d.key, label: d.label };
    case 'skline': return { kind: 'skline', sketch: d.sketch, entity: d.entity, a: d.a, b: d.b, key: d.key, label: d.label || 'Sketch line' };
    case 'skcurve': return { kind: 'skcurve', sketch: d.sketch, entity: d.entity, key: d.key, label: d.label || 'Sketch curve' };
    default: return null;
  }
}

export class FeatureDialog {
  constructor({ studio, feature, isNew, index }) {
    this.studio = studio;
    this.f = feature;           // working copy
    this.orig = clone(feature);
    this.isNew = isNew;
    this.index = index;         // position in feature list
    this.spec = FEATURES[feature.type];
    this.fields = [];
    this.inputs = {};
    this.activeField = null;
    this.touched = new Set();
    this.preview = debounce(() => this.runPreview(), 120);
    this.baseResult = app.results[studio.id];   // geometry the user picks from (before this feature)
    // the model exactly as it is before this feature: picks must come from it, never from this feature's own result
    const before = clone(studio.features);
    if (!isNew) before.splice(index, 1);
    api('/api/regen', { features: engineFeatures(before), rollback: index, detail: 'coarse', key: `${app.clientId}|${studio.id}:before`, seq: Date.now() })
      .then((r) => { if (r && !r.stale) this.beforeResult = r; }).catch(() => {});
  }

  // Is this face / edge / part there before this feature? (A feature can't be built on its own result.)
  existedBefore(ref) {
    if (!ref || !['face', 'edge', 'part'].includes(ref.kind)) return true;
    if (ref.part && String(ref.part).startsWith(this.f.id + '.')) return false;
    const base = this.beforeResult || (this.isNew && this.index >= rollbackIndex(this.studio) ? this.baseResult : null);
    if (!base) return true;
    const part = (base.parts || []).find((p) => p.id === ref.part);
    if (!part) return false;
    if (ref.kind === 'part') return true;
    const d3 = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    const tol = 0.02;
    if (ref.kind === 'face') return (part.faces || []).some((f) => d3(f.c, ref.c) < tol && (!ref.n || !f.n || f.n[0] * ref.n[0] + f.n[1] * ref.n[1] + f.n[2] * ref.n[2] > 0.99));
    return (part.edges || []).some((e) => e.c && d3(e.c, ref.c) < tol);
  }

  open() {
    if (current) current.cancel();
    current = this;
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    this.title = el('div', { class: 'fd-title' }, this.f.name);
    const head = el('div', { class: 'fd-head' },
      el('span', { class: 'ico', html: this.spec.icon }), this.title,
      el('button', { class: 'fd-btn ok', title: 'Accept (Enter)', html: icons.check, onclick: () => this.ok() }),
      el('button', { class: 'fd-btn cancel', title: 'Cancel (Esc)', html: icons.x, onclick: () => this.cancel() }));
    this.errBox = el('div', { class: 'fd-error', hidden: true });
    this.body = el('div', { class: 'fd-body' });
    this.root = el('div', { class: 'fdialog' }, head, el('div', { class: 'fd-body', style: { paddingBottom: 0 } }, this.errBox), this.body);
    this.root.querySelector('.fd-body').hidden = true;
    host.append(this.root);
    this._pd = (e) => this.onPointerDown(e);
    document.addEventListener('pointerdown', this._pd, true);
    this.dragHead(head);
    this.rebuild();
    this.prefill();
    app.emit('dialog', this);
    this.spec.onOpen?.(this);
    this.runPreview();
  }

  rebuild() {
    const af = this.activeField?.key;
    this.body.innerHTML = '';
    this.fields = [];
    this.spec.build(this);
    this.activeField = this.fields.find((f) => f.key === af) || this.fields[0] || null;
    this.paintFields();
  }

  dragHead(head) {
    head.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) return;
      const host = document.getElementById('dialogHost');
      const x0 = e.clientX - host.offsetLeft, y0 = e.clientY - host.offsetTop;
      const mv = (ev) => { host.style.left = ev.clientX - x0 + 'px'; host.style.top = ev.clientY - y0 + 'px'; };
      const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); };
      addEventListener('pointermove', mv); addEventListener('pointerup', up);
    });
  }

  // ---- field builders
  set(key, value, { rebuild = false } = {}) {
    this.f[key] = value;
    this.touched.add(key);
    this.spec.onChange?.(this, key);
    if (rebuild) this.rebuild();
    this.preview();
  }

  seg(key, options, { disabled = [], cls = '' } = {}) {
    const s = el('div', { class: 'seg ' + cls });
    for (const [val, label] of options) {
      s.append(el('button', { class: this.f[key] === val ? 'on' : '', disabled: disabled.includes(val),
        onclick: () => this.set(key, val, { rebuild: true }) }, label));
    }
    this.body.append(s);
    return s;
  }

  select(label, key, options) {
    const sel = el('select', { onchange: (e) => this.set(key, e.target.value, { rebuild: true }) },
      options.map(([v, l]) => el('option', { value: v, selected: this.f[key] === v }, l)));
    this.body.append(el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, sel)));
  }

  // variables visible to this feature (with its own picked edges), and a field's number value
  // (fields may hold "=expression": "=L/2", "=3in", "=2*length(edge1)")
  env() { return linkEnv(this.f, variablesBefore(this.studio.features, this.index), (ref) => this.liveEdge(ref)); }
  num(key) { return fieldValue(this.f[key], this.env(), this.inputs[key]?.kind ?? fieldKind(key)); }

  // [length, radius|null] of a picked edge on the model as it is before this feature (null when not found)
  liveEdge(ref) {
    const base = this.beforeResult || this.baseResult;
    const part = (base?.parts || []).find((p) => p.id === ref.part);
    if (!part) return null;
    let best = null, bd = 1e18;
    for (const e of part.edges || []) {
      if (!e.c) continue;
      const dd = Math.hypot(e.c[0] - ref.c[0], e.c[1] - ref.c[1], e.c[2] - ref.c[2]);
      if (dd < bd) { bd = dd; best = e; }
    }
    return best && bd < 2 && best.len != null ? [best.len, best.kind === 'circle' ? best.r : null] : null;
  }

  number(label, key, { flipKey, unit = 'mm', min = 0 } = {}) {
    const kind = kindOfUnit(unit);
    const shown = (x) => fieldText(x, unit);
    const tip = () => {
      const v = this.f[key];
      if (!isExpr(v)) return `Type a value with or without units (12, 3in, 30deg), a formula (L/2 + 3mm) or click an edge to use its length`;
      const n = this.num(key);
      const links = Object.keys(this.f.links || {}).filter((nm) => new RegExp(`\\b${nm}\\b`).test(v));
      return `= ${Number.isFinite(n) ? +n.toFixed(4) : '?'} ${unit}${links.length ? ` · ${links.join(', ')}: picked edge${links.length > 1 ? 's' : ''}, measured on every rebuild` : ''}`;
    };
    const inp = el('input', { type: 'text', value: shown(this.f[key]) });
    inp.title = tip();
    const bad = (msg) => { inp.style.borderColor = 'var(--error)'; inp.title = msg; };
    const apply = () => {
      const txt = inp.value.trim();
      const r = parseField(txt, kind, this.env());
      if (r.error) return bad(r.error);
      if (r.value < min) return bad(`Must be at least ${min}${unit ? ' ' + unit : ''}`);
      if (kind === 'number' && key === 'count' && !isExpr(r.stored)) r.stored = Math.round(r.stored);
      this.set(key, r.stored);
      if (document.activeElement !== inp) inp.value = shown(r.stored);
      inp.title = tip(); inp.style.borderColor = '';
    };
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { apply(); inp.blur(); e.preventDefault(); e.stopPropagation(); } // a second Enter accepts the dialog
      if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !isExpr(this.f[key])) {
        const step = e.shiftKey ? 10 : 1;
        const n = (this.num(key) || 0) + (e.key === 'ArrowUp' ? step : -step);
        if (n >= min) { this.set(key, n); inp.value = shown(n); }
        e.preventDefault();
      }
      if (e.key === 'Escape') inp.blur();
    });
    inp.addEventListener('change', apply);
    this.inputs[key] = { inp, unit, kind, apply };
    inp.addEventListener('focus', () => {
      setTimeout(() => inp.select(), 0);
      this.numField = null;
      if (kind === 'length') { vp.hoverFilter = ['edge']; hint.hidden = false; }
    });
    inp.addEventListener('blur', () => { if (this.numField?.inp !== inp) { this.paintFields(); hint.hidden = true; } });
    const row = el('div', { class: 'num' }, inp);
    if (flipKey) {
      row.append(el('button', { class: 'flip' + (this.f[flipKey] ? ' on' : ''), title: 'Opposite direction', html: icons.flip,
        onclick: () => this.set(flipKey, !this.f[flipKey], { rebuild: true }) }));
    }
    const hint = el('div', { class: 'fd-note fd-linkhint', hidden: true }, 'Tip: click an edge to use its length');
    this.inputs[key].hint = hint;
    this.body.append(el('div', { class: 'field' }, el('label', {}, label), row), hint);
    return inp;
  }

  // a pointer press anywhere: on the model it may pick an edge into the length field being typed in (numField)
  // (the model's canvas never takes the focus, so the field keeps it while you click)
  onPointerDown(e) {
    const a = document.activeElement;
    const key = e.target?.id === 'gl' && Object.keys(this.inputs).find((k) => this.inputs[k].inp === a && this.inputs[k].kind === 'length');
    if (key) { this.numField = { key, inp: a, at: [a.selectionStart, a.selectionEnd] }; return; }
    if (e.target?.id === 'gl' || !this.numField) return;
    const h = this.inputs[this.numField.key]?.hint;
    if (h && document.activeElement !== this.numField.inp) h.hidden = true;
    this.numField = null;
  }

  // An edge clicked while a length field was being typed in: insert length(edgeN) (a circle: diameter, an arc: radius)
  // at the text cursor. The link is stored in f.links and measured again on every rebuild.
  linkEdge(hit) {
    const nf = this.numField;
    this.numField = null;
    if (nf && this.inputs[nf.key]?.hint) this.inputs[nf.key].hint.hidden = true;
    this.paintFields();
    const d = hit?.data;
    if (!nf || !d || d.kind !== 'edge' || !nf.inp.isConnected) return false;
    const ref = refFromHit(hit, this.studio);
    if (!this.existedBefore(ref)) { toast(`That edge is made by this ${this.f.name}. Pick one that exists before it.`); nf.inp.focus(); return true; }
    const links = (this.f.links ||= {});
    const near = (r) => r.part === ref.part && Math.hypot(r.c[0] - ref.c[0], r.c[1] - ref.c[1], r.c[2] - ref.c[2]) < 1e-3;
    let name = Object.keys(links).find((n) => near(links[n]));
    if (!name) {
      const env = variablesBefore(this.studio.features, this.index);
      let k = 1;
      while (`edge${k}` in links || `edge${k}` in env) k++;
      name = `edge${k}`;
      const live = this.liveEdge(ref);
      links[name] = { kind: 'edge', part: ref.part, c: ref.c, len: live?.[0] ?? d.len, ...(d.curve === 'circle' ? { r: d.r } : {}) };
    }
    const fn = d.curve === 'circle' ? (d.arc ? 'radius' : 'diameter') : 'length';
    const inp = nf.inp, [s0, s1] = nf.at;
    const txt = inp.value;
    const all = s0 === 0 && s1 === txt.length;        // the whole text was selected: replace it
    inp.value = all ? `${fn}(${name})` : txt.slice(0, s0) + `${fn}(${name})` + txt.slice(s1);
    this.inputs[nf.key].apply();
    this.touched.add('links');
    inp.focus();
    const at = all ? inp.value.length : s0 + fn.length + name.length + 2;
    setTimeout(() => inp.setSelectionRange(at, at), 0);
    return true;
  }

  text(label, key, { placeholder = '', onApply } = {}) {
    const inp = el('input', { type: 'text', value: this.f[key] ?? '', placeholder });
    const apply = () => { const v = inp.value.trim(); if (onApply ? onApply(v, inp) !== false : true) this.set(key, v); };
    inp.addEventListener('change', apply);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); inp.blur(); e.preventDefault(); e.stopPropagation(); } });
    this.body.append(el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp)));
    return inp;
  }

  checkbox(label, key) {
    const c = el('input', { type: 'checkbox', checked: !!this.f[key], onchange: (e) => this.set(key, e.target.checked, { rebuild: true }) });
    this.body.append(el('label', { class: 'check' }, c, label));
  }

  note(text) { this.body.append(el('div', { class: 'fd-note' }, text)); }

  // Selection box. key holds an array of refs (or a single ref when single:true)
  selField(label, key, kinds, { single = false, filter = null, placeholder, asPart = false } = {}) {
    const box = el('div', { class: 'selbox' });
    const field = { key, kinds, single, filter, box, asPart };
    const items = () => (single ? (this.f[key] ? [this.f[key]] : []) : (this.f[key] || []));
    const paint = () => {
      box.innerHTML = '';
      const it = items();
      if (!it.length) box.append(el('div', { class: 'ph' }, placeholder || 'Select…'));
      it.forEach((r, i) => box.append(el('div', { class: 'item' }, r.label || r.kind,
        el('span', { class: 'x', html: icons.xs, onclick: (e) => { e.stopPropagation(); this.removeRef(field, i); } }))));
    };
    field.paint = paint;
    box.addEventListener('mousedown', (e) => { this.activeField = field; this.paintFields(); e.stopPropagation(); });
    paint();
    this.fields.push(field);
    this.body.append(el('div', {}, el('div', { class: 'selbox-label' }, label), box));
    return field;
  }

  paintFields() {
    for (const f of this.fields) f.box.classList.toggle('active', f === this.activeField);
    vp.hoverFilter = this.activeField ? this.activeField.kinds : null;
    vp.extraHighlight = new Set(this.fields.flatMap((f) => {
      const v = this.f[f.key];
      const refs = f.single ? (v ? [v] : []) : v || [];
      // while sketching, don't tint the sketch plane (keep it neutral)
      return refs.filter((r) => !(this.f.type === 'sketch' && this.f.editing)).map((r) => r.key).filter(Boolean);
    }));
    vp.applyHighlight();
  }

  removeRef(field, i) {
    if (field.single) this.f[field.key] = null; else this.f[field.key].splice(i, 1);
    this.touched.add(field.key);
    this.spec.onChange?.(this, field.key);
    field.paint(); this.paintFields(); this.preview();
  }

  // Viewport pick while dialog open. Returns true if consumed.
  acceptPick(hit) {
    if (!hit) return false;
    if (this.numField && this.linkEdge(hit)) return true;
    const ref = refFromHit(hit, this.studio);
    const asPart = ref && this.activeField?.asPart && (ref.kind === 'face' || ref.kind === 'edge') ? { kind: 'part', part: ref.part } : ref;
    if (!this.existedBefore(asPart)) {
      toast(`That is part of this ${this.f.name}'s own result. Pick something that exists before it.`);
      return true;
    }
    return this.acceptRef(ref);
  }

  acceptRef(ref) {
    const field = this.activeField;
    if (!field || !ref) return false;
    if (ref && field.asPart && (ref.kind === 'face' || ref.kind === 'edge')) {
      ref = { kind: 'part', part: ref.part, key: 'P|' + ref.part, label: partName(this.studio, ref.part) };
    }
    if (!ref || !field.kinds.includes(ref.kind)) return false;
    if (field.filter && !field.filter(ref)) return true;
    if (field.single) {
      this.f[field.key] = ref;
    } else {
      const arr = (this.f[field.key] ||= []);
      const k = arr.findIndex((r) => r.key === ref.key);
      if (k >= 0) arr.splice(k, 1); else arr.push(ref);
    }
    this.touched.add(field.key);
    this.spec.onChange?.(this, field.key, ref);
    field.paint();
    this.paintFields();
    this.preview();
    return true;
  }

  prefill() {
    for (const s of app.selection) {
      const field = this.fields.find((f) => f.kinds.includes(s.kind) && (!f.filter || f.filter(s)));
      if (!field) continue;
      if (field.single) { if (!this.f[field.key]) this.f[field.key] = s; }
      else (this.f[field.key] ||= []).push(s);
      this.spec.onChange?.(this, field.key, s);
    }
    app.selection = [];
    app.emit('selection');
    this.rebuild();
  }

  previewFeatures() {
    const feats = clone(this.studio.features);
    const f = clone(this.f);
    if (this.isNew) feats.splice(this.index, 0, f); else feats[this.index] = f;
    return feats;
  }

  async runPreview() {
    app.previewOwner = this;
    const res = await regenStudio(this.studio, { features: this.previewFeatures(), rollback: this.index + 1, preview: true });
    if (!res || current !== this) return;
    let err = res.errors?.[this.f.id];
    if (err && /^Select /.test(err)) err = null; // empty required selection: just wait for input
    if (err && this.spec.errorHint) { const h = this.spec.errorHint(this); if (h) err = err.replace(/\.?\s*$/, '') + h; }
    this.errBox.hidden = !err;
    this.errBox.parentElement.hidden = !err;
    if (err) this.errBox.textContent = err;
    this.lastResult = res;
    if (this.spec.manipulators) vp.setManips(this.spec.manipulators(this, res) || []);
    app.emit('preview', this);
  }

  ok() {
    if (current !== this) return;
    try { this.spec.beforeOk?.(this); } catch (e) { this.errBox.textContent = e.message; this.errBox.hidden = false; this.errBox.parentElement.hidden = false; return; }
    const f = clone(this.f);
    if (f.links) {      // forget picked edges no field uses any more
      const used = Object.values(f).filter(isExpr).join(' ');
      for (const n of Object.keys(f.links)) if (!new RegExp(`\\b${n}\\b`).test(used)) delete f.links[n];
      if (!Object.keys(f.links).length) delete f.links;
    }
    const st = this.studio;
    commit(() => {
      if (this.isNew) {
        const rb = rollbackIndex(st);
        st.features.splice(this.index, 0, f);
        st.rollback = rb >= st.features.length - 1 ? null : rb + 1;
      } else st.features[this.index] = f;
    });
    this.close(true);
  }

  cancel() {
    if (current !== this) return;
    this.close();
  }

  // Update a number field from a manipulator without rebuilding the dialog
  setLive(key, value) {
    this.f[key] = value;
    this.touched.add(key);
    const i = this.inputs[key];
    if (i) { i.inp.value = fieldText(+(+value).toFixed(3), i.unit); i.inp.style.borderColor = ''; }
    this.preview();
  }

  close(keepPreview = false) {
    document.removeEventListener('pointerdown', this._pd, true);
    this.preview.cancel();
    vp.setManips([]);
    app.previewOwner = null;
    if (keepPreview) dropPendingPreviews(); else clearPreview();
    this.spec.onClose?.(this);
    current = null;
    vp.hoverFilter = null;
    vp.extraHighlight = null;
    document.getElementById('dialogHost').innerHTML = '';
    app.emit('dialog', null);
  }
}

// ------------------------------------------------------------------ feature specs
const planarFace = (r) => r.kind !== 'face' || r.planar !== false;
const isSurf = (d) => d.f.body === 'surface';
// Solid / Surface tabs (and the boolean row for solids). A surface feature makes a new surface body.
function bodyTabs(d) {
  d.seg('body', [['solid', 'Solid'], ['surface', 'Surface'], ['thin', 'Thin']], { disabled: ['thin'], cls: 'tabs' });
  if (!isSurf(d)) d.seg('op', [['new', 'New'], ['add', 'Add'], ['remove', 'Remove'], ['intersect', 'Intersect']]);
}
const CURVES = ['skline', 'skcurve', 'edge'];

FEATURES.extrude = {
  label: 'Extrude', icon: icons.extrude,
  defaults: () => ({ op: 'new', endType: 'blind', depth: 25, flip: false, regions: [], mergeAll: true, targets: [] }),
  build(d) {
    bodyTabs(d);
    if (isSurf(d)) {
      d.selField('Curves, edges or regions to extrude', 'regions', ['region', 'face', ...CURVES], { filter: planarFace, placeholder: 'Select sketch curves, edges or regions…' });
      d.selField('Direction (optional)', 'direction', ['edge', 'face', 'plane'], { single: true, placeholder: 'Sketch normal' });
      d.select('End type', 'endType', [['blind', 'Blind'], ['symmetric', 'Symmetric']]);
    } else {
      d.selField('Faces and sketch regions to extrude', 'regions', ['region', 'face'], { filter: planarFace });
      d.select('End type', 'endType', [['blind', 'Blind'], ['symmetric', 'Symmetric'], ['throughAll', 'Through all']]);
    }
    if (isSurf(d) && d.f.endType === 'throughAll') d.f.endType = 'blind';
    if (d.f.endType !== 'throughAll') d.number('Depth', 'depth', { flipKey: 'flip' });
    else d.body.append(el('div', { class: 'field' }, el('label', {}, 'Direction'),
      el('button', { class: 'flip' + (d.f.flip ? ' on' : ''), html: icons.flip, onclick: () => d.set('flip', !d.f.flip, { rebuild: true }) })));
    if (d.f.op !== 'new' && !isSurf(d)) {
      d.checkbox('Merge with all', 'mergeAll');
      if (!d.f.mergeAll) d.selField('Merge scope', 'targets', ['face', 'edge'], { placeholder: 'Select parts…' });
    }
  },
  onChange(d, key, ref) {
    // extruding a face or a sketch on a face defaults to Add
    if (key === 'regions' && !d.touched.has('op') && ref && !isSurf(d)) {
      const onFace = ref.kind === 'face' || d.studio.features.find((f) => f.id === ref.sketch)?.plane?.kind === 'face';
      if (onFace && d.f.op === 'new') { d.f.op = 'add'; d.rebuild(); }
    }
  },
  beforeOk(d) { d.f.targets = (d.f.targets || []).map((r) => r.part || r); },
  manipulators(d, res) {
    const ref = (d.f.regions || [])[0];
    if (!ref || d.f.endType === 'throughAll' || !['region', 'face'].includes(ref.kind)) return [];
    let c = ref.c, n = ref.n;
    if (ref.kind === 'region') {
      const sk = res.sketches?.find((s) => s.id === ref.sketch);
      if (!sk) return [];
      n = sk.frame.n;
      const reg = sk.regions.reduce((best, r) => (!best || dd(r.c, c) < dd(best.c, c) ? r : best), null);
      if (reg) c = reg.c;
    }
    if (!c || !n) return [];
    const sign = d.f.flip ? -1 : 1;
    const dir = n.map((x) => x * sign);
    const sym = d.f.endType === 'symmetric';
    const m = {
      o: c, d: dir, value: sym ? d.num('depth') / 2 : d.num('depth'),
      onChange(v) {
        if (v < 0) { d.f.flip = !d.f.flip; d.rebuild(); m.d = m.d.map((x) => -x); v = -v; }
        v = Math.max(v, 0.01);
        v = Math.round(v * 100) / 100;
        m.value = v;
        d.setLive('depth', sym ? v * 2 : v);
        vp.layoutManips(); vp.requestRender();
      },
    };
    return [m];
  },
};
const dd = (a, b) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2;

FEATURES.revolve = {
  label: 'Revolve', icon: icons.revolve,
  defaults: () => ({ op: 'new', revType: 'full', angle: 360, flip: false, regions: [], axis: null, mergeAll: true }),
  build(d) {
    bodyTabs(d);
    if (isSurf(d)) d.selField('Sketch curves or regions to revolve', 'regions', ['region', ...CURVES], { placeholder: 'Select sketch curves or regions…' });
    else d.selField('Faces and sketch regions to revolve', 'regions', ['region']);
    d.selField('Revolve axis', 'axis', ['skline'], { single: true, placeholder: 'Select a sketch line…' });
    d.select('Revolve type', 'revType', [['full', 'Full'], ['one', 'One direction']]);
    if (d.f.revType === 'one') d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg' });
    if (d.f.op !== 'new' && !isSurf(d)) d.checkbox('Merge with all', 'mergeAll');
  },
  manipulators(d, res) {
    const ax = d.f.axis, reg = (d.f.regions || [])[0];
    if (d.f.revType !== 'one' || !ax?.a || !reg) return [];
    const sk = (d.baseResult || res)?.sketches?.find((q) => q.id === ax.sketch);
    if (!sk) return [];
    const F = sk.frame, W = (p) => [0, 1, 2].map((i) => F.o[i] + F.x[i] * p[0] + F.y[i] * p[1]);
    const A = W(ax.a), B = W(ax.b);
    let dir = B.map((v, i) => v - A[i]);
    const L = Math.hypot(...dir) || 1;
    dir = dir.map((v) => v / L);
    const c = reg.c || A;
    const t = c.reduce((s2, v, i) => s2 + (v - A[i]) * dir[i], 0);
    const foot = A.map((v, i) => v + dir[i] * t);
    return [angleManip(d, 'angle', foot, dir, c.map((v, i) => v - foot[i]), { flipKey: 'flip' })];
  },
  beforeOk(d) { if (d.f.revType === 'full') d.f.angle = 360; },
};

FEATURES.variable = {
  label: 'Variable', icon: icons.variable,
  defaults: () => ({ varName: '', expr: '10', description: '' }),
  onChange(d, key) { if (key === 'expr' || key === 'varName') setTimeout(() => d.rebuild(), 0); },
  build(d) {
    d.text('Name', 'varName', { placeholder: 'e.g. L', onApply: (v, inp) => {
      const ok = /^[A-Za-z][A-Za-z0-9_]*$/.test(v);
      inp.style.borderColor = ok ? '' : 'var(--error)';
      return ok;
    } });
    d.text('Value', 'expr', { placeholder: 'e.g. 25mm, 2in, 30deg, 2*W + 5mm', onApply: (v, inp) => {
      try { const x = evaluateQ(v, d.env()); if (!Number.isFinite(+x)) throw new Error(); inp.style.borderColor = ''; inp.title = ''; return true; }
      catch (e) { inp.style.borderColor = 'var(--error)'; inp.title = e.message || 'Not a number'; return false; }
    } });
    let val = '';
    try { val = d.f.expr ? `= ${String(evaluateQ(d.f.expr, d.env()))}` : ''; } catch (e) { val = e.message; }
    d.note(`${val}  ·  Type ${d.f.varName || 'its name'} in any number field (e.g. ${d.f.varName || 'L'}/2). Give it units (25mm, 30deg) to have them checked.`);
    d.text('Description', 'description', { placeholder: 'optional' });
  },
  beforeOk(d) {
    if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(d.f.varName || '')) throw new Error('Give the variable a name (letters, digits, _)');
    d.f.name = '#' + d.f.varName;
  },
};

FEATURES.fillet = {
  label: 'Fillet', icon: icons.fillet,
  defaults: () => ({ edges: [], radius: 2, tangentPropagation: true }),
  build(d) {
    d.seg('filletType', [['edge', 'Edge fillet'], ['face', 'Face fillet'], ['full', 'Full round']], { disabled: ['face', 'full'], cls: 'tabs' });
    d.selField('Edges or faces to fillet', 'edges', ['edge', 'face']);
    edgeSizeField(d, 'Radius', 'radius');
    d.checkbox('Tangent propagation', 'tangentPropagation');
  },
  manipulators: edgeManips('radius'),
  onOpen: (d) => edgeMaxSoon(d, 'radius'),
  onChange: (d, key) => { if (key === 'edges') edgeMaxSoon(d, 'radius'); },
  errorHint: (d) => edgeMaxHint(d, 'radius'),
};

FEATURES.chamfer = {
  label: 'Chamfer', icon: icons.chamfer,
  defaults: () => ({ edges: [], distance: 1, chamferType: 'equal', distance2: 2, angle: 45, flip: false }),
  build(d) {
    const t = d.f.chamferType || 'equal';
    // chamfers saved before these types (or made by an agent) lack the other values: show what the engine uses
    if (t === 'twoDistance' && d.f.distance2 == null) d.f.distance2 = d.f.distance ?? 2;
    if (t === 'distanceAngle' && d.f.angle == null) d.f.angle = 45;
    d.select('Chamfer type', 'chamferType', [['equal', 'Equal distance'], ['twoDistance', 'Two distances'],
      ['distanceAngle', 'Distance and angle']]);
    d.selField('Edges or faces to chamfer', 'edges', ['edge', 'face']);
    edgeSizeField(d, t === 'twoDistance' ? 'Distance 1' : 'Distance', 'distance');
    if (t === 'twoDistance') d.number('Distance 2', 'distance2');
    if (t === 'distanceAngle') d.number('Angle', 'angle', { unit: 'deg' });
    if (t !== 'equal') {
      d.checkbox('Swap sides', 'flip');
      d.note(t === 'twoDistance'
        ? 'Distance 1 runs along the selected face (or one face of each picked edge). Swap sides if it lands on the wrong one.'
        : 'The distance runs along the selected face (or one face of each picked edge); the angle is measured from that face.');
    }
  },
  manipulators: edgeManips('distance'),
  onOpen: (d) => edgeMaxSoon(d, 'distance'),
  onChange: (d, key) => { if (['edges', 'chamferType', 'distance2', 'angle', 'flip'].includes(key)) edgeMaxSoon(d, 'distance'); },
  errorHint: (d) => edgeMaxHint(d, 'distance'),
};

const partField = (d, label = 'Parts') => d.selField(label, 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select parts…' });

FEATURES.plane = {
  label: 'Plane', icon: icons.plane,
  defaults: () => ({ planeType: 'offset', ref: null, offset: 10, flip: false, ref2: null, point: null, line: null, angle: 45, position: 50, points: [], flipNormal: false }),
  build(d) {
    d.select('Plane type', 'planeType', [['offset', 'Offset'], ['planePoint', 'Plane point'], ['midPlane', 'Mid plane'],
      ['lineAngle', 'Line angle'], ['pointNormal', 'Point normal'], ['threePoint', 'Three point']]);
    const PT = ['edge', 'face', 'plane', 'skline', 'skcurve'];
    switch (d.f.planeType) {
      case 'planePoint':
        d.selField('Plane or face', 'ref', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Plane to copy…' });
        d.selField('Through point', 'point', PT, { single: true, placeholder: 'Edge, circle (its centre) or face…' });
        d.note('A plane parallel to the first selection, moved to pass through the point.');
        break;
      case 'midPlane':
        d.selField('First plane or face', 'ref', ['plane', 'face'], { single: true, filter: planarFace });
        d.selField('Second plane or face', 'ref2', ['plane', 'face'], { single: true, filter: planarFace });
        d.note('Halfway between two parallel faces, e.g. the middle of a wall.');
        break;
      case 'lineAngle':
        d.selField('Line', 'line', ['edge', 'skline'], { single: true, placeholder: 'Straight edge or sketch line…' });
        d.selField('Measured from (optional)', 'ref', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Default: the horizontal plane' });
        d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg', min: -360 });
        break;
      case 'pointNormal':
        d.selField('Edge or curve', 'line', ['edge', 'skline', 'skcurve'], { single: true, placeholder: 'Edge, e.g. a sweep path…' });
        d.number('Position along it', 'position', { unit: '%', min: 0 });
        d.note('Perpendicular to the edge: 0% = start, 50% = middle, 100% = end.');
        break;
      case 'threePoint':
        d.selField('Three points', 'points', PT, { placeholder: 'Three edges, circles (centres) or faces…' });
        break;
      default:
        d.selField('Entities', 'ref', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a plane or planar face…' });
        d.number('Offset distance', 'offset', { flipKey: 'flip', min: -1e9 });
    }
    if (d.f.planeType !== 'offset') d.checkbox('Flip normal', 'flipNormal');
  },
  manipulators(d, res) {
    if (d.f.planeType === 'lineAngle' && d.f.line) {
      const base = d.baseResult || res;
      const L = lineOf(d.f.line, base);
      if (!L) return [];
      const n0 = d.f.ref ? refFrame(d.f.ref, base)?.n : null;
      let r0 = n0 || (Math.abs(L.dir[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0]);
      const k = r0.reduce((s2, v, i) => s2 + v * L.dir[i], 0);
      r0 = r0.map((v, i) => v - L.dir[i] * k);
      const mid = L.a.map((v, i) => (v + L.b[i]) / 2);
      return [angleManip(d, 'angle', mid, L.dir, r0, { flipKey: 'flip', max: 180 })];
    }
    if (d.f.planeType !== 'offset' || !d.f.ref) return [];
    const fr = refFrame(d.f.ref, res);
    if (!fr) return [];
    return [linearManip(d, 'offset', fr.o, fr.n, { flipKey: 'flip' })];
  },
};

// ---- drag arrows shared by several features
// A plane/face reference's centre and normal from the current regeneration result.
function refFrame(ref, res) {
  if (ref.kind === 'face') return ref.c && ref.n ? { o: ref.c, n: ref.n } : null;
  const N = { Top: [0, 0, 1], Front: [0, -1, 0], Right: [1, 0, 0] };
  if (ref.kind === 'plane' && !ref.datum) return N[ref.name] ? { o: [0, 0, 0], n: N[ref.name] } : null;
  const pl = res?.planes?.find((p) => p.id === (ref.datum || ref.id));
  return pl ? { o: pl.frame.o, n: pl.frame.n } : null;
}

// One arrow that drags a length field. dir is the direction the value grows in.
// max: optional () => largest value (unscaled) or null; the arrow stops there and shows a stop mark.
function linearManip(d, key, o, dir, { flipKey, scale = 1, min = 0.01, max = null } = {}) {
  const sign = flipKey && d.f[flipKey] ? -1 : 1;
  const m = {
    o, d: dir.map((x) => x * sign), value: (d.num(key) || 0) * scale,
    get max() { const x = max?.(); return x == null ? null : x * scale; },
    onChange(v) {
      if (v < 0 && flipKey) { d.f[flipKey] = !d.f[flipKey]; d.rebuild(); m.d = m.d.map((x) => -x); v = -v; }
      v = Math.max(v, min * scale);
      v = Math.round(v * 100) / 100;
      const mx = m.max;
      if (mx != null && v > mx) v = mx;   // stop at the largest size that builds
      m.value = v;
      d.setLive(key, v / scale);
      vp.layoutManips(); vp.requestRender();
    },
  };
  return m;
}

function partCenter(part) {
  const bb = part?.bbox;
  if (bb) return [(bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2];
  const v = part?.verts;
  if (!v?.length) return null;
  const lo = [1e18, 1e18, 1e18], hi = [-1e18, -1e18, -1e18];
  for (let i = 0; i < v.length; i++) { lo[i % 3] = Math.min(lo[i % 3], v[i]); hi[i % 3] = Math.max(hi[i % 3], v[i]); }
  return lo.map((x, i) => (x + hi[i]) / 2);
}

// A rotating handle that drags an angle field (degrees) around an axis.
function angleManip(d, key, o, axis, r0, { flipKey, min = 0, max = 360 } = {}) {
  const sign = flipKey && d.f[flipKey] ? -1 : 1;
  const m = {
    kind: 'angle', o, axis: axis.map((x) => x * sign), r0, value: d.num(key) || 0,
    onChange(v) {
      if (v < 0 && flipKey) { d.f[flipKey] = !d.f[flipKey]; d.rebuild(); m.axis = m.axis.map((x) => -x); v = -v; }
      v = Math.min(Math.max(Math.round(v), min), max);
      m.value = v;
      d.setLive(key, v);
      vp.layoutManips(); vp.requestRender();
    },
  };
  return m;
}

// A straight edge or sketch line as world points + unit direction.
function lineOf(ref, res) {
  let a, b;
  if (ref.kind === 'skline') {
    const sk = res?.sketches?.find((q) => q.id === ref.sketch);
    if (!sk || !ref.a) return null;
    const F = sk.frame, W = (p) => [0, 1, 2].map((i) => F.o[i] + F.x[i] * p[0] + F.y[i] * p[1]);
    a = W(ref.a); b = W(ref.b);
  } else {
    const pe = res?.parts?.find((q) => q.id === ref.part);
    const e = pe?.edges?.[+String(ref.key || '').split('|')[2]];
    if (e?.kind !== 'line') return null;
    a = e.a; b = e.b;
  }
  const t = b.map((v, i) => v - a[i]);
  const L = Math.hypot(...t) || 1;
  return { a, b, dir: t.map((v) => v / L) };
}

const perpTo = (a) => {
  const ref = Math.abs(a[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  const k = ref[0] * a[0] + ref[1] * a[1] + ref[2] * a[2];
  const v = ref.map((x, i) => x - a[i] * k);
  const L = Math.hypot(...v) || 1;
  return v.map((x) => x / L);
};

// Where an edge sits and which way is "out" of its part (from the part's centre, square to the edge).
function edgeArrow(ref, res) {
  if (!ref?.c) return null;
  const part = res?.parts?.find((p) => p.id === ref.part);
  const ctr = partCenter(part);
  if (!ctr) return null;
  const idx = +String(ref.key || '').split('|')[2];
  const e = Number.isFinite(idx) ? part.edges?.[idx] : null;
  let out = ref.c.map((v, i) => v - ctr[i]);
  if (e?.kind === 'line' && e.a && e.b) {
    const t = e.b.map((v, i) => v - e.a[i]);
    const tl = Math.hypot(...t) || 1;
    const k = out.reduce((s, v, i) => s + v * t[i], 0) / (tl * tl);
    out = out.map((v, i) => v - t[i] * k);
  } else if (e?.kind === 'circle' && e.center) {
    out = ref.c.map((v, i) => v - e.center[i]);
  }
  const L = Math.hypot(...out);
  if (L < 1e-9) return null;
  return { o: ref.c, d: out.map((v) => v / L) };
}

function edgeManips(key) {
  return (d, res) => {
    const first = (d.f.edges || []).find((r) => r.kind === 'edge');
    const a = edgeArrow(first, d.baseResult || res);
    // the arrow stops at the largest size that builds (once the engine has found it)
    return a ? [linearManip(d, key, a.o, a.d, { max: () => edgeMaxNow(d) })] : [];
  };
}

// ---- Largest fillet radius / chamfer distance that builds (engine bisection, /api/edge/max)
// d.edgeMax = { sig, state: 'busy'|'ok'|'error', value, limit, error }
const edgeSig = (d) => JSON.stringify([(d.f.edges || []).map((r) => r.key || r.c),
  d.f.type === 'chamfer' ? [d.f.chamferType, d.f.distance2, d.f.angle, !!d.f.flip] : null]);
const edgeMaxNow = (d) => (d.edgeMax?.state === 'ok' && d.edgeMax.sig === edgeSig(d) ? d.edgeMax.value : null);

function edgeMaxRequest(d, key) {
  const sig = edgeSig(d);
  if (!(d.f.edges || []).length) { d.edgeMax = null; edgeMaxPaint(d); return Promise.resolve(null); }
  if (d.edgeMax?.sig === sig && d.edgeMax.promise) return d.edgeMax.promise;
  const job = { sig, state: 'busy' };
  d.edgeMax = job;
  edgeMaxPaint(d);
  job.promise = api('/api/edge/max', { features: engineFeatures(d.previewFeatures()), index: d.index, budget: 8 })
    .then((r) => {
      if (r?.error) Object.assign(job, { state: 'error', error: r.error });
      else Object.assign(job, { state: 'ok', value: r.max, limit: r.limit, complete: r.complete });
    })
    .catch((e) => Object.assign(job, { state: 'error', error: e.message }))
    .then(() => {
      if (d.edgeMax !== job || activeDialog() !== d) return job;
      edgeMaxPaint(d);
      // a size already past the limit: say so in the error box
      if (job.state === 'ok' && d.lastResult?.errors?.[d.f.id]) d.runPreview();
      vp.layoutManips(); vp.requestRender();
      return job;
    });
  return job.promise;
}

function edgeMaxSoon(d, key) {
  clearTimeout(d._edgeMaxT);
  d._edgeMaxT = setTimeout(() => { if (activeDialog() === d) edgeMaxRequest(d, key); }, 400);
}

function edgeMaxPaint(d) {
  const n = d._edgeMaxNote;
  if (!n) return;
  const m = d.edgeMax?.sig === edgeSig(d) ? d.edgeMax : null;
  const unit = d.f.type === 'fillet' ? 'radius' : 'distance';
  n.hidden = !m;
  n.classList.toggle('err', m?.state === 'error');
  if (!m) return;
  if (m.state === 'busy') n.textContent = `Finding the largest ${unit}…`;
  else if (m.state === 'error') n.textContent = m.error;
  else n.textContent = `Largest ${unit} that builds: ${+m.value.toFixed(3)} mm${m.complete === false ? ' (search stopped early)' : ''}`;
}

function edgeMaxHint(d, key) {
  const mx = edgeMaxNow(d);
  return mx != null && d.num(key) > mx ? `. The largest that builds is ${+mx.toFixed(3)} mm (Max).` : '';
}

// Number field + "Max" button that sets the largest size that builds.
function edgeSizeField(d, label, key) {
  const inp = d.number(label, key);
  const btn = el('button', { class: 'fd-max', title: `Set the largest ${label.toLowerCase()} that still builds`,
    onclick: async () => {
      btn.disabled = true;
      try {
        const job = await edgeMaxRequest(d, key);
        if (activeDialog() !== d) return;
        if (job?.state === 'ok') d.setLive(key, job.value);
        else if (job?.state === 'error') toast(job.error);
        else toast('Select edges first');
      } finally { btn.disabled = false; }
    } }, 'Max');
  inp.parentElement.append(btn);
  d._edgeMaxNote = el('div', { class: 'fd-note fd-maxnote', hidden: true });
  d.body.append(d._edgeMaxNote);
  edgeMaxPaint(d);
}

FEATURES.shell = {
  label: 'Shell', icon: icons.shell,
  defaults: () => ({ faces: [], thickness: 2, outward: false }),
  build(d) {
    d.selField('Faces to remove', 'faces', ['face']);
    d.number('Thickness', 'thickness');
    d.checkbox('Shell outside', 'outward');
  },
  manipulators(d) {
    const f = (d.f.faces || [])[0];
    if (!f?.c || !f?.n) return [];
    // the wall grows into the part (or outwards with "Shell outside")
    return [linearManip(d, 'thickness', f.c, d.f.outward ? f.n : f.n.map((x) => -x))];
  },
};

FEATURES.mirror = {
  label: 'Mirror', icon: icons.mirror,
  defaults: () => ({ mirrorType: 'part', parts: [], plane: null, op: 'new' }),
  build(d) {
    d.seg('mirrorType', [['part', 'Part mirror'], ['feature', 'Feature mirror'], ['face', 'Face mirror']], { disabled: ['feature', 'face'], cls: 'tabs' });
    partField(d, 'Entities to mirror');
    d.selField('Mirror plane', 'plane', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a plane or planar face…' });
    d.seg('op', [['new', 'New'], ['add', 'Add']]);
  },
};

FEATURES.linearPattern = {
  label: 'Linear pattern', icon: icons.pattern,
  defaults: () => ({ parts: [], direction: null, distance: 20, count: 3, flip: false, op: 'new' }),
  build(d) {
    partField(d, 'Entities to pattern');
    d.selField('Direction', 'direction', ['edge', 'face'], { single: true, placeholder: 'Select an edge or planar face…' });
    d.number('Distance', 'distance', { flipKey: 'flip' });
    d.number('Instance count', 'count', { unit: '', min: 2 });
    d.seg('op', [['new', 'New'], ['add', 'Add']]);
  },
  beforeOk(d) { if (!isExpr(d.f.count)) d.f.count = Math.round(d.f.count); },
  manipulators(d, res) {
    const dirRef = d.f.direction;
    const p = (d.f.parts || [])[0];
    const part = res?.parts?.find((q) => q.id === (p?.part || p));
    const ctr = partCenter(part);
    if (!dirRef || !ctr) return [];
    let dir = dirRef.n;
    if (!dir && dirRef.kind === 'edge') {
      const pe = res.parts.find((q) => q.id === dirRef.part);
      const e = pe?.edges?.[+String(dirRef.key || '').split('|')[2]];
      if (e?.kind === 'line') { const t = e.b.map((v, i) => v - e.a[i]); const L = Math.hypot(...t) || 1; dir = t.map((v) => v / L); }
      else if (e?.kind === 'circle') dir = e.axis;
    }
    if (!dir) return [];
    return [linearManip(d, 'distance', ctr, dir, { flipKey: 'flip' })];
  },
};

FEATURES.circularPattern = {
  label: 'Circular pattern', icon: icons.circularPattern,
  defaults: () => ({ parts: [], axis: null, angle: 360, count: 4, flip: false, op: 'new' }),
  build(d) {
    partField(d, 'Entities to pattern');
    d.selField('Axis of pattern', 'axis', ['edge'], { single: true, placeholder: 'Select a circular or straight edge…' });
    d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg' });
    d.number('Instance count', 'count', { unit: '', min: 2 });
    d.seg('op', [['new', 'New'], ['add', 'Add']]);
  },
  beforeOk(d) { if (!isExpr(d.f.count)) d.f.count = Math.round(d.f.count); },
  manipulators(d, res) {
    const ref = d.f.axis;
    const base = d.baseResult || res;
    const pe = base?.parts?.find((q) => q.id === ref?.part);
    const e = pe?.edges?.[+String(ref?.key || '').split('|')[2]];
    let o, axis;
    if (e?.kind === 'circle') { o = e.center; axis = e.axis; }
    else if (e?.kind === 'line') { o = e.a; const t = e.b.map((v, i) => v - e.a[i]); const L = Math.hypot(...t) || 1; axis = t.map((v) => v / L); }
    if (!o || !axis) return [];
    const p = (d.f.parts || [])[0];
    const ctr = partCenter(base.parts.find((q) => q.id === (p?.part || p)));
    let r0 = ctr ? ctr.map((v, i) => v - o[i]) : perpTo(axis);
    const k = r0.reduce((s2, v, i) => s2 + v * axis[i], 0);
    r0 = r0.map((v, i) => v - axis[i] * k);
    if (Math.hypot(...r0) < 1e-6) r0 = perpTo(axis);
    return [angleManip(d, 'angle', o, axis, r0, { flipKey: 'flip' })];
  },
};

const unitV = (v) => { const L = Math.hypot(...v) || 1; return v.map((x) => x / L); };
// a part's edge or face record (from a regeneration result) for a picked edge/face reference
const pickedGeom = (ref, res) => {
  const pe = res?.parts?.find((q) => q.id === ref?.part);
  const i = +String(ref?.key || '').split('|')[2];
  return ref?.kind === 'edge' ? pe?.edges?.[i] : ref?.kind === 'face' ? pe?.faces?.[i] : null;
};

FEATURES.transform = {
  label: 'Transform', icon: icons.transform,
  defaults: () => ({ transformType: 'translate', parts: [], direction: null, distance: 10, flip: false,
    dx: 0, dy: 0, dz: 0, axis: null, angle: 90, copy: false }),
  build(d) {
    const t = d.f.transformType || 'translate';
    d.select('Transform type', 'transformType', [['translate', 'Translate'], ['translateXYZ', 'Translate XYZ'], ['rotate', 'Rotate']]);
    partField(d, 'Parts to transform');
    if (t === 'translate') {
      d.selField('Direction', 'direction', ['edge', 'face', 'plane'], { single: true, filter: planarFace,
        placeholder: 'Select a straight edge, planar face or plane…' });
      d.number('Distance', 'distance', { flipKey: 'flip', min: -1e9 });
    } else if (t === 'translateXYZ') {
      d.number('X', 'dx', { min: -1e9 });
      d.number('Y', 'dy', { min: -1e9 });
      d.number('Z', 'dz', { min: -1e9 });
    } else {
      d.selField('Axis', 'axis', ['edge', 'face'], { single: true, filter: (r) => r.kind !== 'face' || r.planar === false,
        placeholder: 'Select an edge or cylindrical face…' });
      d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg', min: -1e9 });
    }
    d.checkbox('Copy (keep the original)', 'copy');
  },
  manipulators(d, res) {
    const base = d.beforeResult || d.baseResult || res;
    const p = (d.f.parts || [])[0];
    const ctr = partCenter(base?.parts?.find((q) => q.id === (p?.part || p)));
    const t = d.f.transformType || 'translate';
    if (t === 'translate' && d.f.direction && ctr) {
      const ref = d.f.direction;
      let dir = null;
      if (ref.kind === 'axis') dir = unitV(ref.d);
      else if (ref.kind === 'edge') {
        const e = pickedGeom(ref, base);
        if (e?.kind === 'line') dir = lineOf(ref, base)?.dir;
        else if (e?.kind === 'circle') dir = e.axis;
      } else dir = refFrame(ref, base)?.n;
      return dir ? [linearManip(d, 'distance', ctr, dir, { flipKey: 'flip' })] : [];
    }
    if (t === 'rotate' && d.f.axis) {
      const g = pickedGeom(d.f.axis, base);
      let o, axis;
      if (d.f.axis.kind === 'axis') { o = d.f.axis.o || [0, 0, 0]; axis = unitV(d.f.axis.d); }
      else if (g?.kind === 'circle') { o = g.center; axis = g.axis; }
      else if (g?.kind === 'line') { const L = lineOf(d.f.axis, base); o = L.a; axis = L.dir; }
      else if (g?.axis) { o = g.axisPt; axis = g.axis; }
      if (!o || !axis) return [];
      let r0 = ctr ? ctr.map((v, i) => v - o[i]) : perpTo(axis);
      const k = r0.reduce((s2, v, i) => s2 + v * axis[i], 0);
      r0 = r0.map((v, i) => v - axis[i] * k);
      if (Math.hypot(...r0) < 1e-6) r0 = perpTo(axis);
      return [angleManip(d, 'angle', o, axis, r0, { flipKey: 'flip' })];
    }
    return [];
  },
};

FEATURES.boolean = {
  label: 'Boolean', icon: icons.boolean,
  defaults: () => ({ op: 'union', tools: [], targets: [], keepTools: false }),
  build(d) {
    d.seg('op', [['union', 'Union'], ['subtract', 'Subtract'], ['intersect', 'Intersect']]);
    d.selField(d.f.op === 'union' ? 'Tools' : 'Tools (what to remove with)', 'tools', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select parts…' });
    if (d.f.op !== 'union') {
      d.selField('Targets', 'targets', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select parts…' });
      d.checkbox('Keep tools', 'keepTools');
    }
  },
};

FEATURES.sweep = {
  label: 'Sweep', icon: icons.sweep,
  defaults: () => ({ op: 'new', regions: [], path: [], profileControl: 'frenet', mergeAll: true }),
  build(d) {
    bodyTabs(d);
    if (isSurf(d)) d.selField('Profile curves or regions to sweep', 'regions', ['region', 'face', ...CURVES], { filter: planarFace, placeholder: 'Select sketch curves or regions…' });
    else d.selField('Faces and sketch regions to sweep', 'regions', ['region', 'face'], { filter: planarFace });
    d.selField('Sweep path', 'path', ['skline', 'skcurve', 'edge'], { placeholder: 'Select sketch curves, edges or a helix…' });
    d.select('Profile control', 'profileControl', [['frenet', 'Follow path (Frenet)'], ['fixed', 'Keep orientation']]);
    if (d.f.op !== 'new' && !isSurf(d)) d.checkbox('Merge with all', 'mergeAll');
  },
};

FEATURES.loft = {
  label: 'Loft', icon: icons.loft,
  defaults: () => ({ op: 'new', profiles: [], ruled: false, closed: false, mergeAll: true }),
  build(d) {
    bodyTabs(d);
    d.selField('Profiles (in order)', 'profiles', isSurf(d) ? ['region', 'face', 'skline', 'skcurve'] : ['region', 'face'], { filter: planarFace, placeholder: 'Select at least two profiles…' });
    d.checkbox('Ruled (straight sections)', 'ruled');
    d.checkbox('Close loft back to the first profile', 'closed');
    if (d.f.op !== 'new' && !isSurf(d)) d.checkbox('Merge with all', 'mergeAll');
  },
};

// ---------------------------------------------------------------- helix and surface features
const surfField = (d, label = 'Surfaces or faces') =>
  d.selField(label, 'surfaces', ['face', 'part'], { placeholder: 'Select a surface, or faces of a part…' });

FEATURES.helix = {
  label: 'Helix', icon: icons.helix,
  defaults: () => ({ base: null, mode: 'pitchHeight', pitch: 5, height: 30, turns: 6, radius: 10, setRadius: false, leftHanded: false, flip: false, startAngle: 0 }),
  build(d) {
    d.selField('Around', 'base', ['skcurve', 'skline', 'edge', 'face', 'plane'], { single: true, placeholder: 'Select a circle, cylinder, axis edge or plane…' });
    d.select('Size by', 'mode', [['pitchHeight', 'Pitch and height'], ['turnsHeight', 'Turns and height'], ['pitchTurns', 'Pitch and turns']]);
    if (d.f.mode !== 'turnsHeight') d.number('Pitch', 'pitch');
    if (d.f.mode !== 'pitchTurns') d.number('Height', 'height', { flipKey: 'flip' });
    if (d.f.mode !== 'pitchHeight') d.number('Turns', 'turns', { unit: '' });
    const b = d.f.base;
    const hasR = b && (b.kind === 'face' ? b.planar === false : b.kind === 'skcurve' || b.kind === 'edge');
    if (hasR) d.checkbox('Set the radius (instead of the picked circle\'s)', 'setRadius');
    if (!hasR || d.f.setRadius) d.number('Radius', 'radius');
    d.number('Start angle', 'startAngle', { unit: 'deg' });
    d.checkbox('Left-handed', 'leftHanded');
    d.note('Sweep a profile along the helix for a spring or thread: sketch it on a plane through the axis, at the helix start.');
  },
};

FEATURES.thicken = {
  label: 'Thicken', icon: icons.thicken,
  defaults: () => ({ surfaces: [], thickness: 2, side: 'one', flip: false, op: 'new', keepSurface: false, mergeAll: true }),
  build(d) {
    d.seg('op', [['new', 'New'], ['add', 'Add'], ['remove', 'Remove'], ['intersect', 'Intersect']]);
    surfField(d, 'Surfaces or faces to thicken');
    d.seg('side', [['one', 'One side'], ['both', 'Both sides']]);
    d.number('Thickness', 'thickness', d.f.side === 'one' ? { flipKey: 'flip' } : {});
    d.checkbox('Keep the surface', 'keepSurface');
  },
  manipulators(d) {
    const f = (d.f.surfaces || []).find((r) => r.kind === 'face');
    if (!f?.c || !f?.n || d.f.side !== 'one') return [];
    return [linearManip(d, 'thickness', f.c, f.n, { flipKey: 'flip' })];
  },
};

FEATURES.offsetSurface = {
  label: 'Offset surface', icon: icons.offsetSurface,
  defaults: () => ({ surfaces: [], distance: 5, flip: false }),
  build(d) {
    surfField(d, 'Surfaces or faces to offset');
    d.number('Distance', 'distance', { flipKey: 'flip' });
  },
  manipulators(d) {
    const f = (d.f.surfaces || []).find((r) => r.kind === 'face');
    return f?.c && f?.n ? [linearManip(d, 'distance', f.c, f.n, { flipKey: 'flip', min: 0 })] : [];
  },
};

FEATURES.fillSurface = {
  label: 'Fill', icon: icons.fillSurface,
  defaults: () => ({ edges: [], tangent: false }),
  build(d) {
    d.selField('Boundary (a closed loop)', 'edges', ['edge', 'skline', 'skcurve'], { placeholder: 'Select edges or sketch curves…' });
    d.checkbox('Tangent to the faces next to picked edges', 'tangent');
  },
};

FEATURES.knit = {
  label: 'Knit', icon: icons.knit,
  defaults: () => ({ parts: [], tolerance: 0.01, makeSolid: true }),
  build(d) {
    d.selField('Surfaces to join', 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select surfaces…' });
    d.number('Gap tolerance', 'tolerance');
    d.checkbox('Make a solid when they close up', 'makeSolid');
  },
};

FEATURES.deleteFace = {
  label: 'Delete face', icon: icons.deleteFace,
  defaults: () => ({ faces: [], heal: true }),
  build(d) {
    d.selField('Faces to delete', 'faces', ['face']);
    d.checkbox('Heal (close the gap so the part stays solid)', 'heal');
    if (!d.f.heal) d.note('Without healing, the part becomes an open surface.');
  },
};

FEATURES.trimSurface = {
  label: 'Trim surface', icon: icons.trimSurface,
  defaults: () => ({ parts: [], tool: null, flip: false }),
  build(d) {
    d.selField('Surfaces to trim', 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select surfaces…' });
    d.selField('Trim with', 'tool', ['plane', 'face', 'part'], { single: true, placeholder: 'Select a plane, face or solid…' });
    d.body.append(el('div', { class: 'field' }, el('label', {}, 'Keep the other side'),
      el('button', { class: 'flip' + (d.f.flip ? ' on' : ''), html: icons.flip, onclick: () => d.set('flip', !d.f.flip, { rebuild: true }) })));
  },
};

FEATURES.split = {
  label: 'Split', icon: icons.split,
  defaults: () => ({ splitType: 'part', parts: [], tool: null }),
  build(d) {
    d.seg('splitType', [['part', 'Part'], ['face', 'Face']], { disabled: ['face'], cls: 'tabs' });
    d.selField('Parts to split', 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'Select parts…' });
    d.selField('Entity to split with', 'tool', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a plane or planar face…' });
  },
};

FEATURES.derived = {
  label: 'Derived', icon: icons.derived,
  defaults: () => ({ doc: null, tab: null, parts: [], names: {} }),
  build(d) {
    const box = el('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } });
    d.body.append(box);
    const field = (label, ctrl) => el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, ctrl));
    const docSel = el('select', {}, el('option', { value: '' }, 'Loading documents…'));
    const tabSel = el('select', { disabled: true }, el('option', { value: '' }, '—'));
    const partsBox = el('div', { class: 'selbox' }, el('div', { class: 'ph' }, 'Choose a Part Design'));
    box.append(field('Document', docSel), field('Part Design', tabSel), el('div', {}, el('div', { class: 'selbox-label' }, 'Parts to derive'), partsBox));
    box.append(el('div', { class: 'fd-note' }, 'Derived parts stay linked: when the source changes, this Part Design updates.'));
    const loadParts = async () => {
      partsBox.innerHTML = '';
      if (!d.f.doc || !d.f.tab) { partsBox.append(el('div', { class: 'ph' }, 'Choose a Part Design')); return; }
      partsBox.append(el('div', { class: 'ph' }, 'Rebuilding source…'));
      try {
        const doc = d._docCache?.[d.f.doc] || (await api(`/api/doc?name=${encodeURIComponent(d.f.doc)}`));
        (d._docCache ||= {})[d.f.doc] = doc;
        const st = doc.tabs.find((t) => t.id === d.f.tab);
        const res = await api('/api/regen', { features: engineFeatures(st.features), rollback: st.rollback ?? null });
        partsBox.innerHTML = '';
        if (!res.parts.length) partsBox.append(el('div', { class: 'ph' }, 'That Part Design has no parts'));
        for (const p of res.parts) {
          const name = st.partNames?.[p.id] || p.defaultName;
          const cb = el('input', { type: 'checkbox', checked: d.f.parts.includes(p.id), onchange: (e) => {
            d.f.parts = e.target.checked ? [...d.f.parts, p.id] : d.f.parts.filter((x) => x !== p.id);
            d.f.names = { ...d.f.names, [p.id]: name };
            d.preview();
          } });
          partsBox.append(el('label', { class: 'check', style: { height: '24px' } }, cb, name));
        }
      } catch (e) { partsBox.innerHTML = ''; partsBox.append(el('div', { class: 'ph' }, 'Could not load: ' + e.message)); }
    };
    const fillTabs = async () => {
      tabSel.innerHTML = '';
      if (!d.f.doc) { tabSel.disabled = true; return; }
      const doc = d._docCache?.[d.f.doc] || (await api(`/api/doc?name=${encodeURIComponent(d.f.doc)}`));
      (d._docCache ||= {})[d.f.doc] = doc;
      const studiosList = doc.tabs.filter((t) => t.type === 'partStudio' && !(d.f.doc === app.docName && t.id === d.studio.id));
      tabSel.disabled = false;
      tabSel.append(el('option', { value: '' }, 'Choose…'), ...studiosList.map((t) => el('option', { value: t.id, selected: t.id === d.f.tab }, t.name)));
      loadParts();
    };
    docSel.addEventListener('change', () => { d.f.doc = docSel.value || null; d.f.tab = null; d.f.parts = []; fillTabs(); d.preview(); });
    tabSel.addEventListener('change', () => { d.f.tab = tabSel.value || null; d.f.parts = []; loadParts(); d.preview(); });
    api('/api/docs').then((docs) => {
      docSel.innerHTML = '';
      docSel.append(el('option', { value: '' }, 'Choose…'), ...docs.map((x) => el('option', { value: x.name, selected: x.name === d.f.doc }, x.name + (x.name === app.docName ? ' (this document)' : ''))));
      if (d.f.doc) fillTabs();
    }).catch(() => { docSel.innerHTML = '<option>Could not list documents</option>'; });
  },
};

export const IMPORT_ACCEPT = '.step,.stp,.iges,.igs,.brep,.brp,.stl,.obj,.3mf,.ply,.off,.amf';

// send a model file to the engine, which keeps it with the documents; returns {file, name, size}
export async function uploadModel(file) {
  const r = await fetch(`/api/import/upload?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

FEATURES.import = {
  label: 'Import', icon: icons.importModel,
  defaults: () => ({ file: null, label: '', units: 'mm', placement: 'floor', bodies: 'auto', position: [0, 0, 0], rotation: [0, 0, 0], maxTriangles: 60000 }),
  build(d) {
    const status = el('div', { class: 'fd-note' }, d.f.file ? d.f.label : 'STEP, IGES, BREP, STL, OBJ, 3MF or PLY');
    const pick = el('input', { type: 'file', accept: IMPORT_ACCEPT, style: { display: 'none' } });
    const btn = el('button', { class: 'btn', onclick: () => pick.click() }, d.f.file ? 'Replace file…' : 'Choose file…');
    pick.addEventListener('change', async () => {
      const file = pick.files[0];
      if (!file) return;
      status.textContent = `Uploading ${file.name}…`;
      try {
        const up = await uploadModel(file);
        d.f.label = up.name;
        if (d.isNew && /^Import \d+$/.test(d.f.name || '')) d.f.name = up.name.replace(/\.[^.]+$/, '');
        d.set('file', up.file, { rebuild: true });
      } catch (e) { status.textContent = 'Could not import: ' + e.message; }
    });
    d.body.append(el('div', { class: 'field' }, el('label', {}, 'File'), el('div', { class: 'grow', style: { display: 'flex', flexDirection: 'column', gap: '4px' } }, btn, status)), pick);
    d.select('Units in file', 'units', [['mm', 'Millimeter'], ['cm', 'Centimeter'], ['m', 'Meter'], ['in', 'Inch'], ['ft', 'Foot']]);
    d.seg('placement', [['file', 'As in file'], ['center', 'Centered'], ['floor', 'On Top plane']]);
    d.select('Bodies', 'bodies', [['auto', 'Automatic'], ['one', 'One part'], ['separate', 'Separate parts']]);
    const vec = (label, key, unit) => {
      const row = el('div', { class: 'num', style: { display: 'flex', gap: '4px' } });
      [0, 1, 2].forEach((i) => {
        const inp = el('input', { type: 'text', value: String(d.f[key]?.[i] ?? 0), title: ['X', 'Y', 'Z'][i] + ' (' + unit + ')', style: { width: '33%' } });
        inp.addEventListener('change', () => {
          const n = parseValue(inp.value, unit === 'deg' ? 'angle' : 'length', d.env());
          if (!Number.isFinite(n)) { inp.style.borderColor = 'var(--error)'; return; }
          inp.style.borderColor = ''; const v = [...(d.f[key] || [0, 0, 0])]; v[i] = n; d.set(key, v);
        });
        row.append(inp);
      });
      d.body.append(el('div', { class: 'field' }, el('label', {}, label), row));
    };
    vec('Move X Y Z', 'position', 'mm');
    vec('Rotate X Y Z', 'rotation', 'deg');
    if (/\.(stl|obj|3mf|ply|off|amf)$/i.test(d.f.file || d.f.label || '.stl')) {
      d.number('Max triangles', 'maxTriangles', { unit: '', min: 100 });
      d.note('Meshes become solid parts made of triangles. Fillets and shells work best on STEP files.');
    }
  },
};

FEATURES.standard = {
  label: 'Standard part', icon: icons.library,
  defaults: () => ({}),
  build(d) {
    const spec = CATALOG.find((c) => c.kind === d.f.kind);
    if (!spec) { d.note('Standard parts need the FreeCAD engine'); return; }
    d.note(spec.label + (spec.standard ? ` (${spec.standard})` : '') + '. Threads are not modelled.');
    for (const p of spec.params) {
      if (p.type === 'choice') d.select(p.label, p.key, p.options.map((o) => [o, o]));
      else d.number(p.label, p.key, { unit: p.unit || '', min: p.min ?? 0 });
    }
  },
};

FEATURES.sketch = {
  label: 'Sketch', icon: icons.sketch,
  defaults: () => ({ plane: null, sketch: emptySketch(), visible: true }),
  build(d) {
    d.selField('Sketch plane', 'planeRef', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a plane or planar face…' });
    d.note('Sketch tools are in the toolbar. Press Enter or the green check to finish.');
  },
  onOpen(d) {
    if (!d.f.planeRef && d.f.plane) {
      const p = d.f.plane;
      d.f.planeRef = typeof p === 'string'
        ? { kind: 'plane', name: p, key: 'p|' + p, label: p + ' plane' }
        : p.kind === 'datum' ? { kind: 'plane', datum: p.id, key: 'p|' + p.id, label: d.studio.features.find((x) => x.id === p.id)?.name || 'Plane' }
          : { ...p, key: 'face-ref', label: 'Face' };
      d.rebuild();
    }
    if (d.f.planeRef) app.emit('sketch:plane', d);
  },
  onChange(d, key) {
    if (key !== 'planeRef') return;
    const r = d.f.planeRef;
    d.f.plane = !r ? null : r.kind === 'plane' ? (r.datum ? { kind: 'datum', id: r.datum } : r.name) : { kind: 'face', part: r.part, c: r.c, n: r.n };
    if (r) app.emit('sketch:plane', d);
  },
  beforeOk(d) { delete d.f.planeRef; delete d.f.editing; },
  onClose(d) { app.emit('sketch:exit', d); },
};

// ---------------------------------------------------------------- sheet metal and foam board
const SHEET_PRESETS = {
  metal: [['0.5', '0.5 mm sheet'], ['0.8', '0.8 mm sheet'], ['1', '1 mm sheet'], ['1.5', '1.5 mm sheet'], ['2', '2 mm sheet'], ['3', '3 mm plate']],
  foam: [['5', 'Foam board 5 mm (paper faced)'], ['3', 'Foam board 3 mm (paper faced)'], ['6', 'Bare foam sheet 6 mm'], ['10', 'Foam board 10 mm']],
};
const FOLD_STYLES = [['bfold', 'B-fold: strip one thickness wide, square corner'], ['afold', 'A-fold: one cut through the foam'],
  ['vgroove', 'V-groove: two bevel cuts, mitred corner'], ['cfold', 'C-fold: strip two thicknesses wide, folds flat (180°)'],
  ['round', 'Round fold: score lines on the inside, set the radius']];
const isFoam = (f) => f.material === 'foam' || f.foam === true;
// the sheet a flange or fold acts on (its foam setting decides which fold choices make sense)
const sheetOfRef = (d, ref) => (ref?.part ? displayResult(d.studio.id)?.parts?.find((p) => p.id === ref.part)?.sheet : null);

function foldFields(d, foam, { radius = true } = {}) {
  if (foam) {
    d.select('Fold', 'foldStyle', [['', 'Same as the sheet'], ...FOLD_STYLES]);
    if (d.f.foldStyle === 'round') d.number('Inside radius', 'radius');
  } else if (radius) {
    d.number('Bend radius (inside)', 'radius');
    d.number('K-factor', 'kFactor', { unit: '' });
  }
}

FEATURES.sheetBase = {
  label: 'Base flange', icon: icons.sheetBase,
  defaults: () => ({ material: 'metal', regions: [], thickness: 1, radius: 1, kFactor: 0.44, foldStyle: 'bend', depth: 30, flip: false }),
  build(d) {
    d.seg('material', [['metal', 'Sheet metal'], ['foam', 'Foam board']], { cls: 'tabs' });
    d.selField('Sketch region (flat sheet) or sketch lines (bent profile)', 'regions', ['region', 'face', 'skline'],
      { filter: planarFace, placeholder: 'Select a closed region, or a chain of lines…' });
    const foam = isFoam(d.f);
    const presets = SHEET_PRESETS[foam ? 'foam' : 'metal'];
    const cur = presets.find(([v]) => +v === +d.f.thickness);
    d.body.append(el('div', { class: 'field' }, el('label', {}, 'Material'), el('div', { class: 'grow' },
      el('select', { onchange: (e) => { if (e.target.value) d.set('thickness', +e.target.value, { rebuild: true }); } },
        [el('option', { value: '', selected: !cur }, 'Custom thickness'), ...presets.map(([v, l]) => el('option', { value: v, selected: cur?.[0] === v }, l))]))));
    d.number('Thickness', 'thickness', { flipKey: 'flip' });
    if ((d.f.regions || []).some((r) => r.kind === 'skline')) d.number('Depth', 'depth');
    if (foam) {
      d.select('Folds', 'foldStyle', FOLD_STYLES);
      if (d.f.foldStyle === 'round') d.number('Inside radius', 'radius');
      d.note('Foam board folds hinge on the outside paper. Flat pattern marks show where to cut through the foam, take out a strip, bevel or score.');
    } else {
      d.number('Bend radius (inside)', 'radius');
      d.number('K-factor', 'kFactor', { unit: '' });
      d.note('K-factor: where the neutral line sits in the thickness (0 = inside face, 0.5 = middle). About 0.33 to 0.5 for steel and aluminium.');
    }
  },
  onChange(d, key) {
    if (key === 'regions') {
      const lines = (d.f.regions || []).some((r) => r.kind === 'skline');
      if (lines !== !!d.hadLines) { d.hadLines = lines; setTimeout(() => d.rebuild(), 0); }
    }
    if (key !== 'material') return;
    const foam = d.f.material === 'foam';
    d.f.thickness = foam ? 5 : 1;
    d.f.radius = foam ? 0 : 1;
    d.f.kFactor = foam ? 1 : 0.44;
    d.f.foldStyle = foam ? 'bfold' : 'bend';
  },
  beforeOk(d) { d.f.foam = isFoam(d.f); },
};

FEATURES.sheetFlange = {
  label: 'Edge flange', icon: icons.sheetFlange,
  defaults: () => ({ edges: [], length: 20, angle: 90, lengthType: 'outside', position: 'edge', flip: false,
    startOffset: 0, endOffset: 0, relief: 'rect' }),
  build(d) {
    d.selField('Edges of the sheet', 'edges', ['edge', 'face'], { placeholder: 'Select straight edges of the sheet…' });
    const sh = sheetOfRef(d, (d.f.edges || [])[0]);
    d.number('Length', 'length', { flipKey: 'flip' });
    d.number('Angle', 'angle', { unit: 'deg' });
    d.select('Length measured', 'lengthType', [['outside', 'To the outside corner'], ['tangent', 'From the end of the bend']]);
    d.select('Position', 'position', [['edge', 'Bend starts at the edge (adds to the sheet)'], ['flush', 'Outside flush with the edge']]);
    foldFields(d, sh?.foam);
    d.number('Start offset', 'startOffset');
    d.number('End offset', 'endOffset');
    if (+d.f.startOffset > 0 || +d.f.endOffset > 0) {
      d.select('Bend relief', 'relief', [['rect', 'Rectangular'], ['round', 'Rounded'], ['none', 'None']]);
      if (d.f.relief !== 'none') { d.number('Relief width', 'reliefWidth'); d.number('Relief depth', 'reliefDepth'); }
    }
    d.note('An edge picked on the top face bends up, on the bottom face down. The arrow button flips it.');
  },
  onChange(d, key) { if (key === 'edges') d.rebuild(); },
};

FEATURES.sheetBend = {
  label: 'Fold', icon: icons.sheetBend,
  defaults: () => ({ line: null, angle: 90, flip: false, otherSide: false }),
  build(d) {
    d.selField('Fold line (a sketch line on the sheet)', 'line', ['skline'], { single: true, placeholder: 'Select a sketch line…' });
    d.number('Angle', 'angle', { unit: 'deg', flipKey: 'flip' });
    const foam = (displayResult(d.studio.id)?.parts || []).some((p) => p.sheet?.foam);
    foldFields(d, foam);
    d.checkbox('Move the other side', 'otherSide');
    d.note('The line is the middle of the fold. The side joined to the rest of the sheet stays put.');
  },
};

FEATURES.flatPattern = {
  label: 'Flat pattern', icon: icons.flatPattern,
  defaults: () => ({ parts: [] }),
  build(d) {
    d.selField('Sheet parts (empty: all)', 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'All sheet metal parts' });
    d.note('Shows the parts unfolded. Suppress it or move the rollback bar above it to see them folded. Export the cutting template from the part\'s right-click menu.');
  },
};

// a feature type with no dialog: its plugin is missing, turned off or failed (the engine says which)
function noDialog(type, studio, f) {
  const why = (f && displayResultError(studio, f)) || `This window has no dialog for “${type}” features. The plugin that adds them may be missing or turned off (engine menu > Plugins).`;
  toast(why, 6000);
}
const displayResultError = (studio, f) => displayResult(studio.id)?.errors?.[f.id];

export function startFeature(type, studio, preset = {}) {
  const spec = FEATURES[type];
  if (!spec) { noDialog(type, studio); return; }
  const idx = rollbackIndex(studio);
  const f = { id: uid('F'), type, name: nextName(studio, spec.label), ...spec.defaults(), ...preset };
  new FeatureDialog({ studio, feature: f, isNew: true, index: idx }).open();
}

export function editFeature(studio, index) {
  const f = clone(studio.features[index]);
  if (!FEATURES[f.type]) { noDialog(f.type, studio, f); return; }
  new FeatureDialog({ studio, feature: f, isNew: false, index }).open();
}
