// The start card: shown over an empty first document on a new install, so there is an obvious first step.
// It goes away as soon as something is started (or closed for good with ×) and never shows once there is work.
import { activeTab, app } from './state.js';
import { startDemo } from './demos.js';
import { el, toast } from './util.js';

const KEY = 'groma.welcomeClosed';
let card = null;

const untouched = () => (app.doc?.tabs || []).every((t) => !t.features?.length && !t.instances?.length
  && ['partStudio', 'assembly'].includes(t.type));

export function hideWelcome() { card?.remove(); card = null; }

// docCount: documents on this computer, the open one included
export function showWelcome(docCount, { run, openProject, openExample }) {
  if (docCount > 1 || !untouched() || activeTab().type !== 'partStudio' || localStorage.getItem(KEY)) return;
  const name = app.docName;
  const choice = (title, text, action, primary) => el('button', { class: 'wc-item' + (primary ? ' primary' : ''),
    onclick: () => { hideWelcome(); action(); } }, el('b', {}, title), el('span', {}, text));
  card = el('div', { id: 'welcome' },
    el('div', { class: 'wc-head' }, el('b', {}, 'Welcome to GromaCAD'),
      el('button', { class: 'icon-btn', title: 'Close', onclick: () => { localStorage.setItem(KEY, '1'); hideWelcome(); } }, '×')),
    el('div', { class: 'wc-items' },
      choice('Show me how', 'Watch a first part being made, step by step', () => startDemo('first-part'), true),
      choice('Open an example', 'A bracket with its assembly, drawing and strength test', () => openExample().catch((e) => toast(e.message, 4000))),
      choice('Start a sketch', 'Then pick a plane to draw on', () => run('tool.sketch')),
      choice('Open a project', 'A .groma file you already have', () => openProject(true))),
    el('div', { class: 'wc-note' }, 'Your work saves by itself. Guides and shortcuts are under ? at the top right. Made by Aviv Shochat.'));
  document.getElementById('viewport').append(card);
  app.on('doc', () => { if (card && (app.docName !== name || !untouched())) hideWelcome(); });
  app.on('tab', hideWelcome);
}
