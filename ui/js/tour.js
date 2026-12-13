// Live demos: guided tours that drive the real app. A visible cursor moves to the real controls and
// clicks them (real pointer / mouse / keyboard events, so the app's own code runs), a spotlight
// highlights the control in use, and a caption card explains each step. The person can pause,
// step, stop, or take over at any time. Tours themselves are scripts in demos.js.
import { vp } from './viewport.js';
import { el } from './util.js';

class Stopped extends Error {}

const sleepRaw = (ms) => new Promise((r) => setTimeout(r, ms));
const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
const ease = (k) => (k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2);

let cur = null;   // the running tour
export const tourRunning = () => !!cur;
export function stopTour() { cur?.stop(); }

// ------------------------------------------------------------------ overlay
function buildOverlay() {
  const block = el('div', { id: 'tourBlock', title: 'A demo is running. Pause or stop it in the card.' });
  const spot = el('div', { id: 'tourSpot', hidden: true });
  const ring = el('div', { id: 'tourRing', hidden: true });
  const cursor = el('div', { id: 'tourCursor', html:
    '<svg width="26" height="30" viewBox="0 0 26 30"><path d="M3 2 L3 24 L9 18.5 L13.2 27.5 L17 25.8 L12.8 17 L21 17 Z" fill="#fff" stroke="#1d2733" stroke-width="1.8" stroke-linejoin="round"/></svg>' });
  const keycap = el('div', { id: 'tourKeys', hidden: true });
  const card = el('div', { id: 'tourCard' });
  document.body.append(block, spot, ring, cursor, keycap, card);
  return { block, spot, ring, cursor, keycap, card };
}

// A target is a CSS selector, an element, a function returning one of those, or {x, y, w, h} in page pixels.
function resolve(target) {
  let t = typeof target === 'function' ? target() : target;
  if (typeof t === 'string') t = document.querySelector(t);
  return t || null;
}
function rectOf(t) {
  if (!t) return null;
  if (t instanceof Element) {
    const r = t.getBoundingClientRect();
    return r.width || r.height ? { x: r.left, y: r.top, w: r.width, h: r.height } : null;
  }
  return { x: t.x, y: t.y, w: t.w || 0, h: t.h || 0 };
}

// ------------------------------------------------------------------ the tour
class Tour {
  constructor(demo, opts = {}) {
    this.demo = demo;
    this.opts = opts;
    this.paused = false;
    this.stopped = false;
    this.skip = false;
    this.speed = Number(localStorage.getItem('groma.tourSpeed')) || 1;
    this.step = 0;
    this.total = demo.steps || 0;
    this.ui = buildOverlay();
    this.pos = { x: innerWidth / 2, y: innerHeight / 2 };
    this.placeCursor(this.pos);
    this.spotTarget = null;
    this.cardTarget = null;
    this.follow = () => {
      if (this.stopped) return;
      this.layoutSpot();
      requestAnimationFrame(this.follow);
    };
    requestAnimationFrame(this.follow);
    // the viewport ignores pointer capture for synthetic pointers (it would throw); restored in end()
    const c = vp.canvas;
    c.setPointerCapture = (id) => { try { HTMLElement.prototype.setPointerCapture.call(c, id); } catch { /* synthetic pointer */ } };
    c.releasePointerCapture = (id) => { try { HTMLElement.prototype.releasePointerCapture.call(c, id); } catch { /* synthetic pointer */ } };
    this.onKey = (e) => {
      if (!e.isTrusted) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); this.stop(); }
      else if (e.key === ' ' && !e.target.closest?.('input, textarea')) { e.preventDefault(); e.stopImmediatePropagation(); this.togglePause(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); e.stopImmediatePropagation(); this.skip = true; }
      else if (!e.target.closest?.('#tourCard')) { e.preventDefault(); e.stopImmediatePropagation(); }   // the demo owns the keyboard
    };
    window.addEventListener('keydown', this.onKey, true);
    this.ui.block.addEventListener('pointerdown', () => this.nudge());
  }

  // ---- flow control
  async gate() {
    if (this.stopped) throw new Stopped();
    while (this.paused) { await sleepRaw(80); if (this.stopped) throw new Stopped(); }
  }
  async sleep(ms) {
    const end = performance.now() + ms / this.speed;
    while (performance.now() < end) {
      await this.gate();
      if (this.skip) { this.skip = false; return; }
      await sleepRaw(40);
    }
    await this.gate();
  }
  // wait until fn() is truthy (returns its value); stops the demo with a message when it never happens
  async until(fn, { timeout = 15000, what = 'the app' } = {}) {
    const t0 = performance.now();
    for (;;) {
      await this.gate();
      let v = null;
      try { v = fn(); } catch { v = null; }
      if (v) return v;
      if (performance.now() - t0 > timeout) throw new Error(`Waited too long for ${what}.`);
      await sleepRaw(60);
    }
  }
  stop() { this.stopped = true; this.paused = false; }
  togglePause() { this.paused = !this.paused; this.renderCard(); }
  nudge() {   // a click on the dimmed app while the demo runs
    this.ui.card.classList.remove('nudge'); void this.ui.card.offsetWidth; this.ui.card.classList.add('nudge');
  }

  // ---- overlay drawing
  placeCursor(p) { this.ui.cursor.style.transform = `translate(${p.x - 3}px, ${p.y - 2}px)`; }
  layoutSpot() {
    const { spot } = this.ui;
    const r = this.spotTarget ? rectOf(resolve(this.spotTarget)) : null;
    if (!r) { spot.hidden = true; } else {
      const pad = this.spotPad ?? 6;
      spot.hidden = false;
      Object.assign(spot.style, { left: r.x - pad + 'px', top: r.y - pad + 'px', width: r.w + 2 * pad + 'px', height: r.h + 2 * pad + 'px' });
      spot.classList.toggle('dim', !!this.spotDim);
    }
    this.layoutCard();
  }
  layoutCard() {
    const c = this.ui.card;
    const cw = c.offsetWidth, ch = c.offsetHeight, M = 10, G = 16;
    const r = this.cardTarget ? rectOf(resolve(this.cardTarget)) : null;
    // keep clear of the open feature dialog / check panel, so the person sees what the demo types there
    const avoid = [...document.querySelectorAll('#dialogHost .fdialog, #checkPanel, #menuHost .ctx')].map(rectOf).filter(Boolean);
    const hits = (x, y) => avoid.some((a) => x < a.x + a.w && x + cw > a.x && y < a.y + a.h && y + ch > a.y)
      || (r && x < r.x + r.w && x + cw > r.x && y < r.y + r.h && y + ch > r.y);
    const fits = (x, y) => x >= M && y >= M && x + cw <= innerWidth - M && y + ch <= innerHeight - M;
    const clampX = (x) => Math.min(Math.max(M, x), innerWidth - cw - M);
    const clampY = (y) => Math.min(Math.max(M, y), innerHeight - ch - M);
    const around = (q) => [
      [clampX(q.x + q.w / 2 - cw / 2), q.y + q.h + G], [clampX(q.x + q.w / 2 - cw / 2), q.y - G - ch],
      [q.x + q.w + G, clampY(q.y)], [q.x - G - cw, clampY(q.y)]];
    const cands = [...(r ? around(r) : []), ...avoid.flatMap(around), [innerWidth - cw - 24, innerHeight - ch - 56], [M + 270, innerHeight - ch - 56]];
    const pick = cands.find(([x, y]) => fits(x, y) && !hits(x, y)) || cands.find(([x, y]) => fits(x, y)) || [M, M];
    c.style.left = Math.round(pick[0]) + 'px'; c.style.top = Math.round(pick[1]) + 'px';
  }
  renderCard(extra) {
    const c = this.ui.card;
    c.innerHTML = '';
    const head = el('div', { class: 'tc-head' },
      el('span', { class: 'tc-badge' }, this.demo.ai ? 'AI demo' : 'Live demo'),
      el('span', { class: 'tc-title' }, this.demo.title),
      this.total ? el('span', { class: 'tc-count' }, `${Math.min(this.step, this.total)} / ${this.total}`) : '');
    const body = el('div', { class: 'tc-body' });
    if (this.text) body.innerHTML = this.text;
    if (this.code) body.append(el('pre', { class: 'tc-code' }, this.code));
    if (extra) body.append(extra);
    const btns = el('div', { class: 'tc-btns' });
    if (!this.finished) {
      btns.append(
        el('button', { class: 'btn', title: this.paused ? 'Continue (Space)' : 'Pause (Space)', onclick: () => this.togglePause() }, this.paused ? '▶ Continue' : '❚❚ Pause'),
        el('button', { class: 'btn', title: 'Skip the wait (→)', onclick: () => { this.skip = true; } }, 'Next ›'),
        el('button', { class: 'btn tc-speed', title: 'Demo speed', onclick: () => {
          this.speed = this.speed >= 2 ? 0.5 : this.speed * 2;
          localStorage.setItem('groma.tourSpeed', this.speed);
          this.renderCard(extra);
        } }, `${this.speed}×`),
        el('span', { class: 'grow' }),
        el('button', { class: 'btn', title: 'Stop the demo (Esc)', onclick: () => this.stop() }, 'Stop'));
    } else if (this.endButtons) btns.append(...this.endButtons);
    c.append(head, body, btns);
    if (this.total) c.append(el('div', { class: 'tc-bar' }, el('div', { style: { width: `${100 * Math.min(this.step, this.total) / this.total}%` } })));
    this.layoutCard();
  }

  // ---- steps for scripts

  // Show a caption. `at` places the card by a control (and spotlights it unless spot: false).
  async say(html, { at = null, spot = true, dim = false, code = null, wait = null, count = true } = {}) {
    await this.gate();
    if (count) this.step++;
    this.text = html; this.code = code;
    this.cardTarget = at; this.spotTarget = spot ? at : null; this.spotDim = dim;
    this.renderCard();
    const words = html.replace(/<[^>]+>/g, ' ').split(/\s+/).filter(Boolean).length;
    await this.sleep(wait ?? Math.min(6500, 1400 + words * 230));
  }
  // Spotlight a control without changing the caption.
  spotlight(target, { dim = false, pad } = {}) { this.spotTarget = target; this.spotDim = dim; this.spotPad = pad; }

  async moveTo(x, y, { over = null, ms = 520 } = {}) {
    const from = { ...this.pos };
    const dist = Math.hypot(x - from.x, y - from.y);
    const n = Math.max(6, Math.round((ms * Math.min(1, 0.35 + dist / 700)) / this.speed / 16));
    for (let i = 1; i <= n; i++) {
      await this.gate();
      const k = ease(i / n);
      this.pos = { x: from.x + (x - from.x) * k, y: from.y + (y - from.y) * k };
      this.placeCursor(this.pos);
      if (over) this.fire(over, 'pointermove', this.pos.x, this.pos.y);
      await frame();
    }
    if (over) { this.fire(over, 'pointermove', x, y); await frame(); await frame(); }
  }
  fire(target, type, x, y, o = {}) {
    const ptr = type.startsWith('pointer');
    const Ctor = ptr ? PointerEvent : MouseEvent;
    const down = type.endsWith('down');
    target.dispatchEvent(new Ctor(type, { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y,
      screenX: x, screenY: y, button: o.button || 0, buttons: down || o.held ? 1 : 0, detail: o.detail || 1,
      shiftKey: !!o.shift, ctrlKey: !!o.ctrl, altKey: !!o.alt, metaKey: false,
      ...(ptr ? { pointerId: 1, pointerType: 'mouse', isPrimary: true, width: 1, height: 1, pressure: down ? 0.5 : 0 } : {}) }));
  }
  ripple(x, y) {
    const r = el('div', { class: 'tour-ripple', style: { left: x + 'px', top: y + 'px' } });
    document.body.append(r);
    setTimeout(() => r.remove(), 700);
  }

  // Move the cursor onto a control and click it, with the control spotlighted.
  async click(target, { spot = true, dbl = false, shift = false, settle = 350, dim = false } = {}) {
    await this.gate();
    const elmt = await this.until(() => { const t = resolve(target); return t && rectOf(t) ? t : null; }, { what: 'a control to appear', timeout: 10000 });
    elmt.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    const r = rectOf(elmt);
    if (spot) this.spotlight(elmt, { dim });
    const x = r.x + r.w / 2, y = r.y + r.h / 2;
    await this.moveTo(x, y);
    this.fire(elmt, 'pointerover', x, y); this.fire(elmt, 'mouseover', x, y);
    await this.sleep(160);
    await this.press(elmt, x, y, { shift });
    if (dbl) { await this.press(elmt, x, y, { shift, detail: 2 }); this.fire(elmt, 'dblclick', x, y, { detail: 2 }); }
    await this.sleep(settle);
    return elmt;
  }
  async press(target, x, y, o = {}) {
    this.ui.cursor.classList.add('down');
    this.ripple(x, y);
    this.fire(target, 'pointerdown', x, y, o); this.fire(target, 'mousedown', x, y, o);
    await sleepRaw(70);
    this.fire(target, 'pointerup', x, y, o); this.fire(target, 'mouseup', x, y, o);
    this.fire(target, 'click', x, y, o);
    this.ui.cursor.classList.remove('down');
  }

  // Click a point of the 3D view, given in canvas pixels or as a world point [x, y, z] / THREE.Vector3.
  async clickView(p, { shift = false, settle = 250 } = {}) {
    const c = vp.canvas;
    const r = c.getBoundingClientRect();
    const s = Array.isArray(p) || p?.isVector3 ? vp.project(p) : p;
    const x = r.left + s.x, y = r.top + s.y;
    await this.moveTo(x, y, { over: c });
    await this.sleep(120);
    await this.press(c, x, y, { shift });
    await this.sleep(settle);
  }
  // Glide the cursor over the 3D view (the app sees the movement: previews, rubber bands, hover)
  async hoverView(p, ms = 520) {
    const c = vp.canvas;
    const r = c.getBoundingClientRect();
    const s = Array.isArray(p) || p?.isVector3 ? vp.project(p) : p;
    await this.moveTo(r.left + s.x, r.top + s.y, { over: c, ms });
  }

  // Press a key or combination ("Shift+E", "Enter", "d") with an on-screen keycap.
  async key(combo, { target = null, show = true } = {}) {
    await this.gate();
    const parts = combo.split('+');
    const k = parts.pop();
    const mods = new Set(parts.map((m) => m.toLowerCase()));
    if (show) {
      const kc = this.ui.keycap;
      kc.innerHTML = '';
      for (const p of [...parts, k]) kc.append(el('kbd', {}, p.length === 1 ? p.toUpperCase() : p));
      kc.hidden = false;
      kc.style.left = Math.min(innerWidth - 160, this.pos.x + 22) + 'px';
      kc.style.top = Math.min(innerHeight - 50, this.pos.y + 22) + 'px';
      clearTimeout(this.kcT);
      this.kcT = setTimeout(() => { kc.hidden = true; }, 1300 / this.speed);
    }
    await this.sleep(260);
    const key = k.length === 1 ? (mods.has('shift') ? k.toUpperCase() : k.toLowerCase()) : k;
    const code = k.length === 1 ? (/\d/.test(k) ? 'Digit' + k : 'Key' + k.toUpperCase()) : k;
    const t = target || document.activeElement || document.body;
    const o = { key, code, bubbles: true, cancelable: true, shiftKey: mods.has('shift'), ctrlKey: mods.has('ctrl'), altKey: mods.has('alt') };
    t.dispatchEvent(new KeyboardEvent('keydown', o));
    t.dispatchEvent(new KeyboardEvent('keyup', o));
    await this.sleep(300);
  }

  // Type into a text field the way a person would (focus, select all, characters one by one), then Enter.
  async type(target, text, { enter = true } = {}) {
    await this.gate();
    const inp = await this.until(() => resolve(target), { what: 'a text field' });
    const r = rectOf(inp);
    if (r && document.activeElement !== inp) await this.click(inp, { settle: 120 });
    inp.focus();
    inp.select?.();
    await this.sleep(150);
    inp.value = '';
    for (const ch of String(text)) {
      await this.gate();
      inp.value += ch;
      inp.dispatchEvent(new InputEvent('input', { bubbles: true, data: ch, inputType: 'insertText' }));
      await sleepRaw(90 / this.speed);
    }
    await this.sleep(250);
    if (enter) await this.key('Enter', { target: inp });
  }

  // ---- end of the tour
  end(result) {
    this.stopped = true;
    window.removeEventListener('keydown', this.onKey, true);
    const c = vp.canvas;
    delete c.setPointerCapture; delete c.releasePointerCapture;
    for (const n of [this.ui.block, this.ui.spot, this.ui.ring, this.ui.cursor, this.ui.keycap]) n.remove();
    if (result?.keepCard) return;
    this.ui.card.remove();
  }
}

// Run a demo: { id, title, steps, ai?, run: async (t) => {...}, after?: (t, how) => buttons[] }.
// The demo's run() gets the Tour; its after() hook returns the buttons for the last card.
export async function runTour(demo) {
  if (cur) cur.stop();
  await sleepRaw(30);
  const t = cur = new Tour(demo);
  document.body.classList.add('touring');
  let how = 'done', err = null;
  try {
    t.text = 'Getting ready…'; t.renderCard();
    await demo.run(t);
  } catch (e) {
    if (e instanceof Stopped) how = 'stopped';
    else { how = 'failed'; err = e; console.warn('demo failed', e); }
  }
  // the final card stays until the person picks what to do next
  t.stopped = false; t.paused = false; t.finished = true;
  for (const n of [t.ui.block, t.ui.spot, t.ui.ring, t.ui.cursor, t.ui.keycap]) n.hidden = true;
  t.ui.block.remove();
  t.spotTarget = null; t.cardTarget = null;
  t.step = t.total;
  t.text = how === 'done' ? (demo.doneText || '<b>That’s it.</b> Everything you saw is real and stays in the demo document: try it yourself, or undo with Ctrl+Z.')
    : how === 'stopped' ? 'Demo stopped. What it made so far is still in the demo document.'
      : `<b>The demo got stuck.</b> ${String(err?.message || err).replace(/</g, '&lt;')} Nothing in your own documents was changed.`;
  t.code = null;
  const close = () => { t.end(); document.body.classList.remove('touring'); if (cur === t) cur = null; };
  t.endButtons = [...(demo.after ? demo.after(t, how, close) : []),
    el('span', { class: 'grow' }), el('button', { class: 'btn', onclick: close }, 'Close')];
  t.renderCard(demo.endExtra?.(t, how));
  window.removeEventListener('keydown', t.onKey, true);
  const c = vp.canvas;
  delete c.setPointerCapture; delete c.releasePointerCapture;
  return how;
}
