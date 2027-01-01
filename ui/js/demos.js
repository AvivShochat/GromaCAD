// The live demos shown in Help: each one runs in its own "GromaCAD demo" document and drives the real
// app through tour.js (real clicks, keys and typing on the real controls, with a spotlight).
// The AI demo is listed only when an AI app has Groma added (Connect an AI agent…).
import { activeTab, app, displayResult, loadDoc, newDoc, scheduleSave, setDoc } from './state.js';
import { sketch } from './sketch.js';
import { vp } from './viewport.js';
import { api, el, soon, toast } from './util.js';
import { runTour, tourRunning } from './tour.js';
import { activeDialog, startFeature } from './dialogs.js';
import { MENU_ITEMS } from './plugins.js';

export const DEMO_DOC = 'GromaCAD demo';

// ------------------------------------------------------------------ helpers
const $ = (sel) => () => document.querySelector(sel);
const tool = (id) => () => document.querySelector(`#toolbar [data-tool="${id}"]`);
const dialog = () => document.querySelector('#dialogHost .fdialog');
const okBtn = () => document.querySelector('#dialogHost .fdialog .fd-btn.ok');
const panelRow = (name, indent = false) => () => [...document.querySelectorAll(`#leftPanel .row${indent ? '.indent' : ''}`)]
  .find((r) => r.querySelector('.name')?.textContent.trim() === name);
const menuItem = (label) => () => [...document.querySelectorAll('#menuHost .ctx .mi')].find((m) => m.textContent.trim().startsWith(label));
const field = (label) => () => {
  const f = [...document.querySelectorAll('#dialogHost .fdialog .field')].find((x) => x.querySelector('label')?.textContent.trim() === label);
  return f?.querySelector('input, select');
};
const parts = () => displayResult(activeTab().id)?.parts || [];
const featureCount = () => (activeTab().features || []).length;
const closeHelpPanel = () => document.getElementById('helpPanel')?.classList.remove('open');
const closeMenus = (t) => t.fire(document.body, 'mousedown', 2, 2);

let prevDoc = null;

// A fresh demo document (the same one every time, so demos never clutter the document list).
async function openDemoDoc(t) {
  closeHelpPanel();
  if (app.docName !== DEMO_DOC) prevDoc = app.docName;
  await scheduleSave.flush();
  let rev = 0;
  try { rev = (await api(`/api/doc?name=${encodeURIComponent(DEMO_DOC)}`))._rev || 0; } catch { /* new */ }
  setDoc(newDoc(DEMO_DOC), DEMO_DOC);
  app.rev = rev;   // overwrite the previous demo instead of loading it back as a conflict
  await scheduleSave.flush();
  vp.setView('iso', false);
  await t.sleep(500);
}

// The same calls an AI agent makes, on the demo document (used to set up a starting model quickly).
async function agent(tool, args) {
  const r = await api('/api/agent/call', { tool, arguments: { document: DEMO_DOC, ...args } });
  if (!r.ok) throw new Error(r.error || `${tool} failed`);
  return r.result;
}
// wait until the window has picked up what the engine wrote
let busy = false;
app.on('busy', (v) => { busy = v; });
async function synced(t, n) {
  await t.until(() => featureCount() >= n && !busy && displayResult(activeTab().id) && !app.isEditing(), { what: 'the window to update', timeout: 20000 });
  await t.sleep(300);
}
async function seedPlate(t) {
  await agent('create_sketch', { plane: 'Top', name: 'Plate', entities: [{ type: 'rect', cx: 0, cy: 0, w: 100, h: 60 },
    ...[[-38, -18], [38, -18], [-38, 18], [38, 18]].map(([cx, cy]) => ({ type: 'circle', cx, cy, r: 4 }))] });
  await agent('extrude', { sketch: 'Plate', regions: [[0, 0]], depth: 8, name: 'Plate body' });
  await agent('fillet', { edges: 'vertical', radius: 6 });
  await synced(t, 3);
  vp.setView('iso', false); vp.fit(false);
}

// Screen box of the sketch being edited (page pixels, origin left out)
function sketchBox() {
  const s = sketch.active;
  const r = vp.canvas.getBoundingClientRect();
  const pts = Object.entries(s.d.f.sketch.points).filter(([k]) => k !== 'O')
    .map(([, p]) => vp.project(vp.sk2w(s.frame, [p.x, p.y]))).map((p) => ({ x: p.x + r.left, y: p.y + r.top }));
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
}
const page2canvas = (x, y) => { const r = vp.canvas.getBoundingClientRect(); return { x: x - r.left, y: y - r.top }; };

function backButtons(close) {
  const out = [];
  if (prevDoc && prevDoc !== DEMO_DOC) {
    const name = prevDoc;
    out.push(el('button', { class: 'btn primary', onclick: async () => {
      close(); await scheduleSave.flush(); await loadDoc(name); localStorage.setItem('groma.lastDoc', name); prevDoc = null;
    } }, `Back to “${name}”`));
  }
  return out;
}
const after = (t, how, close) => backButtons(close);

// ------------------------------------------------------------------ demos
const firstPart = {
  id: 'first-part', title: 'Make your first part', guide: 'first-part', steps: 16,
  summary: 'Sketch a rectangle, size it, extrude it and round its edges.',
  after,
  async run(t) {
    await openDemoDoc(t);
    await t.say('Every part starts as a flat <b>sketch</b>. Click <b>Sketch</b> in the toolbar (or press <b>Shift+S</b>).', { at: tool('tool.sketch') });
    await t.click(tool('tool.sketch'));
    await t.until(dialog, { what: 'the sketch dialog' });
    if (!panelRow('Top', true)()) {
      await t.say('Pick the plane to draw on. The three main planes are under <b>Default geometry</b> in the feature list.', { at: panelRow('Default geometry') });
      await t.click(panelRow('Default geometry'));
    }
    await t.say('Click the <b>Top</b> plane. The view turns to look straight at it.', { at: panelRow('Top', true) });
    await t.click(panelRow('Top', true));
    await t.until(() => sketch.active, { what: 'sketch mode' });
    await t.sleep(900);

    await t.say('Pick <b>Corner rectangle</b> (<b>R</b>) and click two opposite corners.', { at: tool('sk.rect') });
    await t.click(tool('sk.rect'));
    const w = vp.canvas.clientWidth, h = vp.canvas.clientHeight;
    const a = { x: w * 0.5 - Math.min(w * 0.17, 220), y: h * 0.5 + Math.min(h * 0.15, 130) };
    const b = { x: w * 0.5 + Math.min(w * 0.17, 220), y: h * 0.5 - Math.min(h * 0.15, 130) };
    t.spotlight(null);
    await t.hoverView(a);
    await t.clickView(a);
    await t.hoverView(b, 900);
    await t.clickView(b);
    await t.until(() => Object.keys(sketch.active.d.f.sketch.points).length >= 5, { what: 'the rectangle' });

    await t.say('Now give it real sizes. Press <b>D</b> for <b>Dimension</b>, click the top edge, then click where the number should go.', { at: tool('sk.dimension') });
    await t.key('d');
    let bx = sketchBox();
    await t.clickView(page2canvas((bx.x0 + bx.x1) / 2, bx.y0));
    await t.hoverView(page2canvas((bx.x0 + bx.x1) / 2 + 10, bx.y0 - 46));
    await t.clickView(page2canvas((bx.x0 + bx.x1) / 2 + 10, bx.y0 - 46));
    await t.say('Type the width in millimetres and press <b>Enter</b>.', { at: '.dim-input' });
    await t.type('.dim-input', '80');
    await t.sleep(400);
    bx = sketchBox();
    await t.say('Same for the height: click the right edge, place the number, type 50.', { at: null, spot: false, wait: 1800 });
    await t.clickView(page2canvas(bx.x1, (bx.y0 + bx.y1) / 2));
    await t.hoverView(page2canvas(bx.x1 + 50, (bx.y0 + bx.y1) / 2 + 8));
    await t.clickView(page2canvas(bx.x1 + 50, (bx.y0 + bx.y1) / 2 + 8));
    await t.type('.dim-input', '50');
    await t.sleep(400);
    await t.key('Escape');

    await t.say('Finish the sketch with the green check (or <b>Enter</b>).', { at: okBtn });
    await t.click(okBtn);
    await t.until(() => !sketch.active, { what: 'the sketch to close' });

    await t.say('Turn the view to see it in 3D: <b>Shift+7</b> is the isometric view. The view cube and its menu do the same.', { at: '#viewcube' });
    await t.key('Shift+7');
    await t.sleep(500);

    await t.say('Click <b>Extrude</b> (<b>Shift+E</b>) to turn the sketch into a solid.', { at: tool('tool.extrude') });
    await t.click(tool('tool.extrude'));
    await t.until(dialog, { what: 'the Extrude dialog' });
    const sk = activeTab().features.find((f) => f.type === 'sketch');
    const P = Object.entries(sk.sketch.points).filter(([k]) => k !== 'O').map(([, p]) => p);
    const mid = [P.reduce((s, p) => s + p.x, 0) / P.length, P.reduce((s, p) => s + p.y, 0) / P.length, 0];
    await t.say('Click the area inside the sketch. It turns blue and a preview appears.', { at: dialog, spot: false });
    await t.clickView(mid);
    await t.say('Set the <b>depth</b>: type 20 and press <b>Enter</b>.', { at: field('Depth') });
    await t.type(field('Depth'), '20');
    await t.sleep(600);
    await t.say('Accept with the green check. The solid is now <b>Part 1</b>, listed under Parts.', { at: okBtn });
    await t.click(okBtn);
    await t.until(() => !dialog() && parts().length, { what: 'the extrude', timeout: 20000 });
    await t.sleep(500);
    vp.fit();
    await t.sleep(500);

    await t.say('Round the corners: click <b>Fillet</b> (<b>Shift+F</b>)…', { at: tool('tool.fillet') });
    await t.click(tool('tool.fillet'));
    await t.until(dialog, { what: 'the Fillet dialog' });
    // the vertical edges nearest the camera are the visible ones
    const cam = vp.camera.position;
    const vert = (parts()[0]?.edges || []).filter((e) => e.kind === 'line' && e.a && e.b && Math.abs(e.a[2] - e.b[2]) > 1 && e.c)
      .sort((p, q) => Math.hypot(...p.c.map((v, i) => v - cam.getComponent(i))) - Math.hypot(...q.c.map((v, i) => v - cam.getComponent(i))));
    await t.say('…and click the edges to round. Each one is added to the list.', { at: dialog, spot: false });
    for (const e of vert.slice(0, 3)) await t.clickView(e.c, { settle: 350 });
    const rad = field('Radius')() ? 'Radius' : field('Distance')() ? 'Distance' : null;
    if (rad) {
      await t.say('Type the radius, 6 mm.', { at: field(rad) });
      await t.type(field(rad), '6');
      await t.sleep(700);
    }
    await t.click(okBtn);
    await t.until(() => !dialog(), { what: 'the fillet' });
    await t.sleep(600);
    vp.fit();
    await t.say('Every step is a feature in the list on the left. Double-click one to change it; the part rebuilds.', { at: '#leftPanel', dim: true });
  },
};

const basics = {
  id: 'getting-started', title: 'Getting around Groma', guide: 'getting-started', steps: 10,
  summary: 'The toolbar, tabs, the view cube, turning the view, versions and help.',
  after,
  async run(t) {
    await openDemoDoc(t);
    t.text = 'Setting up a small part to look at…'; t.renderCard();
    await seedPlate(t);
    await t.say('This is a <b>document</b>. Its menu (☰) makes new documents, versions, and connects AI agents. Click the name to rename it.', { at: '#docMenuBtn' });
    await t.click('#docMenuBtn');
    await t.sleep(1600);
    closeMenus(t);
    await t.say('The <b>toolbar</b> changes with what you are doing: Part Design tools here, sketch tools in a sketch, mates in an assembly.', { at: '#toolbar', dim: true });
    await t.say('The <b>feature list</b> is the recipe of the part, top to bottom. Drag the rollback bar to step back in time.', { at: '#leftPanel', dim: true });
    await t.say('<b>Tabs</b> along the bottom: Part Designs, Assemblies, Libraries, Simulations. <b>+</b> adds one.', { at: '#tabbar', dim: true });
    await t.say('Turn the view with the <b>right mouse button</b>, pan with the <b>middle button</b>, zoom with the <b>wheel</b>.', { at: '#viewport', spot: false });
    await dragView(t, 2, -130, 15);
    await t.say('The <b>view cube</b>: click a face to look from that side. Its menu lists every view.', { at: '#viewcube' });
    await t.click('#viewMenuBtn');
    await t.say('Pick <b>Top</b>…', { at: menuItem('Top'), wait: 1200 });
    await t.click(menuItem('Top'));
    await t.sleep(700);
    await t.say('…and <b>Shift+7</b> brings back the isometric view. <b>F</b> fits the model in the window.', { at: '#viewcube' });
    await t.key('Shift+7');
    await t.key('f');
    await t.say('<b>Versions</b> keep named snapshots of the whole document. Every change is also undoable with <b>Ctrl+Z</b>.', { at: '#versionsBtn' });
    await t.click('#versionsBtn');
    await t.sleep(1500);
    await t.click('#versionsBtn');
    await t.say('And <b>?</b> opens Help: guides, every shortcut, and these demos.', { at: '#helpBtn' });
  },
};

// Right- or middle-drag across the 3D view (the viewport's own mouse handling turns or pans it)
async function dragView(t, button, dx, dy) {
  const c = vp.canvas;
  const r = c.getBoundingClientRect();
  const x0 = r.left + r.width / 2, y0 = r.top + r.height / 2;
  await t.moveTo(x0, y0);
  t.ui.cursor.classList.add('down');
  t.fire(c, 'pointerdown', x0, y0, { button });
  const n = 40;
  for (let i = 1; i <= n; i++) {
    await t.gate();
    const x = x0 + (dx * i) / n, y = y0 + (dy * i) / n;
    t.pos = { x, y }; t.placeCursor(t.pos);
    t.fire(c, 'pointermove', x, y, { button, held: true });
    await new Promise((res) => requestAnimationFrame(res));
  }
  t.fire(c, 'pointerup', x0 + dx, y0 + dy, { button });
  t.ui.cursor.classList.remove('down');
  await t.sleep(400);
}

const checkDesign = {
  id: 'check-design', title: 'Check your design', guide: 'check-design', steps: 5,
  summary: 'Find parts that overlap and see exactly where.',
  after,
  async run(t) {
    await openDemoDoc(t);
    t.text = 'Setting up a plate with a post that goes into it…'; t.renderCard();
    await seedPlate(t);
    await agent('create_sketch', { plane: 'Top', name: 'Post', entities: [{ type: 'circle', cx: 20, cy: 0, r: 9 }] });
    await agent('extrude', { sketch: 'Post', regions: [[20, 0]], depth: 30, reverse: false, operation: 'new', name: 'Post body' });
    await synced(t, 5);
    vp.fit(false);
    await t.say('Here are two separate parts: a plate and a post. The post starts at the bottom of the plate, so they overlap.', { at: '#viewport', spot: false });
    await t.say('Click <b>Check design</b>. It looks for overlapping parts, failed features and bad geometry.', { at: tool('check.design') });
    await t.click(tool('check.design'));
    await t.until($('#checkPanel .check-row, #checkPanel .check-ok'), { what: 'the check results', timeout: 30000 });
    await t.say('The overlap is listed with its volume and shown in red in the view.', { at: '#checkPanel' });
    const row = document.querySelector('#checkPanel .check-row.overlap');
    if (row) {
      await t.say('Click a finding to zoom to it.', { at: row });
      await t.click(row);
      await t.sleep(1200);
    }
    await t.say('Fix the model (here: make the post start on top of the plate) and run the check again. AI agents get the same report.', { at: '#checkPanel' });
  },
};

const library = {
  id: 'library', title: 'Add a standard screw', guide: 'library', steps: 7,
  summary: 'A Library tab with a screw whose size you can change, then into an assembly.',
  after,
  async run(t) {
    await openDemoDoc(t);
    await t.say('Screws, nuts, washers, bearings and electronics live in a <b>Library</b> tab. Click <b>+</b> at the bottom left…', { at: '#addTabBtn' });
    await t.click('#addTabBtn');
    await t.say('…and choose <b>Create Library</b>.', { at: menuItem('Create Library'), wait: 1300 });
    await t.click(menuItem('Create Library'));
    await t.until(() => activeTab().type === 'library', { what: 'the Library tab' });
    const add = () => [...document.querySelectorAll('#leftPanel button')].find((b) => b.textContent.includes('Add a standard part'));
    await t.say('Click <b>Add a standard part</b> to open the catalogue.', { at: add });
    await t.click(add);
    await t.until(menuItem('Socket head cap screw'), { what: 'the catalogue (it needs the FreeCAD engine)', timeout: 4000 });
    await t.say('Pick <b>Socket head cap screw</b>.', { at: menuItem('Socket head cap screw'), wait: 1500 });
    await t.click(menuItem('Socket head cap screw'));
    await t.until($('.lib-params'), { what: 'the screw' });
    await t.sleep(1200);
    vp.fit();
    const size = () => [...document.querySelectorAll('.lib-params .field')].find((f) => f.querySelector('label')?.textContent.trim().toLowerCase().startsWith('size'))?.querySelector('select');
    await t.say('Its sizes are parameters. Change <b>Size</b> to M5 and the preview updates.', { at: size });
    const s = await t.click(size, { settle: 300 });
    if (s && [...s.options].some((o) => o.value === 'M5')) { s.value = 'M5'; s.dispatchEvent(new Event('change', { bubbles: true })); }
    await t.sleep(1500);
    vp.fit();
    const ins = () => [...document.querySelectorAll('.lib-params button')].find((b) => b.textContent.includes('Insert into assembly'));
    await t.say('<b>Insert into assembly</b> places one in the assembly. Each copy there can have its own size.', { at: ins });
    await t.click(ins);
    await t.until(() => activeTab().type === 'assembly', { what: 'the assembly' });
    await t.sleep(1200);
    vp.fit();
    await t.say('Here it is in <b>Assembly 1</b>. Right-click it › <b>Change parameters…</b> to pick another size later.', { at: '#leftPanel', dim: true });
  },
};

const spring = {
  id: 'spring', title: 'Make a spring (helix and sweep)', guide: 'springs-surfaces', steps: 10,
  summary: 'A helix around a circle, then a wire swept along it.',
  after,
  async run(t) {
    await openDemoDoc(t);
    t.text = 'Setting up a circle for the coil and a small circle for the wire…'; t.renderCard();
    await agent('create_sketch', { plane: 'Top', name: 'Coil', entities: [{ type: 'circle', cx: 0, cy: 0, r: 12 }] });
    await agent('create_sketch', { plane: 'Front', name: 'Wire', entities: [{ type: 'circle', cx: 12, cy: 0, r: 1.5 }] });
    await synced(t, 2);
    vp.setView('iso', false); vp.fit(false);
    await t.say('Two sketches: the <b>Coil</b> circle on Top sets the spring\'s size, the small <b>Wire</b> circle on Front sits where the coil starts.', { at: '#viewport', spot: false });
    await t.say('Click <b>Helix</b> in the toolbar.', { at: tool('tool.helix') });
    await t.click(tool('tool.helix'));
    await t.until(dialog, { what: 'the Helix dialog' });
    const on = vp.project(new vp.target.constructor(-8.49, 8.49, 0));
    await t.say('Click the Coil circle: the helix goes around it, with its radius.', { at: '#viewport', spot: false, wait: 1500 });
    await t.hoverView(on);
    const coil = activeTab().features.find((f) => f.name === 'Coil');
    const circ = coil?.sketch?.curves?.find((c) => c.type === 'circle');
    if (coil && circ) activeDialog()?.acceptRef({ kind: 'skcurve', sketch: coil.id, entity: circ.id, key: `l|${coil.id}|${circ.id}`, label: 'Circle of Coil' });
    await t.until(() => activeDialog()?.f.base, { what: 'the circle to be picked' });
    await t.say('<b>Pitch</b> is the distance from one coil to the next.', { at: field('Pitch') });
    await t.type(field('Pitch'), '6');
    await t.say('<b>Height</b> is the length of the spring.', { at: field('Height') });
    await t.type(field('Height'), '40');
    await t.sleep(800);
    await t.say('Click ✓. The helix is a curve you can sweep along.', { at: okBtn });
    await t.click(okBtn);
    await t.until(() => !dialog(), { what: 'the dialog to close' });
    await t.sleep(800);
    vp.fit();
    await t.say('Now click <b>Sweep</b>.', { at: tool('tool.sweep') });
    await t.click(tool('tool.sweep'));
    await t.until(dialog, { what: 'the Sweep dialog' });
    const d = activeDialog();
    const res = displayResult(activeTab().id);
    const wire = res?.sketches?.find((x) => activeTab().features.find((f) => f.id === x.id)?.name === 'Wire')?.regions?.[0];
    const helix = activeTab().features.find((f) => f.type === 'helix');
    if (wire) d.acceptRef({ kind: 'region', sketch: res.sketches.find((x) => x.regions?.[0] === wire).id, c: wire.c, a: wire.a, key: 'demo-wire', label: 'Wire region' });
    await t.say('The profile is the Wire circle…', { at: '#dialogHost .fdialog .selbox', wait: 1600 });
    d.activeField = d.fields.find((f) => f.key === 'path'); d.paintFields();
    if (helix) d.acceptRef({ kind: 'skcurve', sketch: helix.id, entity: 'helix', key: `l|${helix.id}|helix`, label: helix.name });
    await t.say('…and the path is the helix.', { at: () => document.querySelectorAll('#dialogHost .fdialog .selbox')[1], wait: 1600 });
    await t.say('Click ✓ and there is the spring. Edit the Helix later to change its pitch or height and the spring follows.', { at: okBtn });
    await t.click(okBtn);
    await t.until(() => (displayResult(activeTab().id)?.parts || []).length, { what: 'the spring', timeout: 30000 });
    vp.fit();
  },
};

const drawingDemo = {
  id: 'drawing', title: 'Make a technical drawing', guide: 'drawings', steps: 9,
  summary: 'A drawing sheet with three views and an isometric, dimensions and a PDF.',
  after,
  async run(t) {
    await openDemoDoc(t);
    t.text = 'Setting up a plate with four holes to draw…'; t.renderCard();
    await seedPlate(t);
    await t.say('Here is a plate to draw. A drawing is a tab of its own: click <b>+</b> at the bottom left.', { at: '#addTabBtn' });
    await t.click($('#addTabBtn'));
    await t.until(menuItem('Create Drawing'), { what: 'the menu' });
    await t.say('Click <b>Create Drawing</b>.', { at: menuItem('Create Drawing') });
    await t.click(menuItem('Create Drawing'));
    await t.until($('.modal .dw-form'), { what: 'the Base view dialog' });
    await t.say('Pick the model and how to look at it. The views next to it and an isometric view are added for you.', { at: '.modal' });
    await t.click($('.modal .mfoot .btn.primary'));
    await t.until(() => document.querySelector('#sheetHost .sheet-svg g[data-k^="v:"]'), { what: 'the views', timeout: 40000 });
    await t.sleep(600);
    await t.say('Front, top and side views with hidden lines dashed, and an isometric. The scale is picked so they fit the sheet; the title block fills in the name.', { at: '#sheetHost', spot: false });
    await t.say('Drag a view to move it: the views projected from it follow and stay lined up. Scroll to zoom, middle-drag to pan.', { at: '#sheetHost', spot: false });
    await t.say('<b>Dimension</b>: click two corners (or an edge, or a circle), then click where the text goes. Dimensions follow the model when it changes.', { at: tool('dw.dim') });
    await scheduleSave.flush();
    const d = activeTab();
    const base = d.views?.find((v) => v.kind === 'base');
    if (base) {
      t.text = 'Adding dimensions…'; t.renderCard();
      for (const kind of ['width', 'height']) await agent('add_drawing_dimension', { drawing: d.id, view: base.id, kind }).catch(() => {});
      const top = d.views.find((v) => v.kind === 'projected' && (v.pos === 'below' || v.pos === 'above'));
      if (top) {
        await agent('add_drawing_dimension', { drawing: d.id, view: top.id, kind: 'width' }).catch(() => {});
        await agent('add_drawing_dimension', { drawing: d.id, view: top.id, kind: 'diameter', a: [-38, 18], text: '4x <> THRU' }).catch(() => {});
      }
      await t.until(() => (activeTab().dims || []).length >= 2, { what: 'the dimensions', timeout: 20000 }).catch(() => {});
      await t.sleep(1500);
    }
    await t.say('Section, detail, note, balloon and parts list tools work the same way. Double-click anything to edit it, or the title block for the sheet.', { at: tool('dw.section') });
    await t.say('Export a <b>PDF</b> to print or send, or <b>DXF</b> for laser cutting and other CAD programs.', { at: tool('dw.pdf') });
  },
};

const foamTray = {
  id: 'foam-tray', title: 'Fold a foam board tray (sheet metal)', guide: 'sheet-metal-foam', steps: 9,
  summary: 'A base flange in foam board mode, four folded walls, then the cutting template.',
  after,
  async run(t) {
    await openDemoDoc(t);
    t.text = 'Setting up a sketch of the tray floor…'; t.renderCard();
    await agent('create_sketch', { plane: 'Top', name: 'Floor', entities: [{ type: 'rect', x: 0, y: 0, w: 160, h: 100 }] });
    await synced(t, 1);
    vp.setView('iso', false); vp.fit(false);
    await t.say('The <b>Floor</b> sketch is the bottom of the tray: 160 × 100 mm.', { at: '#viewport', spot: false });
    await t.say('Click <b>Base flange</b>: it starts a sheet metal or foam board part.', { at: tool('tool.sheetBase') });
    await t.click(tool('tool.sheetBase'));
    await t.until(dialog, { what: 'the Base flange dialog' });
    const foamTab = () => [...document.querySelectorAll('#dialogHost .fdialog .seg button')].find((b) => b.textContent.trim() === 'Foam board');
    await t.say('Switch to <b>Foam board</b>: 5 mm paper-faced board, folded with the outside paper as the hinge.', { at: foamTab });
    await t.click(foamTab);
    const res = displayResult(activeTab().id);
    const sk = res?.sketches?.find((x) => activeTab().features.find((f) => f.id === x.id)?.name === 'Floor');
    const reg = sk?.regions?.[0];
    if (reg) activeDialog()?.acceptRef({ kind: 'region', sketch: sk.id, c: reg.c, a: reg.a, key: 'demo-floor', label: 'Floor region' });
    await t.until(() => (activeDialog()?.f.regions || []).length, { what: 'the region to be picked' });
    await t.say('The floor region is picked. <b>Folds</b> sets how walls are folded; B-fold takes out a strip of foam one thickness wide.', { at: field('Folds') });
    await t.click(okBtn);
    await t.until(() => !dialog() && parts().length, { what: 'the sheet', timeout: 30000 });
    await t.say('Now the walls: <b>Edge flange</b>, in the same toolbar group.', { at: tool('tool.sheetBase') });
    startFeature('sheetFlange', activeTab());
    await t.until(dialog, { what: 'the Edge flange dialog' });
    const pid = parts()[0]?.id;
    const edges = [[80, 100, 5], [80, 0, 5], [0, 50, 5], [160, 50, 5]];
    for (const c of edges) {
      activeDialog()?.acceptRef({ kind: 'edge', part: pid, c, key: 'demo-e' + c.join(','), label: 'Edge of Part 1' });
      await t.sleep(250);
    }
    await t.say('Four top edges are picked: edges on the top face fold up.', { at: '#dialogHost .fdialog .selbox', wait: 1600 });
    await t.say('<b>Length</b> is the wall height, to the outside corner.', { at: field('Length') });
    await t.type(field('Length'), '40');
    await t.sleep(800);
    await t.click(okBtn);
    await t.until(() => !dialog() && parts()[0]?.sheet?.bends === 4, { what: 'the walls', timeout: 30000 });
    vp.fit();
    await t.say('A tray, with open corners. Cut holes with Extrude › Remove and they go into the flat sheet too.', { at: '#viewport', spot: false });
    await t.say('Right-click the part › <b>Flat pattern…</b> shows the cutting template: red lines cut the foam but not the bottom paper, shaded strips come out.', { at: panelRow('Part 1') });
    MENU_ITEMS.part.find((m) => m.label === 'Flat pattern…')?.action(activeTab(), pid);
    await t.until(() => document.querySelector('.flat-preview svg'), { what: 'the template', timeout: 20000 });
    await t.say('<b>Print</b> it at 100% to trace onto the board, or export DXF / SVG for a laser or CNC cutter.', { at: '.modal .mfoot' });
    document.querySelector('.modal-back')?.remove();
  },
};

// ---- AI demo: the same tool calls an AI agent sends, run on the demo document, so you can see
// how an agent's work shows up live in the window. Then prompts to try with your own agent.
const PROMPTS = [
  'Make a 100 × 60 × 8 mm mounting plate with four M4 holes 6 mm from the corners and rounded corners.',
  'Add a 20 mm tall boss with a 5 mm hole in the middle of the plate, then check the design.',
  'Make a 10 mm tube bent into an S and tell me the pressure drop at 5 L/min of water.',
];
const aiDemo = {
  id: 'ai', ai: true, title: 'What your AI agent can do here', guide: 'ai-agents', steps: 8,
  summary: 'Watch the calls an AI agent makes build a part live, then try it with yours.',
  after,
  doneText: '<b>Your turn.</b> Ask your AI agent in plain words; it works in the open document and you can watch, edit or undo each step. Some ideas:',
  endExtra(t, how) {
    if (how !== 'done') return null;
    return el('div', { class: 'tc-prompts' }, PROMPTS.map((p) => {
      const b = el('button', { class: 'btn', onclick: () => { navigator.clipboard?.writeText(p).catch(() => {}); b.textContent = 'Copied'; setTimeout(() => { b.textContent = 'Copy'; }, 1200); } }, 'Copy');
      return el('div', { class: 'tc-prompt' }, el('span', {}, p), b);
    }));
  },
  async run(t) {
    await openDemoDoc(t);
    await t.say('Your AI agent talks to Groma through the tools set up in <b>☰ › Connect an AI agent…</b>. This demo sends the same tool calls an agent sends, so you can see what happens.', { at: '#docMenuBtn' });
    const step = async (text, tl, args, n) => {
      await t.say(text, { at: '#viewport', spot: false, code: `${tl} ${JSON.stringify(args)}`, wait: 2600 });
      await agent(tl, args);
      await synced(t, n);
      vp.fit();
      const f = activeTab().features[activeTab().features.length - 1];
      t.spotlight(panelRow(f?.name), {});
      await t.sleep(1400);
    };
    await step('The agent sketches on the Top plane: a rectangle and four circles, with real dimensions you can edit.', 'create_sketch',
      { plane: 'Top', name: 'Plate', entities: [{ type: 'rect', cx: 0, cy: 0, w: 100, h: 60 }, ...[[-44, -24], [44, -24], [-44, 24], [44, 24]].map(([cx, cy]) => ({ type: 'circle', cx, cy, d: 4.5 }))] }, 1);
    await step('It extrudes the plate 8 mm. The holes stay open because only the plate area is picked.', 'extrude', { sketch: 'Plate', regions: [[0, 0]], depth: 8 }, 2);
    await step('It rounds the four vertical corners.', 'fillet', { edges: 'vertical', radius: 6 }, 3);
    await step('A boss on the top face…', 'create_sketch', { plane: { part: 'last', face: 'top' }, name: 'Boss', entities: [{ type: 'circle', cx: 0, cy: 0, r: 10 }, { type: 'circle', cx: 0, cy: 0, r: 2.5 }] }, 4);
    await step('…extruded up 20 mm and merged into the plate.', 'extrude', { sketch: 'Boss', regions: [[6, 0]], depth: 20, operation: 'add' }, 5);
    await t.say('Agents check their own work: <b>check_design</b> finds overlaps and failed features without needing a picture.', { at: '#viewport', spot: false, code: 'check_design {"overlaps": true}', wait: 1800 });
    const r = await agent('check_design', { overlaps: true });
    const flags = r?.flags || [];
    await t.say(flags.length ? `It found ${flags.length} thing${flags.length > 1 ? 's' : ''} to look at.` : 'No problems found.', { at: '#viewport', spot: false, wait: 1800 });
    await t.say('Every step is a normal feature in the list, as if you had made it. Double-click to edit, or <b>Ctrl+Z</b> to undo.', { at: '#leftPanel', dim: true });
  },
};

export const DEMOS = [basics, firstPart, library, checkDesign, spring, foamTray, drawingDemo];
export { aiDemo };

// AI demo only when an AI app has Groma added on this computer
let aiCache = null;
export async function aiConnected() {
  if (aiCache && Date.now() - aiCache.t < 30000) return aiCache.v;
  let v = false;
  try { v = ((await api('/api/agent/clients')).clients || []).some((c) => c.added); } catch { v = false; }
  aiCache = { t: Date.now(), v };
  return v;
}
export async function availableDemos() {      // the list doesn't wait for a busy engine: then it goes by the last answer
  return (await soon(aiConnected(), aiCache?.v)) ? [...DEMOS, aiDemo] : DEMOS;
}
export const demoFor = (guideId) => [...DEMOS, aiDemo].find((d) => d.guide === guideId);

export async function startDemo(id) {
  if (tourRunning()) return;
  const d = [...DEMOS, aiDemo].find((x) => x.id === id);
  if (!d) return;
  if (d.ai && !(await aiConnected())) { toast('Connect an AI agent first: ☰ › Connect an AI agent…'); return; }
  if (app.engine === 'down') { toast('The engine is offline'); return; }
  runTour(d);
}
