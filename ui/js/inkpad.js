// Draw on a picture (the one a comment keeps): pen, arrow, circle and words. What is drawn is kept as shapes too, so it can be
// changed later: [{ tool, color, p: [x, y, x, y, ...], text? }], in parts of the picture's width.
import { el, ico, prompt } from './util.js';

const COLORS = ['#e03131', '#1971c2', '#2f9e44', '#111111'];
const TOOLS = [['pen', 'edit', 'Pen'], ['arrow', 'inkArrow', 'Arrow: from where you start to what it points at'], ['ring', 'circle', 'Circle around something'], ['text', 'inkText', 'Words: click where they go']];
let tool = 'pen', color = COLORS[0];          // as they were last time

function draw(g, w, ink) {
  const th = Math.max(2, w * 0.004);
  for (const s of ink) {
    const p = s.p.map((v) => v * w), n = p.length;
    const way = () => {
      g.beginPath();
      if (s.tool === 'pen') { g.moveTo(p[0], p[1]); if (n === 2) g.lineTo(p[0] + 0.1, p[1]); for (let i = 2; i < n; i += 2) g.lineTo(p[i], p[i + 1]); }
      if (s.tool === 'ring') g.ellipse((p[0] + p[2]) / 2, (p[1] + p[3]) / 2, Math.abs(p[2] - p[0]) / 2, Math.abs(p[3] - p[1]) / 2, 0, 0, 7);
      if (s.tool === 'arrow') {
        const a = Math.atan2(p[3] - p[1], p[2] - p[0]), h = Math.min(th * 5, Math.hypot(p[2] - p[0], p[3] - p[1]) * 0.6);
        g.moveTo(p[0], p[1]); g.lineTo(p[2], p[3]);
        for (const d of [2.6, -2.6]) { g.moveTo(p[2], p[3]); g.lineTo(p[2] + Math.cos(a + d) * h, p[3] + Math.sin(a + d) * h); }
      }
    };
    g.lineCap = g.lineJoin = 'round';
    if (s.tool === 'text') {
      g.font = `600 ${Math.max(13, w * 0.022)}px system-ui, sans-serif`; g.textBaseline = 'middle';
      g.lineWidth = th * 1.5; g.strokeStyle = '#fff'; g.strokeText(s.text, p[0], p[1]); g.fillStyle = s.color; g.fillText(s.text, p[0], p[1]);
      continue;
    }
    // a white rim, so that it shows on a part of any colour
    g.strokeStyle = 'rgba(255,255,255,.85)'; g.lineWidth = th + 3; way(); g.stroke();
    g.strokeStyle = s.color; g.lineWidth = th; way(); g.stroke();
  }
}

/** src: the picture without the drawing. Gives { ink, jpeg: the picture with it } or null when it was left as it was */
export async function drawOn(title, src, ink = []) {
  const img = new Image();
  img.src = src;
  await img.decode();
  const W = img.naturalWidth, H = img.naturalHeight, c = el('canvas', { class: 'ink-pad', width: W, height: H }), g = c.getContext('2d');
  let list = structuredClone(ink), past = [], cur = null;
  const paint = () => { g.drawImage(img, 0, 0); draw(g, W, cur ? [...list, cur] : list); };
  const at = (e) => { const b = c.getBoundingClientRect(); return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.width].map((v) => +v.toFixed(4)); };
  return new Promise((resolve) => {
    const change = (next) => { past.push(list); list = next; paint(); bar(); };
    const undo = () => { if (past.length) { list = past.pop(); paint(); bar(); } };
    const tools = el('div', { class: 'ink-bar' });
    const bar = () => tools.replaceChildren(
      ...TOOLS.map(([id, icon, tip]) => { const b = el('button', { class: 'cm-tool' + (tool === id ? ' on' : ''), title: tip, 'data-ink': id, onclick: () => { tool = id; bar(); } }); b.append(ico(icon, 'ico')); return b; }),
      el('span', { class: 'ink-gap' }),
      ...COLORS.map((x) => el('button', { class: 'ink-color' + (color === x ? ' on' : ''), title: 'Colour', style: { background: x }, onclick: () => { color = x; bar(); } })),
      el('span', { class: 'ink-gap' }),
      el('button', { class: 'btn', onclick: undo, disabled: !past.length, title: 'Ctrl+Z' }, 'Undo'),
      el('button', { class: 'btn', onclick: () => change([]), disabled: !list.length }, 'Clear'));
    const close = (r) => { removeEventListener('keydown', keys, true); back.remove(); resolve(r); };
    const save = () => close(JSON.stringify(list) === JSON.stringify(ink) ? null : { ink: list, jpeg: c.toDataURL('image/jpeg', 0.85) });
    const back = el('div', { class: 'modal-back' }, el('div', { class: 'modal ink' }, el('h3', {}, title), tools, el('div', { class: 'mbody' }, c),
      el('div', { class: 'mfoot' }, el('button', { class: 'btn', onclick: () => close(null) }, 'Cancel'), el('button', { class: 'btn primary', onclick: save }, 'Keep the drawing'))));
    const keys = (e) => {
      if (document.querySelectorAll('.modal-back').length > 1) return;       // the box for words is open
      e.stopImmediatePropagation();
      if (e.key === 'Escape') close(null);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); undo(); }
    };
    addEventListener('keydown', keys, true);
    c.addEventListener('click', async (e) => {           // on the click: the box would take a press that is still going on as a click beside it
      if (tool !== 'text') return;
      const p = at(e), text = await prompt('Words on the picture');
      if (text) change([...list, { tool: 'text', color, p, text: text.slice(0, 200) }]);
    });
    c.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || tool === 'text') return;
      e.preventDefault();
      const p = at(e);
      c.setPointerCapture(e.pointerId);
      cur = { tool, color, p: tool === 'pen' ? p : [...p, ...p] };
    });
    c.addEventListener('pointermove', (e) => {
      if (!cur) return;
      const p = at(e), q = cur.p;
      if (cur.tool !== 'pen') cur.p = [q[0], q[1], ...p];
      else if (Math.hypot(p[0] - q[q.length - 2], p[1] - q[q.length - 1]) > 0.003) q.push(...p);
      paint();
    });
    const up = () => {
      if (!cur) return;
      const s = cur; cur = null;
      if (s.tool === 'pen' || Math.hypot(s.p[2] - s.p[0], s.p[3] - s.p[1]) > 0.01) change([...list, s]); else paint();
    };
    c.addEventListener('pointerup', up);
    c.addEventListener('pointercancel', up);
    bar(); paint();
    document.body.append(back);
  });
}

/** points that say what a shape is about: an arrow's tip, a circle's middle, a pen line along its way; in parts of the width */
export function pointsOfInk(s) {
  const p = s.p;
  if (s.tool === 'arrow') return [[p[2], p[3]]];
  if (s.tool === 'ring') return [[(p[0] + p[2]) / 2, (p[1] + p[3]) / 2]];
  if (s.tool === 'text') return [[p[0], p[1]]];
  const n = p.length / 2, k = Math.min(n, 9);
  return [...Array(k)].map((_, i) => { const j = k > 1 ? Math.round(i * (n - 1) / (k - 1)) : 0; return [p[j * 2], p[j * 2 + 1]]; });
}
