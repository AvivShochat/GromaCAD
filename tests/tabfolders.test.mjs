// node tests/tabfolders.test.mjs — folders in the tab bar, inside each other (ui/js/tabfolders.js)
import { canHold, deleteFolder, folderRows, moveFolder, moveTab, outer, parents, tree } from '../ui/js/tabfolders.js';
let bad = 0;
const check = (name, got, want) => { const ok = JSON.stringify(got) === JSON.stringify(want); if (!ok) bad++; console.log(ok ? 'ok  ' : 'FAIL', name, ok ? '' : JSON.stringify(got)); };
const T = (id, folder) => ({ id, ...(folder ? { folder } : {}) }), F = (id, parent) => ({ id, name: id, open: false, ...(parent ? { parent } : {}) });
const show = (d) => { const s = (l) => l.map((n) => (n.folder?.id ? `${n.folder.id}(${s(n.items)})` : n.id)).join(' '); return s(tree(d.tabs, d.folders)); };

const old = { tabs: [T('a', 'F'), T('b'), T('c', 'F'), T('d', 'G')], folders: [F('F'), F('G'), F('E')] };
check('an old project looks as before', show(old), 'F(a c) b G(d) E()');
check('no folders at all', show({ tabs: [T('a')] }), 'a');
check('a folder that is gone counts as none', show({ tabs: [T('a', 'X'), T('b', 'F')], folders: [F('F', 'X')] }), 'a F(b)');

const d = { tabs: [T('a', 'F'), T('b'), T('c', 'G'), T('e', 'H')], folders: [F('F'), F('G', 'F'), F('H', 'G'), F('E', 'H')] };
check('folders in folders', show(d), 'F(a G(c H(e E()))) b');
check('all tabs in it are counted', tree(d.tabs, d.folders)[0].tabs.length, 3);
check('the folders around one', outer(d.folders, 'E'), ['H', 'G', 'F']);
check('rows with their depth', folderRows(d.tabs, d.folders).map((r) => r.folder.id + r.depth), ['F0', 'G1', 'H2', 'E3']);
check('not into itself or what lies in it', [canHold(d.folders, 'F', 'F'), canHold(d.folders, 'E', 'F'), canHold(d.folders, 'F', 'H')], [false, false, true]);
check('such a move changes nothing', [moveFolder(d, 'F', { folder: 'E' }), show(d)], [false, 'F(a G(c H(e E()))) b']);

moveFolder(d, 'H', { folder: 'F' });
check('a folder moves with all in it', show(d), 'F(a G(c) H(e E())) b');
check('where it went is open', d.folders.find((f) => f.id === 'F').open, true);
moveFolder(d, 'H', {});
check('out, to the end', show(d), 'F(a G(c)) b H(e E())');
moveFolder(d, 'H', { before: 'b' });
check('in front of a tab', show(d), 'F(a G(c)) H(e E()) b');
deleteFolder(d, 'F');
check('deleting keeps tabs and inner folders', show(d), 'a G(c) H(e E()) b');
moveFolder(d, 'H', { folder: 'G' }); deleteFolder(d, 'H');
check('they go to the folder around it', show(d), 'a G(c e E()) b');

moveTab(d, 'b', { folder: 'E' });
check('a tab into an inner folder', show(d), 'a G(c e E(b))');
moveTab(d, 'b', { before: 'a' });
check('and out, in front of another', show(d), 'b a G(c e)'.replace('e)', 'e E())'));
const n = { tabs: [T('x', 'F'), T('y')], folders: [F('F')] };
moveTab(n, 'y', { folder: 'F' });
check('the tab right behind a folder goes in', show(n), 'F(x y)');

for (const c of [[F('A', 'B'), F('B', 'A')], [F('A', 'B'), F('B', 'C'), F('C', 'A')], [F('A', 'A')]]) {
  const s = { tabs: [T('t', 'A')], folders: c };
  check(`a circle of ${c.length} loses nothing`, [[...parents(c).values()].includes(null), (show(s).match(/[ABCt]/g) || []).length], [true, c.length + 1]);
}
console.log(bad ? `\n${bad} failed` : '\nall passed');
process.exit(bad ? 1 : 0);
