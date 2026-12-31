// Test plugin UI: a toolbar button and a dialog for the helloBlock feature.
export function activate(groma) {
  groma.addIcon('helloBlock', '<svg viewBox="0 0 24 24" width="20" height="20"><rect x="5" y="5" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>');
  groma.registerFeatureDialog('helloBlock', {
    label: 'Hello block', icon: groma.ui.icons.helloBlock,
    defaults: () => ({ size: 10 }),
    build(d) { d.number('Size', 'size'); },
  });
  groma.addTool('partStudio', ['tool.helloBlock', 'helloBlock', 'Hello block (test plugin)'], { after: 'tool.plane' });
  window.__helloPlugin = { activated: true, ping: () => groma.api('ping?say=yo') };
}
