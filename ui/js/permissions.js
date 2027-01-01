// Menu > AI agent permissions: what AI agents may do without asking, for all apps or per app. The engine keeps and
// enforces it (engine/permissions.py); only this window can change it, and no agent tool does.
import { api, el, modal, toast } from './util.js';

const KINDS = [
  ['edit', 'Change designs', 'Sketches, features, assemblies, drawings, simulations'],
  ['new', 'New projects', 'Create a project, or rename one'],
  ['remove', 'Delete and restore', 'Delete a tab, version, comment or saved feature, or go back to an older version'],
  ['files', 'Files, downloads and other programs', 'Save a file, open or import one by its location, download from the internet, open your slicer'],
];
const LEVELS = [
  ['all', 'Ask before every change', 'Looking at your designs never asks. You can allow an app for an hour when a question comes.', ['edit', 'new', 'remove', 'files']],
  ['big', 'Ask before big steps', 'New projects, deleting and restoring, and anything outside GromaCAD. Other changes go ahead, and Ctrl+Z undoes them.', ['new', 'remove', 'files']],
  ['files', 'Ask only about files, downloads and other programs', 'AI agents build and change designs freely.', ['files']],
  ['none', 'Allow everything', 'Never asks, also not for files and other programs. An agent that is misled by something it reads could then save, read or download files without you noticing.', []],
];
const asks = (rules) => KINDS.filter(([k]) => rules[k] !== 'allow').map(([k]) => k).join();
const levelOf = (rules) => LEVELS.find((l) => l[3].join() === asks(rules))?.[0] || 'own';
const rulesOf = (level) => Object.fromEntries(KINDS.map(([k]) => [k, LEVELS.find((l) => l[0] === level)[3].includes(k) ? 'ask' : 'allow']));

export async function showPermissions() {
  let s;
  try { s = await api('/api/agent/permissions'); } catch (e) { toast(e.message); return; }
  const body = el('div', { class: 'agent-perms' });
  let fine = false;           // the switches stay open once they were opened
  const change = async (req) => {
    try { s = await api('/api/agent/permissions', req); } catch (e) { toast(e.message); }
    paint();
  };
  function paint() {
    const now = levelOf(s.rules);
    const radio = ([id, name, what]) => el('label', { class: 'perm-level' + (id === now ? ' on' : '') },
      el('input', { type: 'radio', name: 'perm-level', value: id, checked: id === now, onchange: () => change({ rules: rulesOf(id) }) }),
      el('span', {}, el('b', {}, name), el('span', { class: 'muted' }, what)));
    const det = el('details', { class: 'sim-adv', ontoggle: () => { fine = det.open; } }, el('summary', {}, 'Choose for each kind of change'),
      ...KINDS.map(([k, name, what]) => el('div', { class: 'perm-kind' }, el('span', {}, el('b', {}, name), el('span', { class: 'muted' }, what)),
        el('select', { 'data-kind': k, onchange: (e) => change({ rules: { ...s.rules, [k]: e.target.value } }) },
          el('option', { value: 'ask', selected: s.rules[k] !== 'allow' }, 'Ask'), el('option', { value: 'allow', selected: s.rules[k] === 'allow' }, 'Allow')))));
    det.open = fine || now === 'own';
    const apps = s.apps.map((a) => {
      const own = a.rules ? levelOf(a.rules) : 'same';
      return el('div', { class: 'perm-app' },
        el('div', { class: 'perm-who' }, el('b', {}, a.name), a.claimed && a.claimed !== a.name ? el('span', { class: 'muted' }, `calls itself “${a.claimed}”`) : '',
          el('span', { class: 'muted perm-path', title: a.program || '' }, a.program || 'Unknown program')),
        el('select', { onchange: (e) => change({ app: a.id, rules: e.target.value === 'same' ? null : rulesOf(e.target.value) }) },
          el('option', { value: 'same', selected: own === 'same' }, 'Same as above'),
          ...LEVELS.map(([id, name]) => el('option', { value: id, selected: own === id }, name))),
        el('button', { class: 'btn', onclick: () => change({ app: a.id, remove: true }) }, 'Remove'),
        a.allowed_until ? el('div', { class: 'perm-until' }, `Allowed without asking until ${new Date(a.allowed_until * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`,
          el('button', { class: 'btn', onclick: () => change({ app: a.id, stop: true }) }, 'End now')) : '');
    });
    body.replaceChildren(
      el('p', {}, 'What may AI agents do without asking you?'),
      el('div', { class: 'perm-levels' }, ...LEVELS.map(radio)), det,
      el('p', { class: 'muted' }, 'A change GromaCAD has to ask about is refused when you don’t answer, or when no GromaCAD window is open.'
        + (s.server ? ' In server mode, nothing is asked until you choose here: the key or access code an agent signs in with is its approval.' : '')),
      ...(s.server ? [] : [el('div', { class: 'sim-sec' }, 'Apps you allowed'),
        ...(apps.length ? apps : [el('p', { class: 'muted' }, 'None yet. GromaCAD asks when an AI app connects for the first time.')]),
        apps.length ? el('p', { class: 'muted' }, 'A removed app is asked about again the next time it connects.') : '',
        el('label', { class: 'perm-new' }, el('input', { type: 'checkbox', checked: s.ask_new, onchange: (e) => change({ ask_new: e.target.checked }) }),
          ' Ask when a new app wants to use GromaCAD')]));
  }
  paint();
  await modal('AI agent permissions', body, [{ label: 'Done', primary: true }]);
}
