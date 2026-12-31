// Mechanism solver: moves the free motions of an assembly's mates until closed loops of mates close and tangent
// faces touch. Pure math, no three.js and no document access. Twin of engine/matesolver.py: the same steps in the
// same order, so the window and the engine always agree (tests/mates_cases.json runs through both).
//
// The mates that reach each part first form a tree (assembly.js builds it). Its pose follows directly from the mate
// values. Every other mate closes a loop: the part's pose and the one that mate asks for have to agree. All mate values,
// plus the pose of parts that only touch something, are unknowns; damped least squares steps find the nearest
// values that satisfy every loop and contact. Values given in `held` stay as they are (the crank being dragged).
//
// Matrices are row-major [r00 r01 r02 tx  r10 r11 r12 ty  r20 r21 r22 tz].
const { PI, sqrt, abs, sin, cos, atan2, asin, acos, max, min, hypot, floor } = Math;
const RAD = PI / 180;

// ------------------------------------------------------------ rigid matrices
export const IDENT = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0];
export function mul(A, B) {
  const o = new Array(12);
  for (let i = 0; i < 12; i += 4) {
    const a = A[i], b = A[i + 1], c = A[i + 2];
    o[i] = a * B[0] + b * B[4] + c * B[8];
    o[i + 1] = a * B[1] + b * B[5] + c * B[9];
    o[i + 2] = a * B[2] + b * B[6] + c * B[10];
    o[i + 3] = a * B[3] + b * B[7] + c * B[11] + A[i + 3];
  }
  return o;
}
export function inv(M) {
  const [a, b, c, x, d, e, f, y, g, h, i, z] = M;
  return [a, d, g, -(a * x + d * y + g * z), b, e, h, -(b * x + e * y + h * z), c, f, i, -(c * x + f * y + i * z)];
}
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const point = (M, p) => [M[0] * p[0] + M[1] * p[1] + M[2] * p[2] + M[3], M[4] * p[0] + M[5] * p[1] + M[6] * p[2] + M[7], M[8] * p[0] + M[9] * p[1] + M[10] * p[2] + M[11]];
const dirn = (M, p) => [M[0] * p[0] + M[1] * p[1] + M[2] * p[2], M[4] * p[0] + M[5] * p[1] + M[6] * p[2], M[8] * p[0] + M[9] * p[1] + M[10] * p[2]];
const pos = (M) => [M[3], M[7], M[11]];
function elem(kind, axis, v) {           // one elementary motion: 't'ranslate along or 'r'otate about x/y/z
  if (kind === 't') { const M = IDENT.slice(); M[3 + 4 * axis] = v; return M; }
  const c = cos(v), s = sin(v);
  if (axis === 0) return [1, 0, 0, 0, 0, c, -s, 0, 0, s, c, 0];
  if (axis === 1) return [c, 0, s, 0, 0, 1, 0, 0, -s, 0, c, 0];
  return [c, -s, 0, 0, s, c, 0, 0, 0, 0, 1, 0];
}
// move a matrix by a small world twist: turn by w about the world point c, then shift by v
function moved(M, w, v, c) {
  const a = sqrt(dot(w, w));
  let R = IDENT;
  if (a > 1e-15) {
    const [x, y, z] = [w[0] / a, w[1] / a, w[2] / a], s = sin(a), t = 1 - cos(a), k = cos(a);
    R = [t * x * x + k, t * x * y - s * z, t * x * z + s * y, 0, t * x * y + s * z, t * y * y + k, t * y * z - s * x, 0, t * x * z - s * y, t * y * z + s * x, t * z * z + k, 0];
  }
  const d = dirn(R, c);
  R = R.slice();
  R[3] = c[0] - d[0] + v[0]; R[7] = c[1] - d[1] + v[1]; R[11] = c[2] - d[2] + v[2];
  return ortho(mul(R, M));
}
function ortho(M) {                      // keep a matrix that is moved over and over a pure rotation
  let x = [M[0], M[4], M[8]], y = [M[1], M[5], M[9]];
  let l = sqrt(dot(x, x)); x = x.map((q) => q / l);
  const d = dot(x, y); y = y.map((q, i) => q - d * x[i]);
  l = sqrt(dot(y, y)); y = y.map((q) => q / l);
  const z = cross(x, y);
  return [x[0], y[0], z[0], M[3], x[1], y[1], z[1], M[7], x[2], y[2], z[2], M[11]];
}
// rotation vector that turns the axes of P into those of Q (world frame)
function rotErr(P, Q) {
  const R = (i, j) => Q[4 * i] * P[4 * j] + Q[4 * i + 1] * P[4 * j + 1] + Q[4 * i + 2] * P[4 * j + 2];
  const v = [R(2, 1) - R(1, 2), R(0, 2) - R(2, 0), R(1, 0) - R(0, 1)];
  const s = sqrt(dot(v, v)), c = R(0, 0) + R(1, 1) + R(2, 2) - 1;
  if (s < 1e-7 && c > 0) return [v[0] / 2, v[1] / 2, v[2] / 2];
  if (s < 1e-7) {                        // half a turn: the axis is the largest column of R + I
    let b = 0;
    for (const i of [1, 2]) if (R(i, i) > R(b, b)) b = i;
    const a = [0, 1, 2].map((i) => R(i, b) + (i === b ? 1 : 0)), l = sqrt(dot(a, a));
    return a.map((q) => q / l * PI);
  }
  const k = atan2(s, c) / s;
  return [v[0] * k, v[1] * k, v[2] * k];
}

// ------------------------------------------------------------ mates
// The free motion of each mate type as elementary motions in order: [kind, axis, dof key]
export const MATE_OPS = {
  fastened: [], revolute: [['r', 2, 'rz']], slider: [['t', 2, 'tz']], cylindrical: [['r', 2, 'rz'], ['t', 2, 'tz']],
  pinSlot: [['t', 0, 'tx'], ['r', 2, 'rz']], planar: [['t', 0, 'tx'], ['t', 1, 'ty'], ['r', 2, 'rz']],
  parallel: [['t', 0, 'tx'], ['t', 1, 'ty'], ['t', 2, 'tz'], ['r', 2, 'rz']],
  ball: [['r', 2, 'rz'], ['r', 1, 'ry'], ['r', 0, 'rx']], screw: [['r', 2, 'rz']],
};
const FLIP = [1, 0, 0, 0, 0, -1, 0, 0, 0, 0, -1, 0];
// free motion values (radians, mm) that best give the relative pose F (first connector's frame, turns and flip removed)
function extract(m, F) {
  const rz = atan2(F[4], F[0]);
  switch (m.type) {
    case 'revolute': return { rz };
    case 'slider': return { tz: F[11] };
    case 'cylindrical': return { rz, tz: F[11] };
    case 'pinSlot': return { tx: F[3], rz };
    case 'planar': return { tx: F[3], ty: F[7], rz };
    case 'parallel': return { tx: F[3], ty: F[7], tz: F[11], rz };
    case 'ball': return { rz, ry: asin(max(-1, min(1, -F[8]))), rx: atan2(F[9], F[10]) };
    case 'screw': return { rz: m.lead ? rz + 2 * PI * floor((F[11] / m.lead * 2 * PI - rz) / (2 * PI) + 0.5) : rz };
    default: return {};
  }
}

// ------------------------------------------------------------ contacts (tangent mate)
// Surfaces, in their part's frame:
//   { t: 'plane', o, z }        z = the face normal, out of the material
//   { t: 'cyl', o, z, r }       r > 0: outside of a round part, r < 0: inside of a hole, 0: a sharp straight edge
//   { t: 'sph', o, r }          r as above
//   { t: 'cone', o, z, a }      o = tip, z = from the tip into the cone, a = half angle (radians)
//   { t: 'prof', o, x, z, pts, closed }  an outline [px, py, tx, ty] (point, unit tangent) swept along z; the free
//                               side is on the right of the tangent
const RANK = { plane: 0, prof: 1, cyl: 2, sph: 3, cone: 4 };
const PAIRS = ['plane plane', 'plane prof', 'plane cyl', 'plane sph', 'plane cone', 'prof cyl', 'prof sph', 'cyl cyl', 'cyl sph', 'sph sph'];
export const canTouch = (a, b) => PAIRS.includes(a.t + ' ' + b.t) || PAIRS.includes(b.t + ' ' + a.t);
const unit = (a) => { const l = sqrt(dot(a, a)) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const place = (M, s) => ({ ...s, o: point(M, s.o), z: s.z && unit(dirn(M, s.z)), x: s.x && dirn(M, s.x) });
const hermite = (p, q, h, u) => {        // cubic through p and q with their tangents; h = chord length
  const u2 = u * u, u3 = u2 * u, a = 2 * u3 - 3 * u2 + 1, b = u3 - 2 * u2 + u, c = 3 * u2 - 2 * u3, d = u3 - u2;
  return [a * p[0] + b * h * p[2] + c * q[0] + d * h * q[2], a * p[1] + b * h * p[3] + c * q[1] + d * h * q[3]];
};
// smallest value of f over an outline: the best sample, then golden section in the segments next to it
function outlineMin(s, f) {
  const n = s.pts.length;
  let best = 0, fb = Infinity;
  for (let i = 0; i < n; i++) { const v = f(s.pts[i]); if (v < fb) { fb = v; best = i; } }
  let at = [best, 0, fb];
  for (const i of [best - 1, best]) {
    if (!s.closed && (i < 0 || i >= n - 1)) continue;
    const p = s.pts[(i + n) % n], q = s.pts[(i + 1) % n], h = hypot(q[0] - p[0], q[1] - p[1]);
    if (h < 1e-12) continue;
    let lo = 0, hi = 1;
    const G = (sqrt(5) - 1) / 2;
    let u1 = hi - G, u2 = lo + G, f1 = f(hermite(p, q, h, u1)), f2 = f(hermite(p, q, h, u2));
    for (let k = 0; k < 44; k++) {
      if (f1 < f2) { hi = u2; u2 = u1; f2 = f1; u1 = hi - G * (hi - lo); f1 = f(hermite(p, q, h, u1)); }
      else { lo = u1; u1 = u2; f1 = f2; u2 = lo + G * (hi - lo); f2 = f(hermite(p, q, h, u2)); }
    }
    const u = (lo + hi) / 2, v = f(hermite(p, q, h, u));
    if (v < at[2]) at = [(i + n) % n, u, v];
  }
  return at;
}
// signed distance of a world point to an outline (> 0 on the free side)
function outlineDist(s, c) {
  const y = cross(s.z, s.x), d = [c[0] - s.o[0], c[1] - s.o[1], c[2] - s.o[2]];
  const p = [dot(d, s.x), dot(d, y)];
  const [i, u, v] = outlineMin(s, (q) => (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2);
  const n = s.pts.length, a = s.pts[i], b = s.pts[(i + 1) % n];
  const h = hypot(b[0] - a[0], b[1] - a[1]);
  const q = u > 0 ? hermite(a, b, h, u) : a;
  const t = [a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u];
  const side = t[1] * (p[0] - q[0]) - t[0] * (p[1] - q[1]);
  return (side < 0 ? -1 : 1) * sqrt(max(0, v));
}
const perp = (z, v) => { const d = dot(z, v); return [v[0] - d * z[0], v[1] - d * z[1], v[2] - d * z[2]]; };
// what is left to fix (mm; tilts times L) for two placed surfaces to touch; flip: the other side
function contactErr(A, B, flip, L) {
  if (RANK[A.t] > RANK[B.t]) [A, B] = [B, A];
  const d = [B.o[0] - A.o[0], B.o[1] - A.o[1], B.o[2] - A.o[2]];
  const sg = flip ? -1 : 1;
  const tilt = (z, v) => perp(z, v).map((q) => q * L);
  const apart = (sum) => abs(flip ? A.r - B.r : sum);
  switch (A.t + ' ' + B.t) {
    case 'plane plane': return [...[0, 1, 2].map((i) => (B.z[i] + sg * A.z[i]) * L), dot(A.z, d)];
    case 'plane cyl': return [dot(A.z, B.z) * L, dot(A.z, d) - sg * abs(B.r)];
    case 'plane sph': return [dot(A.z, d) - sg * abs(B.r)];
    case 'plane cone': return [(dot(A.z, B.z) - sg * sin(B.a)) * L, dot(A.z, d)];
    case 'plane prof': {
      const y = cross(B.z, B.x), nx = dot(A.z, B.x) * sg, ny = dot(A.z, y) * sg;
      return [dot(A.z, B.z) * L, sg * outlineMin(B, (p) => nx * p[0] + ny * p[1])[2] + dot(A.z, d)];
    }
    case 'prof cyl': return [...tilt(A.z, B.z), outlineDist(A, B.o) - sg * abs(B.r)];
    case 'prof sph': return [outlineDist(A, B.o) - sg * abs(B.r)];
    case 'cyl cyl': { const q = perp(A.z, d); return [...tilt(A.z, B.z), sqrt(dot(q, q)) - apart(A.r + B.r)]; }
    case 'cyl sph': { const q = perp(A.z, d); return [sqrt(dot(q, q)) - apart(A.r + B.r)]; }
    case 'sph sph': return [sqrt(dot(d, d)) - apart(A.r + B.r)];
    default: return [];
  }
}

// ------------------------------------------------------------ the solver
const TOL = 1e-8;               // stop here
export const HOLDS = 1e-4;      // mm (tilts times the assembly's size): a mate off by less than this holds

/** sys: { bodies: Map id -> { M, float }, order: [{ mate, child, parent }] (tree, parents first),
 *         mates: [{ id, a, b, Ca, Cb, type, rot, flip, lead, q: {dof: value}, lim: {dof: [min, max]} }],
 *         contacts: [{ id, a, b, sa, sb, flip }], ties: [{ a: 'mate|dof', b: 'mate|dof', k, off }],
 *         held: Set of 'mate|dof', drag: { body, p (in the body's frame), to (world), n (view direction) } | null }
 *  Angles in q, lim and ties are degrees. Returns { ok, err: Map id -> mm, bodies: Map id -> matrix,
 *  q: Map mate id -> {dof: value}, floats: [body ids that were free to move], loops: Set of mate ids,
 *  linked: Set of the mates whose motion a loop or contact ties to others }. */
export function solveMechanism(sys, { search = false } = {}) {
  const S = setup(sys);
  let r = run(S, sys.drag);
  if (!r.ok && search) r = hunt(S) || r;
  return finish(S, r);
}

function setup(sys) {
  const mates = new Map(sys.mates.map((m) => [m.id, { ...m, ops: MATE_OPS[m.type] || [], dof: {} }]));
  const tree = new Set(sys.order.map((e) => e.mate));
  const vars = [];
  const held = sys.held || new Set();
  // relations first: a tied motion is its driver's variable times a factor
  const tieOf = new Map();
  for (const t of sys.ties || []) if (!tieOf.has(t.b)) tieOf.set(t.b, t);
  const isAngle = (key) => key.split('|')[1][0] === 'r';
  const varOf = new Map();
  const has = (key) => { const [id, k] = key.split('|'); return mates.get(id)?.ops.some((o) => o[2] === k); };
  const bind = (key, depth) => {
    if (varOf.has(key)) return varOf.get(key);
    const [id, k] = key.split('|'), m = mates.get(id), ang = isAngle(key), u = ang ? RAD : 1;
    const t = depth < 20 ? tieOf.get(key) : null;
    let d;
    if (t && has(t.a)) {
      const s = bind(t.a, depth + 1), ua = isAngle(t.a) ? RAD : 1;
      const f = t.k * u / ua;
      d = { v: s.v, c: f * s.c, o: t.off * u + f * s.o };
    } else {
      const [lo, hi] = m.lim?.[k] || [null, null];
      let x = m.q?.[k] || 0;
      if (lo != null) x = max(x, lo);
      if (hi != null) x = min(x, hi);
      const v = { x: x * u, lo: lo == null ? -Infinity : lo * u, hi: hi == null ? Infinity : hi * u, ang, held: false, i: vars.length };
      vars.push(v);
      d = { v, c: 1, o: 0, own: true };
    }
    varOf.set(key, d);
    // limits and holds of a tied motion act on the variable behind it
    if (!d.own && d.c) {
      const [lo, hi] = m.lim?.[k] || [null, null];
      const at = (x) => (x * u - d.o) / d.c;
      if (lo != null) { if (d.c > 0) d.v.lo = max(d.v.lo, at(lo)); else d.v.hi = min(d.v.hi, at(lo)); }
      if (hi != null) { if (d.c > 0) d.v.hi = min(d.v.hi, at(hi)); else d.v.lo = max(d.v.lo, at(hi)); }
    }
    if (held.has(key)) d.v.held = true;
    return d;
  };
  for (const m of mates.values()) for (const o of m.ops) m.dof[o[2]] = bind(`${m.id}|${o[2]}`, 0);
  // a ball joint nothing ties, limits or holds turns freely in space, so it has no gimbal lock
  for (const m of mates.values()) {
    if (m.type !== 'ball') continue;
    const ds = [m.dof.rz, m.dof.ry, m.dof.rx];
    const shared = (d) => [...varOf.values()].filter((x) => x.v === d.v).length > 1;
    if (ds.every((d) => d.own && !d.v.held && d.v.lo === -Infinity && d.v.hi === Infinity && !shared(d))) m.free = ds.map((d) => d.v.i);
  }
  const bodies = new Map([...sys.bodies].map(([id, b]) => [id, { M: b.M, float: null }]));
  for (const [id, b] of sys.bodies) {
    if (!b.float) continue;
    const f = [];
    for (let k = 0; k < 6; k++) { f.push(vars.length); vars.push({ x: 0, lo: -Infinity, hi: Infinity, ang: k < 3, held: false, i: vars.length, float: true }); }
    bodies.get(id).float = f;
  }
  const edges = sys.order.map((e) => ({ m: mates.get(e.mate), child: e.child, parent: e.parent, rev: mates.get(e.mate).a === e.child }));
  const up = new Map(edges.map((e) => [e.child, e]));
  const loops = [...mates.values()].filter((m) => !tree.has(m.id));
  const S = { sys, mates, vars, bodies, edges, up, rows: [...loops.map((m) => ({ id: m.id, a: m.a, b: m.b, m })), ...sys.contacts.map((c) => ({ id: c.id, a: c.a, b: c.b, c }))] };
  for (const m of mates.values()) if (m.free) m.R = ballR(m);
  // size of the mechanism: weighs turning against sliding
  pose(S);
  const pts = [];
  for (const m of mates.values()) pts.push(point(S.at.get(m.a), pos(m.Ca)), point(S.at.get(m.b), pos(m.Cb)));
  for (const c of sys.contacts) pts.push(point(S.at.get(c.a), c.sa.o), point(S.at.get(c.b), c.sb.o));
  let L = 0;
  for (let k = 0; k < 3; k++) { let lo = Infinity, hi = -Infinity; for (const p of pts) { lo = min(lo, p[k]); hi = max(hi, p[k]); } if (pts.length) L += (hi - lo) ** 2; }
  S.L = max(5, sqrt(L) / 2);
  for (const v of vars) v.s = v.ang ? 1 / (S.L * (v.float ? 3 : 1)) : 1;      // step scale: free parts slide rather than turn
  // a loop mate's own motion is read off the parts' present pose, not off a stored value that may be out of date
  const inTree = new Set();
  for (const e of edges) for (const o of e.m.ops) inTree.add(e.m.dof[o[2]].v.i);
  for (const m of loops) {
    const F = mul(mul(inv(mul(mul(S.at.get(m.a), m.Ca), elem('r', 2, (m.rot || 0) * PI / 2))), mul(S.at.get(m.b), m.Cb)), m.flip ? IDENT : FLIP);
    if (m.free) { m.R = ortho([...F.slice(0, 3), 0, ...F.slice(4, 7), 0, ...F.slice(8, 11), 0]); continue; }
    const q = extract(m, F);
    for (const k in q) {
      const d = m.dof[k], v = d.v;
      if (!d.own || v.held || inTree.has(v.i)) continue;
      let x = q[k];
      if (v.ang && m.type !== 'screw') {
        x += 2 * PI * floor((v.x - x) / (2 * PI) + 0.5);          // the turn nearest the stored one
        if (x > v.hi && x - 2 * PI >= v.lo) x -= 2 * PI;
        if (x < v.lo && x + 2 * PI <= v.hi) x += 2 * PI;
      }
      v.x = max(v.lo, min(v.hi, x));
    }
  }
  for (const v of vars) v.x = max(v.lo, min(v.hi, v.x));
  pose(S);
  return S;
}
const val = (d) => d.c * d.v.x + d.o;
const ballR = (m) => mul(mul(elem('r', 2, val(m.dof.rz)), elem('r', 1, val(m.dof.ry))), elem('r', 0, val(m.dof.rx)));

function freeMotion(m) {
  if (m.free) return m.R;
  let F = IDENT;
  for (const [kind, ax, k] of m.ops) {
    const x = val(m.dof[k]);
    F = mul(F, elem(kind, ax, x));
    if (m.type === 'screw') F = mul(F, elem('t', 2, (m.lead || 0) * x / (2 * PI)));
  }
  return F;
}
// first connector's frame after its quarter turns
const seat = (m) => (m.seat ||= mul(m.Ca, elem('r', 2, (m.rot || 0) * PI / 2)));
function pose(S) {
  S.at = new Map();
  for (const [id, b] of S.bodies) if (!S.up.has(id)) S.at.set(id, b.M);
  for (const e of S.edges) {
    const T = mul(mul(mul(seat(e.m), freeMotion(e.m)), e.m.flip ? IDENT : FLIP), inv(e.m.Cb));
    S.at.set(e.child, mul(S.at.get(e.parent), e.rev ? inv(T) : T));
  }
}
// world twists [var, wx wy wz vx vy vz] of a mate's second side against its first (v at the world origin)
function twists(S, m) {
  let F = mul(S.at.get(m.a), seat(m));
  const out = [];
  const turn = (w, c, o) => { const v = cross(o, w); return [w[0] * c, w[1] * c, w[2] * c, v[0] * c, v[1] * c, v[2] * c]; };
  if (m.free) {
    const o = pos(F);
    m.free.forEach((i, k) => out.push([i, ...turn([+(k === 0), +(k === 1), +(k === 2)], 1, o)]));
    return out;
  }
  for (const [kind, ax, k] of m.ops) {
    const d = m.dof[k], z = [F[ax], F[4 + ax], F[8 + ax]], x = val(d);
    if (kind === 't') out.push([d.v.i, 0, 0, 0, z[0] * d.c, z[1] * d.c, z[2] * d.c]);
    else {
      const t = turn(z, d.c, pos(F));
      if (m.type === 'screw') for (let q = 0; q < 3; q++) t[3 + q] += z[q] * d.c * (m.lead || 0) / (2 * PI);
      out.push([d.v.i, ...t]);
    }
    F = mul(F, elem(kind, ax, x));
  }
  return out;
}
// add a body's motion per unit of every variable (times sign) to tw: Map var -> twist
function bodyTwists(S, id, sign, tw, cache) {
  const add = (i, t, s) => {
    let a = tw.get(i);
    if (!a) tw.set(i, a = [0, 0, 0, 0, 0, 0]);
    for (let q = 0; q < 6; q++) a[q] += s * t[q];
  };
  for (;;) {
    const e = S.up.get(id);
    if (!e) break;
    let t = cache.get(e.m.id);
    if (!t) cache.set(e.m.id, t = twists(S, e.m));
    for (const [i, ...v] of t) add(i, v, e.rev ? -sign : sign);
    id = e.parent;
  }
  const f = S.bodies.get(id).float;
  if (f) {
    const o = pos(S.at.get(id));
    for (let k = 0; k < 3; k++) {
      const w = [+(k === 0), +(k === 1), +(k === 2)];
      add(f[k], [...w, ...cross(o, w)], sign);
      add(f[3 + k], [0, 0, 0, ...w], sign);
    }
  }
}

// error rows of one loop mate or contact; with J: their change per variable, [Map var -> value] per row
function rowErr(S, r, J, cache) {
  const A = S.at.get(r.a), B = S.at.get(r.b), L = S.L;
  if (r.m) {
    const m = r.m;
    const P = mul(mul(mul(A, seat(m)), freeMotion(m)), m.flip ? IDENT : FLIP), Q = mul(B, m.Cb);
    const w = rotErr(P, Q);
    const e = [Q[3] - P[3], Q[7] - P[7], Q[11] - P[11], w[0] * L, w[1] * L, w[2] * L];
    if (!J) return e;
    const tw = new Map();
    bodyTwists(S, r.b, 1, tw, cache);
    bodyTwists(S, r.a, -1, tw, cache);
    for (const [i, ...v] of twists(S, m)) { let a = tw.get(i); if (!a) tw.set(i, a = [0, 0, 0, 0, 0, 0]); for (let q = 0; q < 6; q++) a[q] -= v[q]; }
    const p = pos(Q);
    const rows = [0, 1, 2, 3, 4, 5].map(() => new Map());
    for (const [i, t] of tw) {
      const c = cross(t, p);
      for (let q = 0; q < 3; q++) { rows[q].set(i, t[3 + q] + c[q]); rows[3 + q].set(i, t[q] * L); }
    }
    J.push(...rows);
    return e;
  }
  const c = r.c, sa = place(A, c.sa);
  const e = contactErr(sa, place(B, c.sb), c.flip, L);
  if (!J) return e;
  // the error depends on the second part's pose against the first: one small move of it at a time
  const h = 1e-6, o = point(B, c.sb.o), G = [];
  for (let k = 0; k < 6; k++) {
    const u = [0, 0, 0], z = [0, 0, 0];
    u[k % 3] = k < 3 ? h / L : h;
    const e2 = contactErr(sa, place(k < 3 ? moved(B, u, z, o) : moved(B, z, u, o), c.sb), c.flip, L);
    G.push(e2.map((x, i) => (x - e[i]) / u[k % 3]));
  }
  const tw = new Map();
  bodyTwists(S, r.b, 1, tw, cache);
  bodyTwists(S, r.a, -1, tw, cache);
  const rows = e.map(() => new Map());
  for (const [i, t] of tw) {
    const q = cross(t, o);
    const g = [t[0], t[1], t[2], t[3] + q[0], t[4] + q[1], t[5] + q[2]];
    rows.forEach((m, n) => { let s = 0; for (let k = 0; k < 6; k++) s += G[k][n] * g[k]; m.set(i, s); });
  }
  J.push(...rows);
  return e;
}
// the grabbed point against the mouse ray: two weak rows across the view direction
function dragErr(S, d, J, cache) {
  const p = point(S.at.get(d.body), d.p), w = d.w;
  const e = [d.u, d.v].map((a) => w * dot(a, [p[0] - d.to[0], p[1] - d.to[1], p[2] - d.to[2]]));
  if (J) {
    const tw = new Map();
    bodyTwists(S, d.body, 1, tw, cache);
    const rows = [new Map(), new Map()];
    for (const [i, t] of tw) { const q = cross(t, p), v = [t[3] + q[0], t[4] + q[1], t[5] + q[2]]; rows[0].set(i, w * dot(d.u, v)); rows[1].set(i, w * dot(d.v, v)); }
    J.push(...rows);
  }
  return e;
}

// ---- groups of rows that share a variable are solved on their own; a group that already holds costs nothing
function groups(S, drag) {
  const items = S.rows.map((r) => ({ r }));
  if (drag) items.push({ drag });
  const owner = new Map(), par = items.map((_, i) => i);
  const root = (i) => { while (par[i] !== i) i = par[i] = par[par[i]]; return i; };
  items.forEach((it, i) => {
    const tw = new Map(), cache = new Map();
    if (it.r) { bodyTwists(S, it.r.a, 1, tw, cache); bodyTwists(S, it.r.b, -1, tw, cache); if (it.r.m) for (const t of twists(S, it.r.m)) tw.set(t[0], [1]); }
    else bodyTwists(S, it.drag.body, 1, tw, cache);
    it.vars = [...tw.keys()].filter((k) => !S.vars[k].held && tw.get(k).some((x) => x));      // joints both sides hang from cancel out
    for (const k of it.vars) { if (owner.has(k)) par[root(i)] = root(owner.get(k)); else owner.set(k, i); }
  });
  const out = new Map();
  items.forEach((it, i) => {
    const g = root(i);
    if (!out.has(g)) out.set(g, { rows: [], vars: new Set(), drag: null });
    const G = out.get(g);
    if (it.r) G.rows.push(it.r); else G.drag = it.drag;
    it.vars.forEach((k) => G.vars.add(k));
  });
  return [...out.values()].map((g) => ({ ...g, vars: [...g.vars].sort((a, b) => a - b) }));
}

const save = (S) => ({ x: S.vars.map((v) => v.x), R: [...S.mates.values()].filter((m) => m.free).map((m) => [m, m.R]), M: [...S.bodies].filter(([, b]) => b.float).map(([, b]) => [b, b.M]) });
function load(S, s) {
  S.vars.forEach((v, i) => { v.x = s.x[i]; });
  for (const [m, R] of s.R) m.R = R;
  for (const [b, M] of s.M) b.M = M;
  pose(S);
}
// add a step (per variable, scaled) to the variables
function step(S, g, dz) {
  const d = new Map(g.vars.map((i, n) => [i, dz[n] * S.vars[i].s]));
  for (const m of S.mates.values()) if (m.free && d.has(m.free[0])) {
    const w = m.free.map((i) => d.get(i) || 0), F = mul(S.at.get(m.a), seat(m));       // world turn -> the seat's frame
    m.R = moved(m.R, [0, 1, 2].map((k) => F[k] * w[0] + F[4 + k] * w[1] + F[8 + k] * w[2]), [0, 0, 0], [0, 0, 0]);
    m.free.forEach((i) => d.delete(i));
  }
  for (const [id, b] of S.bodies) if (b.float && d.has(b.float[0])) {
    const q = b.float.map((i) => d.get(i) || 0);
    b.M = moved(b.M, q.slice(0, 3), q.slice(3), pos(S.at.get(id)));
    b.float.forEach((i) => d.delete(i));
  }
  for (const [i, x] of d) { const v = S.vars[i]; v.x = max(v.lo, min(v.hi, v.x + x)); }
  pose(S);
}

// (A + lam I) x = b for a symmetric positive A (Cholesky); null when it breaks down
function cholesky(A, lam, b) {
  const n = b.length, U = [];
  for (let i = 0; i < n; i++) {
    const r = new Array(i + 1);
    for (let j = 0; j <= i; j++) {
      let s = A[i][j] + (i === j ? lam : 0);
      const q = U[j] || r;
      for (let k = 0; k < j; k++) s -= r[k] * q[k];
      if (i === j) { if (!(s > 0)) return null; r[i] = sqrt(s); } else r[j] = s / q[j];
    }
    U.push(r);
  }
  const x = b.slice();
  for (let i = 0; i < n; i++) { for (let k = 0; k < i; k++) x[i] -= U[i][k] * x[k]; x[i] /= U[i][i]; }
  for (let i = n - 1; i >= 0; i--) { for (let k = i + 1; k < n; k++) x[i] -= U[k][i] * x[k]; x[i] /= U[i][i]; }
  return x;
}
// damped least squares step for J z = -e, unknowns that would leave their limits stop there
function solveStep(S, g, J, e, lam) {
  const n = g.vars.length, m = J.length;
  const lo = g.vars.map((i) => (S.vars[i].lo - S.vars[i].x) / S.vars[i].s), hi = g.vars.map((i) => (S.vars[i].hi - S.vars[i].x) / S.vars[i].s);
  const fixed = new Array(n).fill(null);
  for (let pass = 0; pass <= n; pass++) {
    const free = [];
    for (let j = 0; j < n; j++) if (fixed[j] === null) free.push(j);
    const rhs = e.map((x, i) => { let s = -x; for (let j = 0; j < n; j++) if (fixed[j]) s -= J[i][j] * fixed[j]; return s; });
    const z = fixed.map((x) => x || 0);
    if (free.length) {
      let y;
      if (m <= free.length) {
        const A = J.map((a, i) => { const r = new Array(i + 1); for (let k = 0; k <= i; k++) { let s = 0; const b = J[k]; for (const j of free) s += a[j] * b[j]; r[k] = s; } return r; });
        let tr = 0; for (let i = 0; i < m; i++) tr += A[i][i];
        const w = cholesky(A, lam * (tr / m || 1), rhs);
        if (!w) return null;
        y = free.map((j) => { let s = 0; for (let i = 0; i < m; i++) s += J[i][j] * w[i]; return s; });
      } else {
        const A = free.map((a, i) => { const r = new Array(i + 1); for (let k = 0; k <= i; k++) { let s = 0; const b = free[k]; for (let q = 0; q < m; q++) s += J[q][a] * J[q][b]; r[k] = s; } return r; });
        let tr = 0; for (let i = 0; i < free.length; i++) tr += A[i][i];
        y = cholesky(A, lam * (tr / free.length || 1), free.map((j) => { let s = 0; for (let i = 0; i < m; i++) s += J[i][j] * rhs[i]; return s; }));
        if (!y) return null;
      }
      free.forEach((j, k) => { z[j] = y[k]; });
    }
    let out = false;
    for (const j of free) {
      if (z[j] < lo[j]) { fixed[j] = lo[j]; out = true; } else if (z[j] > hi[j]) { fixed[j] = hi[j]; out = true; }
    }
    if (!out) return z;
  }
  return null;
}

function errors(S, g, drag, J) {
  const cache = new Map(), e = [];
  for (const r of g.rows) e.push(...rowErr(S, r, J, cache));
  if (drag) e.push(...dragErr(S, drag, J, cache));
  return e;
}
const sq = (e) => { let s = 0; for (const x of e) s += x * x; return s; };
const worst = (e) => { let s = 0; for (const x of e) s = max(s, abs(x)); return s; };

function converge(S, g, drag, iters) {
  let e = errors(S, g, drag), F = sq(e), lam = drag ? 1e-6 : 1e-9, slow = 0;
  for (let it = 0; it < iters && worst(e) > TOL && lam < 1e10; it++) {
    if (!g.vars.length) break;
    const maps = [];
    e = errors(S, g, drag, maps);
    const J = maps.map((m) => g.vars.map((i) => (m.get(i) || 0) * S.vars[i].s));
    let done = false;
    while (lam < 1e10) {
      const z = solveStep(S, g, J, e, lam);
      if (z) {
        // no more than about 35 degrees, or that much of the mechanism's size, in one step
        const big = worst(z), cap = 0.6 * S.L;
        if (big > cap) for (let j = 0; j < z.length; j++) z[j] *= cap / big;
        if (big < 1e-13) { done = true; break; }
        const s = save(S);
        step(S, g, z);
        const e2 = errors(S, g, drag), F2 = sq(e2);
        if (F2 < F) {
          slow = F2 > F * 0.999 ? slow + 1 : 0;
          e = e2; F = F2; lam = max(1e-9, lam / 10);
          break;
        }
        load(S, s);
      }
      lam = max(lam * 10, 1e-7);
    }
    if (done || slow > 4) break;
  }
  return worst(errors(S, g, null)) < HOLDS;
}

function run(S, drag) {
  let ok = true;
  if (drag) {
    const n = drag.n, a = abs(n[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0];
    const u0 = perp(n, a), l = sqrt(dot(u0, u0)), u = u0.map((q) => q / l);
    drag = { ...drag, u, v: cross(n, u), w: 0.02 };
  }
  for (const g of groups(S, drag)) {
    if (worst(errors(S, g, null)) > TOL) {
      const s0 = save(S);
      if (!converge(S, g, null, 80)) {
        // not all of them can hold: keep those that can, first come first served, and leave the others open
        load(S, s0);
        ok = false;
        const rows = g.rows;
        g.rows = [];
        for (const r of rows.length > 1 ? rows : []) {
          const s1 = save(S);
          g.rows.push(r);
          if (!converge(S, g, null, 80)) { g.rows.pop(); load(S, s1); }
        }
      }
    }
    if (g.drag) {
      // pull the grabbed point towards the mouse, then close the loops exactly again
      const s1 = save(S);
      converge(S, g, g.drag, 30);
      if (g.rows.length && !converge(S, g, null, 30)) load(S, s1);
    }
  }
  return { ok };
}

// parts far from where they fit (a new mate): try again from other starting values, nearest ones first
function hunt(S) {
  const s0 = save(S);
  let seed = 12345;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 * 2 - 1; };
  for (const g of groups(S, null)) {
    if (worst(errors(S, g, null)) < HOLDS) continue;
    const s1 = save(S);
    let ok = false;
    for (let k = 1; k <= 24 && !ok; k++) {
      const a = min(1, k / 8);
      step(S, g, g.vars.map((i) => {
        const v = S.vars[i];
        if (Number.isFinite(v.lo) && Number.isFinite(v.hi)) return (v.lo + (v.hi - v.lo) * (rnd() + 1) / 2 - v.x) * a / v.s;
        return rnd() * a * (v.ang ? PI / v.s : 0.5 * S.L);
      }));
      ok = converge(S, g, null, 80);
      if (!ok) load(S, s1);
    }
    if (!ok) { load(S, s0); return null; }
  }
  return { ok: true };
}

function finish(S, r) {
  const err = new Map();
  for (const x of S.rows) err.set(x.id, worst(rowErr(S, x)));
  const q = new Map();
  for (const m of S.mates.values()) {
    const o = {};
    if (m.free) {
      const near = extract(m, m.R);
      for (const k in near) { let x = near[k]; x += 2 * PI * floor((m.dof[k].v.x - x) / (2 * PI) + 0.5); o[k] = x / RAD; }
    } else for (const [, , k] of m.ops) o[k] = val(m.dof[k]) / (k[0] === 'r' ? RAD : 1);
    q.set(m.id, o);
  }
  // mates that move together with a loop or contact
  const moves = new Set(groups(S, null).flatMap((g) => g.vars)), linked = new Set();
  for (const m of S.mates.values()) if (m.ops.some((o) => moves.has(m.dof[o[2]].v.i))) linked.add(m.id);
  return { ok: r.ok, err, bodies: S.at, q, floats: [...S.bodies].filter(([, b]) => b.float).map(([id]) => id), loops: new Set(S.rows.map((x) => x.id)), linked };
}
