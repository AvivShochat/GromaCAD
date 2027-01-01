// Section view. A view-only cut through a Part Design or an Assembly:
// pick a plane or a planar face, drag the arrow or type an offset, flip which side is cut away. Nothing is saved
// in the document and nothing is rebuilt; the cut stays on that tab until "Exit section view".
// Drawing is in viewport.js (setSection / applySection).
import * as THREE from 'three';
import { activeTab, app, displayResult } from './state.js';
import { el, parseLength, toast } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';

const sections = new Map();   // tab id -> { label, o, n, offset, flip }
const PLANES = { Top: [0, 0, 1], Front: [0, -1, 0], Right: [1, 0, 0] };
let dlg = null;
let hooked = false;

export const sectionDialog = () => dlg;
export const sectionOf = (tabId) => sections.get(tabId) || null;
const canSection = (t) => t && (t.type === 'partStudio' || t.type === 'assembly');

// Put the tab's section on the viewport. main.js calls it with rebuild:true right before it rebuilds the parts
// (which applies the section anyway); everything else applies it at once.
export function syncSection(t = activeTab(), { rebuild = false } = {}) {
  let sec = null;
  if (canSection(t)) sec = dlg && dlg.tabId === t.id ? dlg.sec : sections.get(t.id) || null;
  vp.setSection(sec, { apply: !rebuild || !canSection(t) });
  renderChip(t);
}

/** put this cut on a tab (null takes it off), as the dialog's OK would */
export function setSection(t, sec) {
  if (sec) sections.set(t.id, sec); else sections.delete(t.id);
  if (t.id === activeTab().id) syncSection(t);
}

export function exitSection(t = activeTab()) {
  if (dlg) dlg.close();
  sections.delete(t.id);
  syncSection(t);
}

// A plane or planar face (from a viewport hit or a selection ref) as a world point + normal.
export function frameOfHit(hit) {
  const d = hit.obj?.userData || hit.data;       // in the part's own coordinates
  if (d.kind === 'plane') return d.frame ? { o: d.frame.o, n: d.frame.n, label: d.label || d.name + ' plane' } : null;
  if (d.kind === 'face' && d.planar && d.c && d.n) {
    const M = hit.obj.matrixWorld;
    const o = new THREE.Vector3(...d.c).applyMatrix4(M).toArray();
    const n = new THREE.Vector3(...d.n).transformDirection(M).toArray();
    return { o, n, label: 'Planar face' };
  }
  return null;
}

function frameOfRef(ref, t) {
  if (!ref) return null;
  if (ref.kind === 'plane' && !ref.datum && PLANES[ref.name]) return { o: [0, 0, 0], n: PLANES[ref.name], label: ref.name + ' plane' };
  if (ref.kind === 'plane' && ref.datum) {
    const pl = displayResult(t.id)?.planes?.find((p) => p.id === ref.datum);
    return pl ? { o: pl.frame.o, n: pl.frame.n, label: ref.label || 'Plane' } : null;
  }
  if (ref.kind === 'face' && ref.planar && ref.c && ref.n) return { o: ref.c, n: ref.n, label: 'Planar face' };
  return null;
}

// Agent spec -> section: { plane: 'Top'|'Front'|'Right'|<plane feature name or id>, offset, flip } or { origin, normal, offset, flip }
export function sectionFromSpec(spec, t = activeTab()) {
  if (!spec) return null;
  let fr = null;
  if (spec.origin && spec.normal) fr = { o: spec.origin, n: spec.normal, label: 'Plane' };
  else {
    const name = String(spec.plane || 'Front').replace(/ plane$/i, '');
    const key = Object.keys(PLANES).find((k) => k.toLowerCase() === name.toLowerCase());
    if (key) fr = { o: [0, 0, 0], n: PLANES[key], label: key + ' plane' };
    else if (t.type === 'partStudio') {
      const f = t.features.find((x) => x.type === 'plane' && (x.id === spec.plane || x.name === spec.plane));
      const pl = f && displayResult(t.id)?.planes?.find((p) => p.id === f.id);
      if (pl) fr = { o: pl.frame.o, n: pl.frame.n, label: f.name };
    }
  }
  if (!fr) throw new Error(`Section plane ${JSON.stringify(spec.plane)} not found: use Top, Front, Right or a plane feature's name`);
  return { ...fr, offset: +spec.offset || 0, flip: !!spec.flip };
}

export function startSection(t = activeTab(), ref = null) {
  if (!canSection(t)) { toast('Section view works in Part Designs and Assemblies'); return; }
  dlg?.close();
  dlg = new SectionDialog(t, ref);
}

class SectionDialog {
  constructor(t, ref) {
    this.tabId = t.id;
    this.prev = sections.get(t.id) || null;
    const pre = frameOfRef(ref, t) || app.selection.map((s) => frameOfRef(s, t)).find(Boolean);
    this.sec = pre ? { ...pre, offset: 0, flip: false } : this.prev ? { ...this.prev } : { o: [0, 0, 0], n: PLANES.Front, label: 'Front plane', offset: 0, flip: false };
    if (pre) { app.selection = []; app.emit('selection'); }
    const host = document.getElementById('dialogHost');
    host.innerHTML = '';
    this.box = el('div', { class: 'selbox active' });
    this.offInp = el('input', { type: 'text' });
    this.flipBtn = el('button', { class: 'flip', title: 'Cut away the other side', html: icons.flip, onclick: () => this.flip() });
    const quick = el('div', { class: 'seg' }, ...Object.keys(PLANES).map((k) =>
      el('button', { onclick: () => this.setFrame({ o: [0, 0, 0], n: PLANES[k], label: k + ' plane' }) }, k)));
    const applyOff = () => {
      const v = parseLength(this.offInp.value);
      if (Number.isFinite(v)) { this.sec.offset = v; this.offInp.style.borderColor = ''; this.update(); }
      else this.offInp.style.borderColor = 'var(--error)';
    };
    this.offInp.addEventListener('change', applyOff);
    this.offInp.addEventListener('focus', () => setTimeout(() => this.offInp.select(), 0));
    this.offInp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { applyOff(); this.offInp.blur(); e.preventDefault(); e.stopPropagation(); }
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        this.sec.offset = (+this.sec.offset || 0) + (e.key === 'ArrowUp' ? 1 : -1) * (e.shiftKey ? 10 : 1);
        this.update(); e.preventDefault();
      }
      if (e.key === 'Escape') this.offInp.blur();
    });
    const head = el('div', { class: 'fd-head' },
      el('span', { class: 'ico', html: icons.section }), el('div', { class: 'fd-title' }, 'Section view'),
      el('button', { class: 'fd-btn ok', title: 'Accept (Enter)', html: icons.check, onclick: () => this.ok() }),
      el('button', { class: 'fd-btn cancel', title: 'Cancel (Esc)', html: icons.x, onclick: () => this.cancel() }));
    this.root = el('div', { class: 'fdialog section-dialog' }, head,
      el('div', { class: 'fd-body' },
        el('div', { class: 'selbox-label' }, 'Section plane'), this.box, quick,
        el('div', { class: 'field' }, el('label', {}, 'Offset'), el('div', { class: 'num' }, this.offInp, this.flipBtn)),
        el('div', { class: 'fd-note' }, 'View only: the model is not changed. Pick a plane or a planar face, drag the arrow to move the cut.')));
    host.append(this.root);
    app.sectionDialog = this;
    vp.hoverFilter = this.filter = ['plane', 'face'];
    app.emit('asks');
    if (!hooked) { hooked = true; app.on('dialog', (d) => { if (d && dlg) dlg.ok(); }); }   // a feature dialog took the dialog area
    this.update();
  }

  setFrame(fr) {
    this.sec = { ...this.sec, ...fr, offset: 0 };
    this.update();
  }

  flip() { this.sec.flip = !this.sec.flip; this.update(); }

  acceptPick(hit) {
    if (!hit) return;
    const fr = frameOfHit(hit);
    if (!fr) { toast('Pick a plane or a flat face'); return; }
    this.setFrame(fr);
  }

  update() {
    const s = this.sec;
    this.box.innerHTML = '';
    this.box.append(el('div', { class: 'item' }, s.label || 'Plane'));
    if (document.activeElement !== this.offInp) this.offInp.value = `${+(+s.offset).toFixed(3)} mm`;
    this.flipBtn.classList.toggle('on', !!s.flip);
    vp.setSection(s);
    const sg = s.flip ? -1 : 1;   // the arrow points at the side that is cut away
    const m = { o: s.o, d: s.n.map((x) => x * sg), value: (+s.offset || 0) * sg,
      onChange: (v) => {
        v = Math.round(v * 100) / 100;
        m.value = v; s.offset = v * sg;
        this.offInp.value = `${+s.offset} mm`;
        vp.setSection(s, { apply: false });   // moving the plane needs no rebuild: the shared clipping plane moves
        vp.updateSectionCaps();
        vp.layoutManips(); vp.requestRender();
      } };
    this.manip = m;
    vp.setManips([m]);
    renderChip(activeTab());
  }

  ok() {
    sections.set(this.tabId, { ...this.sec });
    this.close();
  }

  cancel() {
    if (this.prev) sections.set(this.tabId, this.prev); else sections.delete(this.tabId);
    this.close();
  }

  close() {
    if (dlg !== this) return;
    dlg = null;
    app.sectionDialog = null;
    if (vp.manips.includes(this.manip)) vp.setManips([]);
    if (vp.hoverFilter === this.filter) vp.hoverFilter = null;
    if (this.root.isConnected) document.getElementById('dialogHost').innerHTML = '';
    const t = activeTab();
    if (t?.id === this.tabId) syncSection(t);
  }
}

// "Section view" chip at the bottom of the viewport while a cut is on: edit it or exit it.
function renderChip(t) {
  let chip = document.getElementById('sectionChip');
  const on = canSection(t) && sections.has(t.id) && !dlg;
  if (!on) { if (chip) chip.hidden = true; return; }
  if (!chip) {
    chip = el('div', { id: 'sectionChip' });
    document.getElementById('viewport').append(chip);
  }
  chip.hidden = false;
  chip.innerHTML = '';
  chip.append(el('span', { class: 'ico', html: icons.section }), el('span', {}, 'Section view'),
    el('a', { onclick: () => startSection(activeTab()) }, 'Edit'),
    el('a', { onclick: () => exitSection(activeTab()) }, 'Exit'));
}
