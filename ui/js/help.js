// Help: step-by-step guides in a side panel (Markdown files in ui/guides), plus the keyboard shortcuts.
import { el, soon } from './util.js';
import { SHORTCUT_HELP } from './shortcuts.js';
import { PLUGIN_GUIDES } from './plugins.js';
import { aiConnected, availableDemos, demoFor, startDemo } from './demos.js';

let index = null;
let panel = null;
const history = [];

let asked = null;
/** the list of guides; main.js asks for it when the window opens, so help has it whatever the engine is doing */
export async function loadIndex() {
  index ||= await (asked ||= fetch('guides/index.json').then((r) => r.json()).catch(() => { asked = null; return null; }));
  if (!index) return PLUGIN_GUIDES;
  return [...index, ...PLUGIN_GUIDES];
}

let turn = 0;                // what was asked for last: a page that arrives after help was closed, or another was opened, is dropped
let imgBase = 'guides/';     // where the guide being shown keeps its pictures (a plugin's guide: its own folder)
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

function inline(s) {
  return esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<i>$2</i>')
    .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (m, alt, src) => `<img alt="${alt}" src="${imgBase}${src}">`)
    .replace(/\[([^\]]+)\]\(#([\w.-]+)\)/g, '<a href="#" data-guide="$2">$1</a>')
    .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}

// a small Markdown subset: headings, paragraphs, lists, tables, quotes (tips)
export function renderMarkdown(md) {
  const lines = md.replace(/\r/g, '').split('\n');
  let html = '', i = 0;
  while (i < lines.length) {
    const L = lines[i];
    if (!L.trim()) { i++; continue; }
    let m;
    if ((m = L.match(/^(#{1,3})\s+(.*)/))) { html += `<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`; i++; continue; }
    if (L.startsWith('```')) {        // code, shown as it is
      const code = [];
      for (i++; i < lines.length && !lines[i].startsWith('```'); i++) code.push(lines[i]);
      i++;
      html += `<pre class="code">${esc(code.join('\n'))}</pre>`; continue;
    }
    if (L.startsWith('>')) {
      let q = '';
      while (i < lines.length && lines[i].startsWith('>')) q += lines[i++].replace(/^>\s?/, '') + ' ';
      html += `<div class="tip">${inline(q.trim())}</div>`; continue;
    }
    if (L.startsWith('|')) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith('|')) rows.push(lines[i++]);
      const cells = (r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
      html += '<table>' + rows.filter((r) => !/^\|[\s:|-]+\|$/.test(r)).map((r, k) => `<tr>${cells(r).map((c) => (k ? `<td>${inline(c)}</td>` : `<th>${inline(c)}</th>`)).join('')}</tr>`).join('') + '</table>';
      continue;
    }
    if (/^\s*(\d+\.|[-*])\s/.test(L)) {
      // nested lists by indentation (2+ spaces)
      const stack = [];
      while (i < lines.length && (/^\s*(\d+\.|[-*])\s/.test(lines[i]) || (lines[i].startsWith('   ') && lines[i].trim()))) {
        const ln = lines[i];
        const mm = ln.match(/^(\s*)(\d+\.|[-*])\s+(.*)/);
        if (!mm) { html += ' ' + inline(ln.trim()); i++; continue; }
        const depth = Math.floor(mm[1].length / 2);
        const tag = /\d/.test(mm[2]) ? 'ol' : 'ul';
        while (stack.length > depth + 1) html += `</li></${stack.pop()}>`;
        if (stack.length === depth + 1) html += '</li>';
        else while (stack.length < depth + 1) { stack.push(tag); html += `<${tag}>`; }
        html += `<li>${inline(mm[3])}`;
        i++;
      }
      while (stack.length) html += `</li></${stack.pop()}>`;
      continue;
    }
    let p = '';
    while (i < lines.length && lines[i].trim() && !/^(#|>|\||\s*(\d+\.|[-*])\s)/.test(lines[i])) p += lines[i++] + ' ';
    html += `<p>${inline(p.trim())}</p>`;
  }
  return html;
}

function ensurePanel() {
  if (panel) return panel;
  panel = el('div', { id: 'helpPanel' });
  document.body.append(panel);
  panel.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-guide]');
    if (a) { e.preventDefault(); openGuide(a.dataset.guide); }
  });
  return panel;
}

function frame(title, body, back) {
  const p = ensurePanel();
  p.innerHTML = '';
  p.append(el('div', { class: 'hp-head' },
    back ? el('button', { class: 'hp-btn', title: 'Back', onclick: back }, '←') : '',
    el('div', { class: 'hp-title' }, title),
    el('button', { class: 'hp-btn', title: 'Close (Esc)', onclick: closeHelp }, '×')), body);
  p.classList.add('open');
  body.scrollTop = 0;
}

export async function openHelp() {
  const my = ++turn;
  history.length = 0;
  const list = await loadIndex();
  const body = el('div', { class: 'hp-body' });
  // live demos: the app shows each one itself, step by step
  body.append(el('div', { class: 'hp-group' }, 'Live demos'),
    el('div', { class: 'hp-note' }, 'Watch Groma do it: the demo clicks the real buttons, highlighted, in a separate demo document.'));
  const demos = await availableDemos();
  if (my !== turn) return;
  for (const d of demos) {
    body.append(el('button', { class: 'hp-item hp-demo' + (d.ai ? ' ai' : ''), onclick: () => { closeHelp(); startDemo(d.id); } },
      el('b', {}, '▶ ', d.title, d.ai ? el('span', { class: 'hp-tag' }, 'AI') : ''), el('span', {}, d.summary)));
  }
  const groups = [...new Set(list.map((g) => g.group))];
  for (const gname of groups) {
    body.append(el('div', { class: 'hp-group' }, gname));
    for (const g of list.filter((x) => x.group === gname)) {
      body.append(el('button', { class: 'hp-item', onclick: () => openGuide(g.id) }, el('b', {}, g.title), el('span', {}, g.summary)));
    }
  }
  body.append(el('div', { class: 'hp-group' }, 'Reference'),
    el('button', { class: 'hp-item', onclick: () => openShortcuts() }, el('b', {}, 'Keyboard and mouse'), el('span', {}, 'Every shortcut in one list.')));
  frame('Help', body);
}

export async function openGuide(id) {
  const list = await loadIndex();
  const my = ++turn, g = list.find((x) => x.id === id);
  const text = fetch(g?.url || `guides/${id}.md`).then((r) => (r.ok ? r.text() : Promise.reject(new Error(r.status)))).catch(() => null);
  if (await soon(text, undefined) === undefined && my === turn) frame(g?.title || 'Help', el('div', { class: 'hp-body' }, el('div', { class: 'hp-note' }, 'Loading the guide…')), () => openHelp());
  const md = await text;
  const body = el('div', { class: 'hp-body hp-doc' });
  imgBase = g?.base || 'guides/';
  body.innerHTML = md ? renderMarkdown(md) : '<p>This guide could not be loaded.</p>';
  const h1 = body.querySelector('h1');
  if (h1) h1.remove();
  const demo = demoFor(id);
  if (demo && (!demo.ai || await soon(aiConnected(), false))) {
    body.prepend(el('button', { class: 'btn primary hp-showme', title: 'The app does it step by step, in a separate demo document',
      onclick: () => { closeHelp(); startDemo(demo.id); } }, '▶ Show me in the app'));
  }
  if (my === turn) frame(g?.title || 'Help', body, () => openHelp());
}

function openShortcuts() {
  turn++;
  const tbl = el('table', { class: 'kbd-table' });
  for (const [group, rows] of SHORTCUT_HELP) {
    tbl.append(el('tr', { class: 'h' }, el('td', { colspan: 2 }, group)));
    for (const [a, k] of rows) tbl.append(el('tr', {}, el('td', {}, a), el('td', {}, k)));
  }
  frame('Keyboard and mouse', el('div', { class: 'hp-body' }, tbl), () => openHelp());
}

export function closeHelp() { turn++; panel?.classList.remove('open'); }
export const helpOpen = () => !!panel?.classList.contains('open');
