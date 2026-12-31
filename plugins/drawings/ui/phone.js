// Drawings plugin on the phone viewer (view only): a Drawing tab is shown as its sheet, drawn by the engine like on
// the desktop (drawing.js).
export function activate(groma) {
  groma.addTabKind('drawing', {
    label: 'Drawing', icon: 'drawing',
    async paper(tab, doc) {
      if (!tab.views?.length) return { notes: ['This drawing has no views yet.'] };
      const r = await fetch('/api/p/drawings/render', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ doc: { name: doc.name, tabs: doc.tabs }, tab: tab.id }) }).then((x) => x.json());
      if (r.error) throw new Error(r.error);
      return { svg: r.svg, W: r.W, H: r.H, notes: (r.errors || []).map((e) => e.message) };
    },
  });
}
