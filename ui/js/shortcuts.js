// Keyboard shortcuts — one table.
// Edit freely: keys are "shift+e", "ctrl+z", "f", "delete", etc.
export const KEYMAP = {
  global: {
    'ctrl+z': 'undo', 'ctrl+y': 'redo', 'ctrl+shift+z': 'redo',
    'f': 'fit', 'n': 'normalTo',
    'shift+1': 'view.front', 'shift+2': 'view.back', 'shift+3': 'view.left', 'shift+4': 'view.right',
    'shift+5': 'view.top', 'shift+6': 'view.bottom', 'shift+7': 'view.iso',
    'arrowleft': 'rotate.left', 'arrowright': 'rotate.right', 'arrowup': 'rotate.up', 'arrowdown': 'rotate.down',
    'escape': 'escape', 'enter': 'accept',
    's': 'skey', 'm': 'comments', '?': 'help', 'shift+?': 'help',
    'ctrl+s': 'save', 'ctrl+shift+s': 'project.saveAs', 'ctrl+o': 'project.open',
    'alt+pagedown': 'project.next', 'alt+pageup': 'project.previous', 'alt+w': 'project.close',
  },
  partStudio: {
    'shift+s': 'tool.sketch', 'shift+e': 'tool.extrude', 'shift+w': 'tool.revolve',
    'shift+f': 'tool.fillet', 'shift+c': 'tool.chamfer', 'shift+h': 'tool.hole',
    'delete': 'delete', 'backspace': 'delete',
    'y': 'toggle.planes',
  },
  sketch: {
    'ctrl+z': 'sk.undo', 'ctrl+y': 'sk.redo', 'ctrl+shift+z': 'sk.redo',
    'i': 'sk.coincident', 'h': 'sk.horizontal', 'v': 'sk.vertical', 'e': 'sk.equal', 't': 'sk.tangentArc',
    'l': 'sk.line', 'p': 'sk.point', 'r': 'sk.rect', 'c': 'sk.circle', 'a': 'sk.arc', 'd': 'sk.dimension',
    'q': 'sk.construction', 'u': 'sk.use', 'o': 'sk.offset', 'delete': 'sk.delete', 'backspace': 'sk.delete',
    'shift+r': 'sk.centerRect', 'shift+k': 'sk.toggleConstraints', 'shift+d': 'sk.toggleDimensions',
    'shift+f': 'sk.fillet', 'shift+c': 'sk.chamfer', 'shift+t': 'sk.text',
  },
  simulation: {
    'ctrl+enter': 'sim.run', 'delete': 'delete',
  },
  generative: {
    'ctrl+enter': 'gen.run',
  },
  drawing: {
    'd': 'dw.dim', 'b': 'dw.balloon', 'delete': 'delete', 'backspace': 'delete',
  },
  assembly: {
    'i': 'asm.insert', 't': 'asm.transform', 'j': 'asm.fastened', 'delete': 'delete', 'backspace': 'delete',
  },
};

export const SHORTCUT_HELP = [
  ['Mouse', [['Rotate', 'Right drag'], ['Pan', 'Middle drag / Ctrl + right drag'], ['Zoom', 'Scroll wheel'],
    ['Select', 'Left click'], ['Context menu', 'Right click']]],
  ['Views', [['Zoom to fit', 'F'], ['Normal to sketch / face', 'N'], ['Front / Back / Left / Right', 'Shift+1..4'],
    ['Top / Bottom / Isometric', 'Shift+5..7'], ['Rotate 15°', 'Arrow keys']]],
  ['Part Design', [['Sketch', 'Shift+S'], ['Extrude', 'Shift+E'], ['Revolve', 'Shift+W'], ['Fillet', 'Shift+F'],
    ['Chamfer', 'Shift+C'], ['Hole', 'Shift+H'], ['Shortcut toolbar', 'S'], ['Show / hide planes', 'Y'], ['Delete', 'Delete']]],
  ['Sketch', [['Point', 'P'], ['Line', 'L'], ['Corner rectangle', 'R'], ['Center rectangle', 'Shift+R'], ['Circle', 'C'],
    ['Arc (3-point)', 'A'], ['Dimension', 'D'], ['Construction', 'Q'], ['Use (project part edges)', 'U'], ['Coincident', 'I'], ['Horizontal / Vertical', 'H / V'], ['Drag a point without snapping', 'Hold Shift'],
    ['Equal', 'E'], ['Tangent arc', 'T'], ['Offset', 'O'], ['Polygon sides', '3–9 while drawing'], ['Exact size while drawing', 'Type it, then Enter'], ['Fillet / Chamfer a corner', 'Shift+F / Shift+C'], ['Text', 'Shift+T'], ['Dimension a line / circle', 'D, then click it once'],
    ['Dimension between two items', 'D, then Shift+click, click'], ['Edit a dimension', 'Double-click it'], ['Show / hide constraints', 'Shift+K'], ['Show / hide dimensions', 'Shift+D'], ['Finish tool', 'Esc'], ['Accept sketch', 'Enter']]],
  ['Assembly', [['Insert', 'I'], ['Fastened mate', 'J'], ['Transform', 'T'], ['Move a part', 'Left drag it'],
    ['Rotate / slide a mated part', 'Left drag it']]],
  ['Document', [['Comments for your AI', 'M'], ['Undo / Redo', 'Ctrl+Z / Ctrl+Y'], ['Save now', 'Ctrl+S'], ['Save as project file', 'Ctrl+Shift+S'], ['Open project file', 'Ctrl+O'], ['Next / previous project', 'Alt+Page Down / Page Up'], ['Close the project tab', 'Alt+W']]],
];

export function keyName(e) {
  const k = e.key.length === 1 ? e.key.toLowerCase() : e.key.toLowerCase();
  const parts = [];
  if (e.ctrlKey || e.metaKey) parts.push('ctrl');
  if (e.shiftKey && !(k === '?' && !e.ctrlKey)) parts.push('shift');
  if (e.altKey) parts.push('alt');
  // shift+digit arrives as symbols on most layouts: use e.code
  let key = k;
  if (/^Digit\d$/.test(e.code)) key = e.code.slice(5);
  parts.push(key);
  return parts.join('+');
}

export function bindShortcuts(getContexts, run) {
  window.addEventListener('keydown', (e) => {
    const t = e.target;
    const typing = t && ((t.tagName === 'INPUT' && !['checkbox', 'radio', 'button'].includes(t.type)) || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    const name = keyName(e);
    if (typing && !['escape', 'enter'].includes(name)) return;
    if (typing && name === 'enter') return; // inputs handle their own Enter
    for (const ctx of getContexts()) {
      const action = KEYMAP[ctx]?.[name];
      if (action && run(action, e) !== false) { e.preventDefault(); return; }
    }
  });
}
