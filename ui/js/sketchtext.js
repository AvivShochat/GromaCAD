// Sketch text: outlines come from the engine (engine/textoutline.py reads the fonts) and are stored in the sketch,
// so a document looks the same where the font is missing. This module fetches them and turns them into polylines.
import { api } from './util.js';

const cache = new Map();
let fontList = null;

/** Fonts sketch text can use: [{ id, family, style, bundled }] */
export function loadFonts() {
  return (fontList ||= api('/api/fonts').then((r) => r.fonts).catch((e) => { fontList = null; throw e; }));
}

/** Outline of a text: { w, h, c: contours, font }. Rejects with a message to show when the text can't be drawn. */
export function textOutline(text, font) {
  const key = `${font || ''}\n${text}`;
  if (!cache.has(key)) {
    if (cache.size > 200) cache.clear();
    cache.set(key, api('/api/text', { text, font }).then((o) => { if (o.error) throw new Error(o.error); return o; }).catch((e) => { cache.delete(key); throw e; }));
  }
  return cache.get(key);
}
