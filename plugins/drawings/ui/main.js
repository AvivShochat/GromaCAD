// Drawings plugin, window side: the Drawing tab kind (a sheet view of its own), its toolbar and styles.
import { activeDrawingTool, addBaseView, drawingAction, newDrawingTab, refreshDrawing, sheetView, renderDrawingPanel,
  runDrawingAction, setDrawingHooks, showDrawing } from './drawing.js';

export function activate(groma) {
  groma.addStyles('ui/drawing.css');
  setDrawingHooks({ renderPanel: groma.refresh.panel, refreshToolbar: groma.refresh.toolbar });
  for (const t of [
    ['dw.base', 'dwBase', 'Base view: a view of a Part Design or an assembly (with the views next to it)'],
    ['dw.projected', 'dwProjected', 'Projected view: click a view, then where the new view goes'],
    ['dw.section', 'dwSection', 'Section view: draw a cut line across a view'],
    ['dw.detail', 'dwDetail', 'Detail view: an enlarged circle of a view'],
    '|',
    ['dw.dim', 'dimension', 'Dimension: points, edges, circles or two edges (angle)', 'D'],
    ['dw.note', 'dwNote', 'Note'],
    ['dw.balloon', 'dwBalloon', 'Balloon: an item number pointing at a part'],
    ['dw.partsList', 'dwPartsList', 'Parts list (show / hide)'],
    '|',
    ['dw.sheet', 'drawing', 'Sheet size, scale, projection and title block'],
    ['dw.pdf', 'dwPdf', 'Export PDF'],
    { group: [['dw.dxf', 'export', 'Export DXF'], ['dw.svg', 'export', 'Export SVG']] },
  ]) groma.addTool('drawing', t);

  groma.addTabKind('drawing', {
    label: 'Drawing', icon: 'drawing', toolset: 'drawing',
    create(d) { const t = newDrawingTab(d); d.activeTab = t.id; return t; },
    afterCreate() { setTimeout(() => addBaseView(), 50); },
    ownsView: true,                         // the sheet replaces the 3D view
    agentView: (t, spec) => sheetView(t, spec),
    refresh: (t) => refreshDrawing(t),
    hide: () => showDrawing(false),
    panel: (t, p) => renderDrawingPanel(t, p),
    activeTools: () => (activeDrawingTool() ? ['dw.' + activeDrawingTool()] : []),
    handle(action, t) {
      if (action.startsWith('dw.')) return runDrawingAction(action, t);
      if (['escape', 'delete', 'fit'].includes(action)) return drawingAction(action);
      if (action.startsWith('view.') || action.startsWith('rotate.') || action.startsWith('tool.') || action.startsWith('asm.')
        || action === 'normalTo' || action === 'check.design') return false;
      return undefined;
    },
  });
}
