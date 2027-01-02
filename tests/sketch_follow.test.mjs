// Sketches made by AI agents with variables: changed variables give the same shape in the window (ui/js/solver.js) and in the
// engine (engine/sketchsolve.py), and it is the shape the agent would get by drawing it with the new values. No FreeCAD, no server.
// Run: node tests/sketch_follow.test.mjs   (PYTHON picks the interpreter, default python3)
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { analyze, solve } from '../ui/js/solver.js';
import { variablesBefore, refreshDimValues } from '../ui/js/mathx.js';

const engine = fileURLToPath(new URL('../engine', import.meta.url));
const PY = `
import json, sys
sys.path.insert(0, sys.argv[1])
import agent, live, sketchsolve
def feats(v): return [{"type": "variable", "id": k, "varName": k, "expr": str(x)} for k, x in v.items()]
out = {}
d = json.loads(sys.argv[2])
for name, ents in d["cases"].items():
    def draw(v):
        b = agent.SketchBuilder(env=live.Env(feats(v)))
        for e in ents: b.add(e)
        return b, b.result()
    b, sk = draw(d["was"])
    now = sketchsolve.followed(feats(d["now"]) + [{"type": "sketch", "id": "s", "sketch": sk}])[-1]
    out[name] = {"sk": sk, "kept": b.kept, "now": now["sketch"], "error": now.get("__exprError"), "fresh": draw(d["now"])[1]}
print(json.dumps(out))
`;
const was = { W: 40, H: 'W/2', r: 3 }, now = { W: 64, H: 'W/2', r: 4 };
const cases = {
  plate: [{ type: 'rect', cx: 0, cy: 0, w: '=W', h: '=H' }, { type: 'fillet', at: [['W/2', 'H/2'], ['-W/2', 'H/2']], r: '=r' }, { type: 'circle', cx: '=W/2-6', cy: '=-H/2+6', d: '=r' }],
  corner: [{ type: 'rect', x: '-W/2', y: 0, w: 'W', h: 'H' }, { type: 'chamfer', at: ['W/2', 'H'], d: 'r' }],
  steps: [{ type: 'polyline', points: [[0, 0], ['W', 0], ['W', 'H'], ['W/2', 'H'], ['W/2', '2*H'], [0, '2*H']], closed: true }],
  slots: [{ type: 'slot', x1: '-W/2', y1: 0, x2: 'W/2', y2: 0, width: 'r' }, { type: 'slot', x1: 0, y1: 20, x2: 'W', y2: '20+H', width: 5 }],
  arcs: [{ type: 'arc', cx: 5, cy: 0, r: 'W', start: 30, end: 120 }, { type: 'ellipse', cx: 'W', cy: 1, rx: 'W', ry: 'H', angle: 20 }],
  hexagon: [{ type: 'polygon', cx: 'W', cy: 0, r: 'H', sides: 6, rotation: 10 }],
  rest: [{ type: 'spline', points: [[0, 0], ['W', 5], [9, 'W']] }, { type: 'point', x: 'W', y: '-H' }, { type: 'text', text: 'AB', x: 'W', y: 0, height: 'H', angle: 30 }],
  grid: Array.from({ length: 40 }, (_, i) => ({ type: 'circle', cx: `=W*${1 + i % 8}`, cy: `=H*${1 + Math.floor(i / 8)}`, r: '=r/2' })),
};
const res = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-c', PY, engine, JSON.stringify({ cases, was, now })], { encoding: 'utf8' }));

let fails = 0;
const ok = (c, m) => { if (c) console.log('ok  ', m); else { fails++; console.error('FAIL', m); } };
const at = (sk) => [...Object.values(sk.points).flatMap((p) => [p.x, p.y]), ...sk.curves.filter((c) => c.r).map((c) => c.r)];
const gap = (a, b) => (a.length === b.length ? Math.max(...a.map((v, i) => Math.abs(v - b[i]))) : Infinity);
const env = variablesBefore(Object.entries(now).map(([k, v]) => ({ type: 'variable', id: k, varName: k, expr: String(v) })));
for (const [name, c] of Object.entries(res)) {
  ok(!c.error && !c.kept.length, `${name}: everything follows (${c.error || c.kept})`);
  const win = structuredClone(c.sk);
  refreshDimValues(win, env);
  const r = solve(win);
  ok(r.ok && gap(at(win), at(c.now)) < 1e-5, `${name}: window and engine agree (${gap(at(win), at(c.now)).toExponential(1)})`);
  ok(gap(at(c.now), at(c.fresh)) < 1e-5, `${name}: as if drawn with the new values (${gap(at(c.now), at(c.fresh)).toExponential(1)})`);
  ok(analyze(c.sk).dof === 0, `${name}: fully defined`);
}
console.log(fails ? `${fails} failed` : 'all sketches follow');
process.exit(fails ? 1 : 0);
