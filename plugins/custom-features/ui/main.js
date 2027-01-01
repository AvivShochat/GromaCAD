// Custom features plugin, window side: the toolbar button, the feature dialog and the code tab.
import { app, el, icons, openGuide, toast } from '/js/plugin-sdk.js';
import { CodeEditor } from './editor.js';
import { TAB_TYPE, describeCode, dialog, download, featureMenu, newTab, saveForAll, setCode, studioToUse, useFeature } from './features.js';

let editor = null, host = null, shownTab = null;

function check(t) {
  return describeCode(t.code).then((r) => {
    if (shownTab === t.id && editor.value === t.code) {
      editor.showErrors(r.errors, r.features.length ? `No errors. ${r.features.map((f) => f.label).join(', ')}` : 'No feature yet: write feature "Name" { ... }');
    }
    return r;
  });
}

function refresh(t) {
  document.getElementById('viewport').classList.add('gs-on');
  if (!host) {
    host = el('div', { id: 'scriptHost' });
    document.getElementById('viewport').append(host);
    editor = new CodeEditor(host, {
      onChange: async (code) => {
        const tab = app.doc.tabs.find((x) => x.id === shownTab);
        if (!tab || code === tab.code) return;
        const r = await describeCode(code);
        if (tab !== app.doc.tabs.find((x) => x.id === tab.id)) return;      // another document or an undo meanwhile
        setCode(tab, code, r.ok);
      },
      onCheck: () => { const tab = app.doc.tabs.find((x) => x.id === shownTab); if (tab) check(tab); },
    });
  }
  host.hidden = false;
  if (shownTab !== t.id) { editor.flush(); shownTab = t.id; editor.value = t.code || ''; } else if (!editor.pending) editor.value = t.code || '';
  check(t);
}

function hide() {
  if (!host || host.hidden) return;
  editor.flush();
  host.hidden = true;
  document.getElementById('viewport').classList.remove('gs-on');
}

async function panel(t, p) {
  const list = el('div', { class: 'gs-list' });
  p.append(el('div', { class: 'gs-panel' }, el('h4', {}, 'Features in this tab'), list,
    el('button', { class: 'btn', onclick: async () => { try { await saveForAll(t); } catch (e) { toast(e.message, 6000); } } }, 'Save for all documents'),
    el('button', { class: 'btn', onclick: () => download(t.name, t.code) }, 'Export'),
    el('button', { class: 'gs-link', onclick: () => openGuide('custom-features.language') }, 'Groma Script guide')));
  const r = await describeCode(t.code);
  if (!r.ok) { list.append(el('p', { class: 'muted' }, 'The code has an error, shown below it. Features made with it keep the last code that worked.')); return; }
  for (const f of r.features) {
    list.append(el('div', { class: 'gs-feature' }, el('div', {}, el('b', {}, f.label), el('div', { class: 'muted' }, f.params.map((x) => x.label).join(', ') || 'No inputs')),
      el('button', { class: 'btn primary', onclick: () => {
        const st = studioToUse();
        if (!st) { toast('Make a Part Design first'); return; }
        app.switchTab(st.id);
        useFeature(f, t.code, t.id, st);
      } }, 'Use in a Part Design')));
  }
}

export function activate(groma) {
  groma.addStyles('ui/custom.css');
  groma.registerFeatureDialog('custom', { ...dialog, icon: icons.sparkle });
  groma.addAction('custom.menu', (tab) => {
    if (!tab.features) return false;
    featureMenu(tab);
    return true;
  });
  groma.addTool('partStudio', ['custom.menu', 'sparkle', 'Custom features: made by you or an AI agent, and examples'], { before: 'tool.plane' });
  groma.addTabKind(TAB_TYPE, {
    label: 'Custom Features', icon: 'sparkle', toolset: TAB_TYPE, ownsView: true,
    create: (d) => newTab(d), refresh, hide, panel,
    handle: (action) => (/^(view|rotate|tool|asm)\.|^(fit|normalTo|check\.design)$/.test(action) ? false : undefined),
  });
  groma.addGuide({ id: 'custom-features.start', group: 'Part Designs', title: 'Features GromaCAD doesn\'t have', summary: 'Make your own, or ask an AI agent for one. See how each is built.', file: 'guides/custom-features.md' });
  groma.addGuide({ id: 'custom-features.language', group: 'Part Designs', title: 'Groma Script', summary: 'The language custom features are written in.', file: 'guides/language.md' });
}
