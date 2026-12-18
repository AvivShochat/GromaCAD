// Libraries plugin, window side: the Library tab kind, its toolbar, the Standard part dialog and the catalogue.
import { app } from '/js/state.js';
import { vp } from '/js/viewport.js';
import { studioPoseMats } from '/js/assembly.js';
import { uid } from '/js/util.js';
import { CATALOG, addImportFile, libraryResult, loadStandards, previewId, renderLibrary, runLibraryAction } from './library.js';

export async function activate(groma) {
  for (const t of [
    ['lib.standard', 'library', 'Add a standard part (screws, nuts, washers, bearings, electronics…)'],
    ['lib.import', 'importModel', 'Import a model into the library (STEP, IGES, STL, OBJ, 3MF…)'],
    ['lib.new', 'partStudio', 'Model your own part for the library'],
  ]) groma.addTool('library', t);

  groma.registerFeatureDialog('standard', {
    label: 'Standard part', icon: groma.ui.icons.library,
    defaults: () => ({}),
    build(d) {
      const spec = CATALOG.find((c) => c.kind === d.f.kind);
      if (!spec) { d.note('Standard parts need the FreeCAD engine'); return; }
      d.note(spec.label + (spec.standard ? ` (${spec.standard})` : '') + '. Threads are not modelled.');
      for (const p of spec.params) {
        if (p.type === 'choice') d.select(p.label, p.key, p.options.map((o) => [o, o]));
        else d.number(p.label, p.key, { unit: p.unit || '', min: p.min ?? 0 });
      }
    },
  });

  groma.addTabKind('library', {
    label: 'Library', icon: 'library', toolset: 'library', createAfter: 'assembly',
    create(d) {
      const n = d.tabs.filter((t) => t.type === 'library').length;
      return { id: uid('T'), type: 'library', name: n ? `Library ${n + 1}` : 'Library', items: [] };
    },
    // the 3D view: the selected item, at the size picked in the panel
    refresh(t) {
      const { item, res } = libraryResult(t);
      vp.setStudio(res, { colors: item?.partColors, hidden: {}, sketches: [], datumNames: {}, matrices: item && studioPoseMats(item, res?.parts) });
      const shown = !!(item && res?.parts?.length);   // a small screw sits inside the default planes: hide them while a part is shown
      vp.setPlanesVisible({ Top: !shown, Front: !shown, Right: !shown });
      const fitKey = shown && (app.results[previewId(item)] ? previewId(item) : item.id);   // refit once another size has been built
      if (shown && app._libFit !== fitKey) { app._libFit = fitKey; vp.fit(false); }
    },
    panel: (t, p) => renderLibrary(t, p),
    actionPrefix: 'lib.',
    action: (id, t, e) => runLibraryAction(id, t, e),
    refreshOn: ['results'],
    // a model file dropped on the window while a Library is open becomes a library item
    async dropFile(t, file, uploadModel) {
      await addImportFile(t, await uploadModel(file));
      return `Added ${file.name} to the library`;
    },
  });

  await loadStandards();
}

