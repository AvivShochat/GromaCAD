// node tests/units_test.mjs — units / expressions in ui/js/mathx.js against tests/units_cases.json
import { readFileSync } from 'node:fs';
import { Q, evaluateQ, fieldNumber, isQ } from '../ui/js/mathx.js';
const T = JSON.parse(readFileSync(new URL('./units_cases.json', import.meta.url), 'utf8'));
const env = Object.fromEntries(Object.entries(T.env).map(([k, v]) => [k, Array.isArray(v) ? new Q(...v) : v]));
let bad = 0;
const close = (a, b) => (typeof a === 'boolean' || typeof b === 'boolean' ? a === b : Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b)));
for (const [x, want] of T.cases) {
  let got, err = null;
  try { const v = evaluateQ(x, env); got = isQ(v) ? [v.v, v.units()] : [v, '']; } catch (e) { err = e.message; }
  const ok = want.error !== undefined ? err !== null && err.includes(want.error) : err === null && close(got[0], want[0]) && got[1] === want[1];
  if (!ok) { bad++; console.log('FAIL', JSON.stringify(x), 'got', err ?? JSON.stringify(got), 'want', JSON.stringify(want)); }
}
for (const [x, kind, want] of T.fields) {
  let got, err = null;
  try { got = fieldNumber(evaluateQ(x, env), kind); } catch (e) { err = e.message; }
  const ok = typeof want === 'object' ? err !== null && err.includes(want.error) : err === null && close(got, want);
  if (!ok) { bad++; console.log('FAIL field', JSON.stringify(x), kind, 'got', err ?? got, 'want', JSON.stringify(want)); }
}
console.log(bad ? `${bad} failed` : `all ${T.cases.length + T.fields.length} passed`);
process.exit(bad ? 1 : 0);
