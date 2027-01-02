// The open projects, as tabs at the top: go from one to another, each as it was left, and see where AI agents work. An agent
// never takes the window along; Follow does, until the user goes somewhere.
import { activeTab, app, forgetProject, isKept, keptRenamed, loadDoc, remember, scheduleSave, tabById } from './state.js';
import { contextMenu, el, modal, toast } from './util.js';
import { icons } from './icons.js';
import { DEMO_DOC } from './demos.js';

const KEY = 'groma.projects';
let open = [];                 // names, in the order of the tabs
let places = {};               // name -> { tab, view }: where the user was, for after a restart
let hooks = {};                // from main.js: { leave, home, newProject, openFile, recent, rename, switchTab }
let moving = 0;                // the window goes somewhere for an agent, not for the user
let leaving = null;            // the project it leaves for that: what the user does there meanwhile keeps them there
let trip = 0;                  // a newer number calls off the way to another project

const store = () => {
  if (app.background) return;
  try { localStorage.setItem(KEY, JSON.stringify({ open, places: Object.fromEntries(open.filter((n) => places[n]).map((n) => [n, places[n]])) })); } catch { /* full */ }
};
const note = () => { if (app.doc && open.includes(app.docName)) places[app.docName] = { tab: app.activeTabId, view: app.viewNow?.() }; };
export const openProjects = () => open;

export function initProjects(h, names) {
  hooks = h;
  try { const s = JSON.parse(localStorage.getItem(KEY) || '{}'); open = (s.open || []).filter((n) => names.includes(n)); places = s.places || {}; } catch { /* as if new */ }
  const tab = app.background && new URLSearchParams(location.search).get('tab');
  app.placeOf = app.background ? () => (tab ? { tab } : null) : (name) => places[name];
  app.agents = [];
  app.on('newdoc', note);
  app.on('doc', () => { if (!open.includes(app.docName) && app.docName !== DEMO_DOC) { open.push(app.docName); store(); } paint(); });
  app.on('tab', () => { if ((!moving || app.docName === leaving) && !app.byAgent) unfollow(); note(); store(); });
  addEventListener('pagehide', () => { note(); store(); });
}

/** open a project, or go to it, with the tab and view it was left with */
export async function goTo(name, { agent = false } = {}) {
  if (!agent) unfollow();                // also when it is the open one: the user wants to stay here
  const my = ++trip, wanted = () => my === trip && !(agent && app.isEditing());
  if (name === app.docName) return;
  hooks.leave();
  if (agent) { moving++; leaving = app.docName; }
  try {
    note();
    await scheduleSave.flush();
    const back = isKept(name) || places[name]?.view;
    if (!wanted() || !await loadDoc(name, { wanted })) return;
    remember(name);
    if (!back) hooks.home();
  } catch (e) { toast(`“${name}” could not be opened: ${e.message}`, 5000); } finally { if (agent) { moving--; leaving = null; } }
}
export function projectRenamed(from, to) {
  open = open.map((n) => (n === from ? to : n));
  if (places[from]) { places[to] = places[from]; delete places[from]; }
  keptRenamed(from, to);
  store(); paint();
}
export async function closeProject(name = app.docName) {
  if (open.length < 2 || !open.includes(name)) return false;
  const i = open.indexOf(name);
  if (name === app.docName) { await goTo(open[i + 1] || open[i - 1]); if (app.docName === name) return false; }
  open = open.filter((n) => n !== name);
  delete places[name];
  forgetProject(name);
  store(); paint();
  return true;
}
/** the project one tab to the right (1) or left (-1) */
export function nextProject(d) {
  if (open.length < 2) return false;
  goTo(open[(open.indexOf(app.docName) + d + open.length) % open.length]);
  return true;
}

// ------------------------------------------------------------ AI agents
/** the agents the engine's poll names: [{ id, name, doc, tab, tab_name, working }] */
export async function agentsAt(list) {
  const was = JSON.stringify(app.agents);
  app.agents = list;
  const f = app.following && list.find((a) => a.id === app.following.id);
  if (f && !moving && !app.isEditing()) {      // on its way there already: the next poll looks again
    if (f.doc !== app.docName) await goTo(f.doc, { agent: true });
    if (app.following && app.docName === f.doc && f.tab !== app.activeTabId && app.doc.tabs.some((t) => t.id === f.tab) && !app.isEditing()) {
      moving++;
      try { hooks.switchTab(f.tab); } finally { moving--; }
    }
  }
  if (JSON.stringify(list) !== was) { paint(); app.emit('agents'); }
}
/** agents at work in a tab of the open project */
export const agentsInTab = (id) => (app.agents || []).filter((a) => a.working && a.doc === app.docName && a.tab === id);
const who = (as) => as.map((a) => a.name).join(', ');
export const workingText = (as) => `${who(as)} ${as.length === 1 ? 'is' : 'are'} working here`;

function follow(a) {
  app.following = { id: a.id, name: a.name };
  paint();
  agentsAt([...app.agents]);
}
export function unfollow() {
  if (!app.following) return;
  app.following = null;
  if (leaving) trip++;
  paint();
}
async function goToAgent(a) {
  await goTo(a.doc);
  if (app.docName === a.doc && tabById(a.tab) && app.doc.tabs.some((t) => t.id === a.tab)) hooks.switchTab(a.tab);
}
function agentItems(as) {
  return as.flatMap((a) => [
    { header: `${a.name}${a.working ? ' is working' : ' worked'} in ${a.tab_name}` },
    { label: 'Go to its tab', icon: 'sparkle', disabled: a.doc === app.docName && a.tab === activeTab().id, action: () => goToAgent(a) },
    app.following?.id === a.id ? { label: 'Stop following', icon: 'xs', action: () => unfollow() }
      : { label: 'Follow it as it works', icon: 'sparkle', action: () => follow(a) },
  ]);
}

// ------------------------------------------------------------ the tabs
let dragged = null;
function chip(name) {
  const here = name === app.docName, as = (app.agents || []).filter((a) => a.doc === name), busy = as.filter((a) => a.working), only = !open.includes(name);
  const c = el('div', { class: 'ptab' + (here ? ' active' : '') + (only ? ' visiting' : ''), draggable: only ? 'false' : 'true', 'data-project': name,
    title: busy.length ? `${name}\n${busy.map((a) => `${a.name} is working in ${a.tab_name}`).join('\n')}` : here ? `${name}\nDouble-click to rename` : name });
  if (here) c.append(hooks.nameNode);
  else c.append(el('span', { class: 'pname' }, name));
  if (busy.length) c.append(el('button', { class: 'pagent', title: `${workingText(busy)}. Click for more`, onclick: (e) => { e.stopPropagation(); const r = c.getBoundingClientRect(); contextMenu(r.left, r.bottom + 2, agentItems(as)); } },
    el('i', {}), el('span', {}, busy.length === 1 ? busy[0].name : `${busy.length} agents`)));
  if (!only && open.length > 1) c.append(el('button', { class: 'pclose', title: 'Close this tab. The project stays saved', onclick: (e) => { e.stopPropagation(); closeProject(name); } }, '×'));
  c.addEventListener('click', () => goTo(name));
  c.addEventListener('auxclick', (e) => { if (e.button === 1) closeProject(name); });
  if (here) c.addEventListener('dblclick', () => hooks.rename());
  c.addEventListener('contextmenu', (e) => {
    e.preventDefault(); e.stopPropagation();
    contextMenu(e.clientX, e.clientY, [
      ...agentItems(as), as.length ? '-' : null,
      here ? { label: 'Rename document', icon: 'rename', action: () => hooks.rename() } : null,
      { label: 'Close tab', icon: 'xs', disabled: only || open.length < 2, action: () => closeProject(name) },
      { label: 'Close the other tabs', icon: 'xs', disabled: only || open.length < 2, action: async () => { await goTo(name); for (const n of [...open]) if (n !== name) await closeProject(n); } },
    ]);
  });
  c.addEventListener('dragstart', (e) => { dragged = name; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', name); });
  c.addEventListener('dragend', () => { dragged = null; });
  c.addEventListener('dragover', (e) => { if (dragged && dragged !== name) { e.preventDefault(); c.classList.add('drop'); } });
  c.addEventListener('dragleave', () => c.classList.remove('drop'));
  c.addEventListener('drop', (e) => {
    if (!dragged || only) return;
    e.preventDefault(); e.stopPropagation();
    const to = open.indexOf(name), from = open.indexOf(dragged);
    open.splice(to, 0, ...open.splice(from, 1));
    dragged = null; store(); paint();
  });
  return c;
}
let drawn = '';
export function paint() {
  const host = document.getElementById('projects');
  if (!host || !app.doc || !hooks.nameNode) return;
  const visiting = [...new Set((app.agents || []).filter((a) => a.working || app.following?.id === a.id).map((a) => a.doc))].filter((n) => !open.includes(n) && n !== app.docName);
  const names = [...open, ...(open.includes(app.docName) ? [] : [app.docName]), ...visiting];
  const key = JSON.stringify([names, app.docName, app.agents, app.following, open.length]);
  if (key === drawn || dragged) return;       // a menu, a tooltip or a double click survives the once-a-second poll
  drawn = key;
  host.replaceChildren(...names.map(chip), el('button', { class: 'icon-btn padd', title: 'Open or start another project', html: icons.plus, onclick: (e) => hooks.recent(e.currentTarget.getBoundingClientRect()) }));
  const f = document.getElementById('followChip');
  f.hidden = !app.following;
  f.replaceChildren(...(app.following ? [`Following ${app.following.name}`, el('button', { title: 'Stay here', onclick: () => unfollow() }, 'Stop')] : []));
  host.querySelector('.ptab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
