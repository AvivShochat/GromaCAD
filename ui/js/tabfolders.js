// Folders in the tab bar, also inside each other. A tab names its folder (tab.folder) and a folder the one it lies in
// (folder.parent). Versions up to 0.38 don't know parent and show all folders side by side. No window: tests/tabfolders.test.mjs.

/** id -> the id of the folder it lies in, or null. A folder that is gone counts as none, and so does a circle (two people can
 *  put two folders into each other at the same moment), so every folder is always reachable */
export function parents(folders = []) {
  const byId = new Map(folders.map((f) => [f.id, f])), out = new Map();
  for (const f of folders) {
    let p = byId.get(f.parent) || null;
    for (let q = p; q; q = out.has(q.id) ? byId.get(out.get(q.id)) : null) if (q === f) { p = null; break; }
    out.set(f.id, p ? p.id : null);
  }
  return out;
}

/** the folders around this one, from the inside out */
export function outer(folders, id) {
  const up = parents(folders), out = [];
  for (let p = up.get(id); p; p = up.get(p)) out.push(p);
  return out;
}
/** a folder can't go into itself or into one that lies in it */
export const canHold = (folders, into, id) => into !== id && !outer(folders, into).includes(id);

/** [tab | { folder, items, tabs }] in the order of the bar: a folder stands where its first tab is, empty ones come last.
 *  tabs: all tabs in it, also those in inner folders */
export function tree(tabs, folders = []) {
  const up = parents(folders), top = { items: [] };
  const nodes = new Map(folders.map((f) => [f.id, { folder: f, items: [], tabs: [] }])), put = new Set();
  const place = (id) => {
    if (put.has(id)) return;
    put.add(id);
    const p = up.get(id);
    if (p) place(p);
    (p ? nodes.get(p) : top).items.push(nodes.get(id));
  };
  for (const t of tabs) {
    const n = nodes.get(t.folder);
    if (!n) { top.items.push(t); continue; }
    place(t.folder);
    n.items.push(t);
    for (let id = t.folder; id; id = up.get(id)) nodes.get(id).tabs.push(t);
  }
  for (const f of folders) place(f.id);
  return top.items;
}
/** the folders as the bar has them, [{ folder, depth }] */
export function folderRows(tabs, folders) {
  const walk = (items, depth) => items.flatMap((n) => (n.folder?.id ? [{ folder: n.folder, depth }, ...walk(n.items, depth + 1)] : []));
  return walk(tree(tabs, folders), 0);
}

const inside = (doc, id) => { const fs = doc.folders || []; return (t) => !!t.folder && (t.folder === id || outer(fs, t.folder).includes(id)); };
/** put these tabs in front of the tab `before`, else behind the last tab of the folder `into`, else at the end */
function reorder(doc, moving, before, into) {
  const rest = doc.tabs.filter((t) => !moving.includes(t));
  let i = before ? rest.findIndex((t) => t.id === before) : -1;
  if (i < 0 && into) i = rest.findLastIndex(inside(doc, into)) + 1 || -1;
  rest.splice(i < 0 ? rest.length : i, 0, ...moving);
  doc.tabs = rest;
}
function open(doc, id) { for (const x of [id, ...outer(doc.folders || [], id)]) { const f = (doc.folders || []).find((y) => y.id === x); if (f) f.open = true; } }

export function moveTab(doc, id, { before = null, folder = null }) {
  const t = doc.tabs.find((x) => x.id === id);
  if (!t || id === before) return;
  reorder(doc, [t], before, folder);
  if (folder) { t.folder = folder; open(doc, folder); } else delete t.folder;
}
export function moveFolder(doc, id, { before = null, folder = null }) {
  const f = (doc.folders || []).find((x) => x.id === id);
  if (!f || (folder && !canHold(doc.folders, folder, id))) return false;
  const mine = doc.tabs.filter(inside(doc, id));
  if (mine.some((t) => t.id === before)) return false;
  reorder(doc, mine, before, folder);
  if (folder) { f.parent = folder; open(doc, folder); } else delete f.parent;
  return true;
}
/** its tabs and inner folders stay, in the folder it was in */
export function deleteFolder(doc, id) {
  const p = parents(doc.folders).get(id), mine = doc.tabs.filter(inside(doc, id)), at = doc.tabs.indexOf(mine[0]);
  doc.tabs = doc.tabs.filter((t) => !mine.includes(t));
  if (mine.length) doc.tabs.splice(at, 0, ...mine);        // side by side, where the folder stood
  for (const t of doc.tabs) if (t.folder === id) { if (p) t.folder = p; else delete t.folder; }
  for (const f of doc.folders) if (f.parent === id) { if (p) f.parent = p; else delete f.parent; }
  doc.folders = doc.folders.filter((f) => f.id !== id);
}
