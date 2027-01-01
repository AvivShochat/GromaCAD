// Parts lists plugin, window side: the toolbar button of assemblies, the table (partslist.js), the part menu and the guide.
import { openGuide } from '/js/plugin-sdk.js';
import { init, isOpen, mark, partDialog, toggle, update } from './partslist.js';

export function activate(groma) {
  init({ api: groma.api, refresh: groma.refresh, openGuide: () => openGuide('parts-list') });
  groma.addStyles('ui/partslist.css');
  groma.addTool('assembly', ['asm.partsList', 'dwPartsList', 'Parts list: every part with its count, size, material and mass'], { after: 'asm.explode' });
  groma.addAction('asm.partsList', (t) => { if (t.type !== 'assembly') return false; toggle(); return true; });
  groma.addMenuItem('part', { label: 'Material and part number…', icon: 'dwPartsList', action: (st, pid) => { partDialog(st, pid); } });
  groma.addGuide({ id: 'parts-list', group: 'Assemblies', title: 'Parts lists', summary: 'Count parts, set materials, see the mass, export to a spreadsheet and number the parts on a drawing.' });
  for (const ev of ['doc', 'tab', 'results', 'external']) groma.on(ev, () => { if (isOpen() || document.getElementById('bomPanel')) update(); });
  groma.on('selection', mark);
}
