// What a plugin's window code may import from GromaCAD: import { el, commit } from '/js/plugin-sdk.js';
// These names are part of the plugin API (docs/PLUGINS.md): they keep working while PLUGIN_API_VERSION has the same
// major number. The core's own modules can be moved around freely as long as this file still exports the names.
// A plugin that imports those modules directly may stop working with any update.

// the document and its rebuilt results
export { activeTab, app, commit, displayResult, engineFeatures, partName, regenStudio, rollbackIndex, tabById } from './state.js';
// building the interface
export { api, contextMenu, el, engineFetch, ico, modal, prompt, toast, uid } from './util.js';
export { icons } from './icons.js';
// features and picking
export { linearManip, refFromHit, startFeature, uploadModel } from './dialogs.js';
export { exportPart } from './actions.js';
export { openGuide } from './help.js';
// the 3D view: vp.setStudio(result, options), vp.setPlanesVisible({Top, Front, Right}), vp.fit()
export { vp } from './viewport.js';
// pictures on parts (1.2): result.parts[].pictures says where one lies
export { fromPicturePlane, pictureMesh, pictureUrl, toPicturePlane } from './pictures.js';
