// What a Part Design with Derived features is built from (ui/js/sources.js), and the first frame of the airflow dots.
// node tests/sources.test.mjs
import { readFileSync } from 'node:fs';
import { sourcesOf } from '../ui/js/sources.js';

let bad = 0;
const check = (name, ok) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}`); if (!ok) bad++; };
const der = (tab, doc = 'P') => ({ id: 'D' + tab, type: 'derived', doc, tab, parts: ['x'] });
const studio = (id, features, more) => ({ id, type: 'partStudio', name: id, features, rollback: null, ...more });
const make = () => ({ tabs: [studio('A', [{ id: 'e', type: 'extrude', depth: 5 }]), studio('B', [der('A')]), studio('C', [{ id: 'z', type: 'extrude', depth: 1 }]), studio('R', [der('S')]), studio('S', [der('R')])] });
const of = (doc, fs) => sourcesOf(fs, { name: 'P', doc, features: (t) => (t.rollback == null ? t.features : t.features.slice(0, t.rollback)) });
const change = (f) => { const d = make(); f(d); return of(d, [der('B')]).sig; };
const base = change(() => {});

check('a source of a source changes it', change((d) => { d.tabs[0].features[0].depth = 6; }) !== base);
check('a rolled back source changes it', change((d) => { d.tabs[0].rollback = 0; }) !== base);
check('another tab does not', change((d) => { d.tabs[2].features[0].depth = 9; }) === base);
check('nor a name, a folder or the order of tabs', change((d) => { d.tabs[0].name = 'n'; d.tabs[0].folder = 'f'; d.tabs.reverse(); }) === base);
check('a source that is gone changes it', change((d) => { d.tabs.shift(); }) !== base);
check('sources in a circle end', of(make(), [der('R')]).here);
const plain = of(make(), [{ id: 'e', type: 'extrude' }]), other = of(make(), [der('T', 'Other')]);
check('no Derived feature: nothing to follow', plain.sig === '' && !plain.here && !plain.elsewhere);
check('another document is asked for each time', other.elsewhere && !other.here);
check('a part it is fitted to can derive parts too', of(make(), [{ id: 's', type: 'sketch', __src: { h: [der('A')] } }]).here);

// the dots: run the real loop with a first frame that carries an earlier time than the start
const code = readFileSync(new URL('../ui/js/flowviz.js', import.meta.url), 'utf8');
const fn = code.slice(code.indexOf('function animateParticles'), code.indexOf('// ----', code.indexOf('function animateParticles')));
let frame; const thing = class { constructor() { this.attributes = {}; } setAttribute(n, a) { this.attributes[n] = a; } };
const THREE = { BufferGeometry: thing, BufferAttribute: class { constructor(a) { this.array = a; } }, PointsMaterial: thing, Points: thing };
const run = new Function('THREE', 'group', 'vp', 'requestAnimationFrame', 'performance', `let anim; ${fn}; return animateParticles;`)(
  THREE, { add() {} }, { requestRender() {} }, (f) => { frame = f; return 1; }, { now: () => 100 });
let err = null;
try {
  run({ nx: 9, ny: 9, nz: 9, h: 5, Uinf: 10 }, [{ pts: [[0, 0, 0], [1, 0, 0], [2, 0, 0]], spd: [10, 10, 10] }], { animate: true });
  frame(97); frame(113);
} catch (e) { err = e; }
check('the airflow dots survive a first frame from before the start', !err);
process.exit(bad ? 1 : 0);
