// Generative plugin, window side: the Generative Part tab kind (its panel, 3D view, picking, menu and toolbar). The
// engine side (topology optimisation) is plugins/generative/engine; runs and stored results go through /api/gen/*.
import { adoptGenJob, genAction, genContextMenu, genHover, genPickRef, genView, newGenTab, refreshGenViewport, renderGenPanel } from './generative.js';

export function activate(groma) {
  for (const t of [
    ['gen.parts', 'partStudio', 'Edit parts: sketch, extrude or import the design space and the parts to keep'],
    ['gen.derive', 'derived', 'Bring in parts from another tab'],
    '|',
    ['gen.fixed', 'simFixed', 'Fixed support'],
    ['gen.force', 'simForce', 'Force'],
    ['gen.pressure', 'simPressure', 'Pressure'],
    ['gen.gravity', 'simGravity', 'Gravity'],
    ['gen.clear', 'genClear', 'Clear face: keep material off a flat or round face of a Keep part'],
    '|',
    ['gen.run', 'simRun', 'Generate', 'Ctrl+Enter']
  ]) groma.addTool('generative', t);

  groma.addTabKind('generative', {
    label: 'Generative Part', icon: 'generative', toolset: 'generative',
    createAfter: 'simulation', createRegen: true,
    create: (d) => newGenTab(d),            // [the Generative Part, the Part Design holding its parts]
    simView: true,                           // drawn in the 3D view like a simulation (legend, probe)
    refresh: (t) => refreshGenViewport(t),
    panel: (t, p) => renderGenPanel(t, p),
    pickRef: (hit, t) => genPickRef(hit, t),
    contextMenu: (e, hit, t) => genContextMenu(e, hit, t),
    hover: (x, y) => genHover(x, y),
    agentView: (t, spec) => genView(t, spec),
    adoptJob: (tabId, jobId) => adoptGenJob(tabId, jobId),
    handle: (action, t) => (action.startsWith('gen.') ? genAction(action, t) : undefined),
    refreshOn: ['results', 'simjob'],
  });
}
