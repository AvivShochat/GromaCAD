// The window's part of engine/areas.py: a feature knows its sketch area by the curves round it (the mark "b"). Projects from
// before 0.39 have no marks. They get them here, from the model as it was, at the moment their sketch first changes.

function* refsIn(v) {
  if (Array.isArray(v)) { for (const x of v) yield* refsIn(x); return; }
  if (!v || typeof v !== 'object') return;
  if (v.kind === 'region' && v.sketch && v.c) yield v;
  else for (const x of Object.values(v)) yield* refsIn(x);
}
const unmarked = (features) => features.filter((f) => f.type !== 'sketch').flatMap((f) => [...refsIn(Object.values(f))]).filter((r) => !r.b);

// the same choice as the engine makes for a reference without a mark
export function nearest(ref, regions) {
  const far = (r) => Math.hypot(...r.c.map((x, i) => x - ref.c[i])) + (ref.a == null ? 0 : Math.abs(Math.sqrt(Math.max(r.a, 0)) - Math.sqrt(Math.max(ref.a, 0))));
  return (regions || []).reduce((m, r) => (!m || far(r) < far(m) ? r : m), null);
}

// the area a reference means in the present result, for an arrow or a highlight
export function areaOf(ref, regions) {
  const same = ref.b?.o && (regions || []).filter((r) => r.b && r.b.o.join() === ref.b.o.join());
  return nearest(ref, same?.length ? same : regions);
}

/** Before a change: -> a function to call after it, or null when everything has its mark.
 *  curves(features): {sketch id: its curves as text}; results: {tab id: last rebuild} */
export function beforeChange(doc, results, curves) {
  const was = doc.tabs.filter((t) => t.type === 'partStudio' && results[t.id]?.sketches && unmarked(t.features).length)
    .map((t) => ({ id: t.id, curves: curves(t.features), sketches: results[t.id].sketches }));
  if (!was.length) return null;
  return (now) => {
    for (const w of was) {
      const t = now.tabs.find((x) => x.id === w.id);
      if (!t) continue;
      const after = curves(t.features);
      for (const r of unmarked(t.features)) {
        if (!w.curves[r.sketch] || after[r.sketch] === w.curves[r.sketch]) continue;     // not changed: nothing to rebuild for
        const a = nearest(r, w.sketches.find((s) => s.id === r.sketch)?.regions);
        if (a?.b) Object.assign(r, { c: a.c, a: a.a, b: a.b });
      }
    }
  };
}
