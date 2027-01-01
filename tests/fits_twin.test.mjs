// Edit in place: ui/js/fitmath.js and engine/incontext.py must read the same references, move and follow them the same way.
// Usage: node tests/fits_twin.test.mjs (needs python3)
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import * as F from '../ui/js/fitmath.js';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const c = Math.cos(0.4), s = Math.sin(0.4);
const m = [c, -s, 0, 12, s, c, 0, -5, 0, 0, 1, 30];
// a plate with a round hole, and the same plate made longer with a smaller hole
const plate = (L, r, x) => ({ bbox: [0, 0, 0, L, 60, 10], faces: [{ c: [L / 2, 30, 10], n: [0, 0, 1], planar: true }, { c: [L / 2, 30, 0], n: [0, 0, -1], planar: true }],
  edges: [{ kind: 'line', c: [L / 2, 0, 10], a: [0, 0, 10], b: [L, 0, 10], p: [0, 0, 10, L, 0, 10] },
    { kind: 'circle', c: [x - r, 30, 10], center: [x, 30, 10], axis: [0, 0, 1], r, p: [x + r, 30, 10, x - r, 30, 10, x + r, 30, 10] },
    { kind: 'circle', arc: true, c: [L, 55, 10], center: [L - 5, 55, 10], axis: [0, 0, 1], r: 5, a: [L, 55, 10], b: [L - 5, 60, 10], m: [L - 1.4645, 58.5355, 10], p: [L, 55, 10, L - 5, 60, 10] },
    { kind: 'other', c: [10, 20, 10], p: [0, 20, 10, 10, 22, 10, L / 4, 20, 10] }] });
const before = plate(100, 8, 80), after = plate(130, 6, 84);
const frame = { o: F.point(m, [0, 0, 10]), x: F.turn(m, [1, 0, 0]), y: F.turn(m, [0, 1, 0]), n: [0, 0, 1] };
const fits = [{ id: 'A1', asm: 'S', inst: 'I1', poses: { I2: m }, parts: { I2: { studio: 'T2', part: 'E.1', name: 'Lid' } } }];
const face = { kind: 'face', part: 'A1^I2', c: F.point(m, [50, 30, 10]), n: [0, 0, 1], planar: true };
const feats = [{ id: 'F1', type: 'sketch', plane: { kind: 'face', part: 'A1^I2', c: face.c, n: face.n } }, { id: 'F2', type: 'extrude', endRef: face, regions: [{ kind: 'region', sketch: 'F1' }] }];
const doc = { tabs: [{ id: 'T1', type: 'partStudio', features: feats, fits }, { id: 'T2', type: 'partStudio', features: [{ id: 'E', type: 'extrude' }] },
  { id: 'S', type: 'assembly', instances: [{ id: 'I1', studio: 'T1', part: 'F2.1' }, { id: 'I2', studio: 'T2', part: 'E.1', name: 'Lid' }] }] };
const clone = (x) => JSON.parse(JSON.stringify(x));

function js() {
  const out = {};
  const studio = (id) => doc.tabs.find((t) => t.id === String(id).split('@')[0]);
  const ex = F.expand(feats, { doc, studio, engine: (x) => x });
  out.expand = ex.map((f) => [Object.entries(f.__around || {}).map(([k, a]) => [k, a.part, a.m]), Object.values(f.__src || {})]);
  out.depends = [F.dependsOn(doc, 'T1', 'T2', studio), F.dependsOn(doc, 'T2', 'T1', studio)];
  const refs = [clone(face), { kind: 'edge', part: 'A1^I2', c: F.point(m, [50, 0, 10]) }, { kind: 'vertex', part: 'A1^I2', p: F.point(m, [100, 0, 10]) }];
  out.follow = refs.map((r) => [F.followRef(r, after, m), r.c || r.p]);
  const r = clone(feats[1]);
  F.retarget(r, 'A1^I2', F.times(m, F.inverse(m.map((x, i) => x + (i === 3 ? 7 : 0)))));
  out.retarget = r.endRef.c;
  const sk = { points: { O: { x: 0, y: 0, fixed: true } }, curves: [], cons: [] };
  for (const e of before.edges) F.projectEdge(sk, 'A1^I2', e, m, frame);
  const show = () => sk.curves.map((q) => [q.type, q.r ?? null, ...['p1', 'p2', 'c', 's', 'e'].filter((k) => q[k]).map((k) => [sk.points[q[k]].x, sk.points[q[k]].y])]);
  out.project = show();
  for (const q of sk.curves) F.followCurve(sk, q, after, m, frame);
  out.followed = show();
  return out;
}
const py = `
import sys, json
sys.path.insert(0, sys.argv[1])
import incontext as F
d = json.load(sys.stdin)
doc, m, before, after, frame, face = (d[k] for k in ("doc", "m", "before", "after", "frame", "face"))
feats = doc["tabs"][0]["features"]
copy = lambda x: json.loads(json.dumps(x))
out = {}
ex = F.expand(feats, None, doc)
out["expand"] = [[[[k, a["part"], a["m"]] for k, a in (f.get("__around") or {}).items()], list((f.get("__src") or {}).values())] for f in ex]
out["depends"] = [F.depends_on(doc, "T1", "T2"), F.depends_on(doc, "T2", "T1")]
refs = [copy(face), {"kind": "edge", "part": "A1^I2", "c": F.point(m, [50, 0, 10])}, {"kind": "vertex", "part": "A1^I2", "p": F.point(m, [100, 0, 10])}]
out["follow"] = [[F.follow_ref(r, after, m), r.get("c") or r.get("p")] for r in refs]
r = copy(feats[1])
F.retarget(r, "A1^I2", F.times(m, F.inverse([x + (7 if i == 3 else 0) for i, x in enumerate(m)])))
out["retarget"] = r["endRef"]["c"]
n = [0]
def uid(p):
    n[0] += 1
    return p + str(n[0])
sk = {"points": {"O": {"x": 0, "y": 0, "fixed": True}}, "curves": [], "cons": []}
for e in before["edges"]:
    F.project(sk, "A1^I2", e, m, frame, uid)
show = lambda: [[q["type"], q.get("r")] + [[sk["points"][q[k]]["x"], sk["points"][q[k]]["y"]] for k in ("p1", "p2", "c", "s", "e") if q.get(k)] for q in sk["curves"]]
out["project"] = show()
for q in sk["curves"]:
    F.follow_curve(sk, q, after, m, frame)
out["followed"] = show()
print(json.dumps(out))
`;
const A = js(), B = JSON.parse(execFileSync('python3', ['-c', py, path.join(root, 'engine')], { input: JSON.stringify({ doc, m, before, after, frame, face }) }));
const close = (a, b) => (typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < 2e-4
  : Array.isArray(a) && Array.isArray(b) ? a.length === b.length && a.every((x, i) => close(x, b[i]))
    : a && b && typeof a === 'object' ? close(Object.keys(a).sort(), Object.keys(b).sort()) && Object.keys(a).every((k) => close(a[k], b[k])) : a === b);
let bad = 0;
const check = (name, ok, info) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : ` ${JSON.stringify(info)}`)); if (!ok) bad++; };
for (const k of Object.keys(A)) check(`${k}: the same in the window and the engine`, close(A[k], B[k]), [A[k], B[k]]);
check('a part is fitted to what it refers to, not the other way', A.depends[0] && !A.depends[1], A.depends);
check('the references moved to the new middle of the face and edge', A.follow[0][0] && close(A.follow[0][1], F.point(m, [65, 30, 10])) && close(A.follow[1][1], F.point(m, [65, 0, 10])), A.follow);
check('the projected hole has its new size and place', A.followed[1][1] === 6 && close(A.followed[1][2], [84, 30]), A.followed[1]);
check('the projected arc stays an arc of the same side', A.followed[2][0] === 'arc' && close(A.followed[2].slice(2), [[125, 55], [130, 55], [125, 60]]), A.followed[2]);
process.exit(bad ? 1 : 0);
