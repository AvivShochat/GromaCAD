// What a Part Design with Derived features is built from, besides its own features: the Part Designs its parts come from,
// and theirs. Dependency-free (tests/sources.test.mjs); the engine does the same in engine/savedmodels.py.

const inside = (f) => [f, ...Object.values(f?.__src || {}).flatMap((fs) => fs.flatMap(inside))];     // with the parts it is fitted to

/** ctx: { name, doc, features(studio) }: the open document and a Part Design's features as the engine gets them.
 *  here: it has sources in this document; sig: a text that changes when any of those does; elsewhere: it also reads another
 *  document, which this window can't see change. */
export function sourcesOf(features, ctx) {
  const seen = new Map();
  let elsewhere = false;
  const look = (fs) => {
    for (const f of fs.flatMap(inside)) {
      if (f?.type !== 'derived' || !f.doc || !f.tab) continue;
      if (f.doc !== ctx.name) { elsewhere = true; continue; }
      if (seen.has(f.tab)) continue;
      const st = ctx.doc?.tabs.find((t) => t.id === f.tab && t.type === 'partStudio');
      const from = st ? ctx.features(st) : null;
      seen.set(f.tab, from);
      if (from) look(from);
    }
  };
  look(features);
  return { here: seen.size > 0, elsewhere, sig: seen.size ? JSON.stringify([...seen]) : '' };
}
