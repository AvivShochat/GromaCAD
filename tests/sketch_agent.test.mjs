// Sketches made by AI agents (engine/agent.py SketchBuilder) checked with the window's own solver: rounded and
// chamfered shapes and text must come out solved and fully defined, as if drawn by hand. No FreeCAD, no server.
// Run: node tests/sketch_agent.test.mjs   (PYTHON picks the interpreter, default python3)
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { analyze, solve, toEngineEntities } from '../ui/js/solver.js';

const engine = fileURLToPath(new URL('../engine', import.meta.url));
const PY = `
import json, sys
sys.path.insert(0, sys.argv[1])
import agent, textoutline
from mock_engine import sketch_to_entities
out = {}
for name, ents in json.loads(sys.argv[2]).items():
    b = agent.SketchBuilder(env={"R": 5.0})
    try:
        for e in ents: b.add(e)
        sk = b.result()
        out[name] = {"sk": sk, "ents": sketch_to_entities(sk)}
    except agent.AgentError as err:
        out[name] = {"error": str(err)}
vis = textoutline.visual_order
out["bidi"] = [vis("GROMA 26"), vis("\\u05e9\\u05dc\\u05d5\\u05dd 26 (ab)"), vis("ab \\u05e9\\u05dc 12.5 cd")]
print(json.dumps(out))
`;
const rect = { type: 'rect', cx: 10, cy: 5, w: 60, h: 40 };
const all = [[-20, -15], [40, -15], [40, 25], [-20, 25]];
const cases = {
  rounded: [rect, { type: 'fillet', at: all, r: 'R' }],
  one: [{ type: 'rect', x: 0, y: 0, w: 30, h: 20 }, { type: 'fillet', at: [0, 0], r: 4 }],
  chamfered: [rect, { type: 'chamfer', at: all, d: 3 }],
  uneven: [rect, { type: 'chamfer', at: all.slice(0, 2), d1: 3, d2: 7 }],
  poly: [{ type: 'polyline', points: [[0, 0], [40, 0], [25, 30], [5, 20]], closed: true }, { type: 'fillet', at: [[25, 30], [5, 20]], r: 3 }],
  hexagon: [{ type: 'polygon', cx: 0, cy: 0, r: 20, sides: 6 }, { type: 'fillet', at: [20, 0], r: 3 }],
  text: [{ type: 'text', text: 'GROMA 26', x: 5, y: 8, height: 12 }],
  centred: [{ type: 'text', text: 'שלום', height: 8, align: 'center', font: 'Heebo|Bold' }],
  slanted: [{ type: 'text', text: 'Up', x: 3, y: 4, height: 6, angle: 30 }],
  upright: [{ type: 'text', text: 'Up', x: 3, y: 4, height: 6, angle: 90 }],
  tooBig: [rect, { type: 'fillet', at: [40, 25], r: 45 }],
  nowhere: [rect, { type: 'fillet', at: [0, 0], r: 2 }],
  noGlyph: [{ type: 'text', text: 'שלום', font: 'Allerta Stencil|Regular' }],
  noFont: [{ type: 'text', text: 'A', font: 'Nope|Regular' }],
};
const res = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-c', PY, engine, JSON.stringify(cases)], { encoding: 'utf8' }));

let fails = 0;
const ok = (c, m) => { if (c) console.log('ok  ', m); else { fails++; console.error('FAIL', m); } };
for (const name of ['rounded', 'one', 'chamfered', 'uneven', 'poly', 'hexagon', 'text', 'centred', 'slanted', 'upright']) {
  const { sk, ents, error } = res[name];
  if (error) { ok(false, `${name}: ${error}`); continue; }
  const was = JSON.stringify(sk.points), r = solve(sk), an = analyze(sk);
  const now = sk.points, moved = Math.max(...Object.entries(JSON.parse(was)).map(([id, p]) => Math.hypot(p.x - now[id].x, p.y - now[id].y)));
  ok(r.ok && moved < 1e-6 && an.dof === 0 && !an.overdefined, `${name}: solved as built and fully defined (dof ${an.dof}, moved ${moved.toExponential(1)})`);

  const js = toEngineEntities(sk);
  ok(js.length === ents.length && js.every((e, i) => e.type === ents[i].type && (e.type !== 'text' || Math.abs(e.u[0] - ents[i].u[0]) + Math.abs(e.v[1] - ents[i].v[1]) < 1e-9)), `${name}: engine and window read it the same way`);
}
ok(/too big/.test(res.tooBig.error), 'a radius that does not fit is refused');
ok(/no corner/.test(res.nowhere.error), 'a fillet away from any corner is refused');
ok(/has no/.test(res.noGlyph.error) && /No font/.test(res.noFont.error), 'missing letters and fonts are explained');
ok(JSON.stringify(res.bidi) === JSON.stringify(['GROMA 26', '(ab) 26 םולש', 'ab 12.5 לש cd']), 'Hebrew is drawn right to left with its numbers the right way round');
if (fails) { console.error(`${fails} failed`); process.exit(1); }
console.log('all agent sketch checks passed');
