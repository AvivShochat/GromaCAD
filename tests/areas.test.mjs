// ui/js/areas.js: projects from before 0.39 get the marks of their sketch areas when a sketch first changes
import { areaOf, beforeChange } from '../ui/js/areas.js';

let fails = 0;
const check = (name, ok, info = '') => { console.log((ok ? 'PASS ' : 'FAIL ') + name, ok ? '' : JSON.stringify(info)); if (!ok) fails++; };
const b = (o) => ({ o: [o], i: [], k: 'x1' });
const regions = [{ c: [15, 0, 0], a: 28, b: b('+c') }, { c: [30, 0, 0], a: 1700, b: b('+l') }];
const doc = () => ({ tabs: [{ id: 'T', type: 'partStudio', features: [{ id: 'S', type: 'sketch', w: 60 }, { id: 'S2', type: 'sketch', w: 1 },
  { type: 'extrude', regions: [{ kind: 'region', sketch: 'S', c: [29, 0, 0], a: 1721 }, { kind: 'region', sketch: 'S2', c: [0, 0, 0], a: 1 }] }] }] });
const curves = (fs) => Object.fromEntries(fs.filter((f) => f.type === 'sketch').map((f) => [f.id, String(f.w)]));
const results = { T: { sketches: [{ id: 'S', regions }, { id: 'S2', regions }] } };
const d = doc(), after = beforeChange(d, results, curves), refs = d.tabs[0].features[2].regions;
d.tabs[0].features[0].w = 130;
after(d);
check('the area of the changed sketch is marked as it was', refs[0].b?.o[0] === '+l' && refs[0].a === 1700, refs);
check('the other one is left alone, so nothing else is rebuilt', !refs[1].b, refs);
check('nothing to do once all are marked', beforeChange({ tabs: [{ id: 'T', type: 'partStudio', features: [{ type: 'extrude', regions: [refs[0]] }] }] }, results, curves) === null);
check('nothing to do without a rebuild', beforeChange(doc(), {}, curves) === null);
check('an arrow goes to the marked area', areaOf({ c: [15, 0, 0], a: 28, b: b('+l') }, regions) === regions[1]);
process.exit(fails ? 1 : 0);
