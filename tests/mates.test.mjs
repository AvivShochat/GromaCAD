// Closed loops of mates and tangent contacts (ui/js/matesolver.js). The cases in mates_cases.json also run through
// the engine's twin: mates_test.py compares its poses with the ones this file prints with --poses.
import { readFileSync } from 'node:fs';
import { solveMechanism, HOLDS } from '../ui/js/matesolver.js';

const cases = JSON.parse(readFileSync(new URL('./mates_cases.json', import.meta.url)));
const out = [];
let bad = 0;
const check = (ok, what) => { if (!ok) { bad++; console.error('FAIL', what); } };
for (const c of cases) {
  const s = { ...c.sys, bodies: new Map(Object.entries(c.sys.bodies)), held: new Set(c.sys.held) };
  const r = solveMechanism(s, { search: c.search });
  check(r.ok === c.ok, `${c.name}: ok = ${r.ok}, errors ${JSON.stringify([...r.err])}`);
  if (c.ok) for (const [id, e] of r.err) check(e < HOLDS, `${c.name}: ${id} is off by ${e}`);
  if (c.want.tz != null) check(Math.abs(r.q.get(c.want.mate).tz - c.want.tz) < 1e-4, `${c.name}: lift ${r.q.get(c.want.mate).tz}, expected ${c.want.tz}`);
  for (const key of c.sys.held) { const [id, k] = key.split('|'); check(Math.abs(r.q.get(id)[k] - c.sys.mates.find((m) => m.id === id).q[k]) < 1e-9, `${c.name}: the held ${key} moved`); }
  out.push(Object.fromEntries(r.bodies));
}
if (process.argv.includes('--poses')) console.log(JSON.stringify(out));
else {
  // a crank driven round twice in 5 degree steps stays on the same way of closing and comes back to the same pose
  const base = cases[0].sys;
  let q2 = 41.75, q3 = 50.98, first = null;
  for (let a = 0; a <= 720; a += 5) {
    const mates = base.mates.map((m) => ({ ...m, q: { rz: { m1: a, m2: q2, m3: q3, m4: 0 }[m.id] } }));
    const r = solveMechanism({ ...base, mates, bodies: new Map(Object.entries(base.bodies)), held: new Set(base.held) });
    check(r.ok, `crank at ${a}`);
    q2 = r.q.get('m2').rz; q3 = r.q.get('m3').rz;
    first ??= q3;
  }
  check(Math.abs(q3 - first) < 1e-6, `after two turns the rocker joint is at ${q3}, not ${first}`);
  console.log(bad ? `${bad} failed` : `mates: ${cases.length} cases and a full turn OK`);
}
process.exit(bad ? 1 : 0);
