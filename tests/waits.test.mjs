// The rule "always show what is happening" (docs/ARCHITECTURE.md), checked in the source: every request the window
// makes to the engine has a name in ui/js/activity.js WAITS, or is in ELSEWHERE because its state shows somewhere else,
// and slow ones go through api() / engineFetch(), which give it a line with progress and Stop.
//   node tests/waits.test.mjs
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { ELSEWHERE, WAITS, detail } from '../ui/js/activity.js';

let bad = 0;
const check = (name, ok, info = '') => { console.log(ok ? 'PASS' : 'FAIL', name, ok ? '' : info); if (!ok) bad++; };
const walk = (d) => readdirSync(d).flatMap((n) => { const p = join(d, n); return n === 'vendor' ? [] : statSync(p).isDirectory() ? walk(p) : /\.m?js$/.test(n) ? [p] : []; });
const root = new URL('..', import.meta.url).pathname;
const files = [...walk(join(root, 'ui/js')), ...readdirSync(join(root, 'plugins')).flatMap((p) => { try { return walk(join(root, 'plugins', p, 'ui')); } catch { return []; } })];
const unknown = [], raw = [];
const own = ['activity.js', 'later.js', 'util.js', 'log.js'];          // these make the requests
for (const f of files) {
  const text = readFileSync(f, 'utf8').replace(/^\s*\/\/.*$/gm, '');
  for (const m of text.matchAll(/(api|engineFetch|upload)\(\s*['"`](\/api\/[\w\-/]+)/g)) {
    const p = m[2].replace(/\/$/, '');
    if (p !== '/api/p' /* any plugin's route: "Working" */ && !ELSEWHERE.has(p) && !WAITS[p] && !Object.keys(WAITS).some((k) => p.startsWith(k + '/')) && !(m[1] === 'upload')) unknown.push(`${f.slice(root.length)}: ${p}`);
  }
  if (!own.some((n) => f.endsWith('/' + n))) for (const m of text.matchAll(/\bfetch\(\s*['"`](\/api\/[\w\-/]+)[^\n]*method: 'POST'/g)) if (m[1] !== '/api/stop') raw.push(`${f.slice(root.length)}: ${m[1]}`);
}
check('every request says what the user waits for (ui/js/activity.js WAITS or ELSEWHERE)', !unknown.length, [...new Set(unknown)].join('\n  '));
check('no request to the engine goes around api() or engineFetch()', !raw.length, raw.join('\n  '));
check('progress in words', detail(11, 40, 'edge') === 'edge 12 of 40' && detail(3, 0, 'sizes tried') === '3 sizes tried' && detail(0, 0) === '' && detail(5, 10, '%2 of 4 MB') === '2 of 4 MB: 50%', [detail(11, 40, 'edge'), detail(3, 0, 'sizes tried'), detail(5, 10, '%2 of 4 MB')]);
process.exit(bad ? 1 : 0);
