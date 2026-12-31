// The 3D part on the page, in plain WebGL 2. Everything it draws was made in GromaCAD: part.bin has the parts of
// a groma (the Roman surveying tool the app is named after), flow.bin smoke lines through its OpenFOAM result, stress.bin its frame bent by 400 N along x, y and z.
{
  const $ = (id) => document.getElementById(id);
  const canvas = $('gl'), stage = $('stage');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const gl = canvas.getContext('webgl2', { antialias: true, alpha: true, premultipliedAlpha: true });
  const BLUE = [.17, .42, .93], STEEL = [.70, .75, .82], AMBER = [.96, .64, .20], BLACK = [.13, .15, .19];
  // colour of each part, and how far it lifts when the groma is pulled apart (mm)
  const PARTS = { Foot: [BLUE, 0], Staff: [BLUE, 24], Bracket: [STEEL, 50], Cross: [AMBER, 82], Lines: [BLACK, 62], Bobs: [AMBER, 42] };

  const VS = `#version 300 es
  layout(location=0) in vec3 p; layout(location=1) in vec3 n; layout(location=2) in vec3 f; layout(location=3) in vec3 ux; layout(location=4) in vec3 s; layout(location=5) in vec3 uy; layout(location=6) in vec3 uz; layout(location=7) in vec3 r;
  uniform mat4 vp; uniform float grow, solo, reach; uniform vec3 force, off, hang[5]; uniform float hung; out vec3 N, W; out float S;
  void main(){ vec3 q = mix(f, p, grow) / 100., m = n;
    if (hung > .5) {        // turn each plumb line and its bob about the point it hangs from
      vec2 r = p.xy / 100. - vec2(22., 0.); int i = length(r) < 20. ? 4 : (r.x > 0. ? 0 : 1) + (r.y > 0. ? 0 : 2);
      vec3 at = i == 4 ? vec3(22., 0., 152.) : vec3(vec2(22., 0.) + sign(r) * 45.25, 168.), d = hang[i], w = vec3(d.y, -d.x, 0.), v = q - at;
      if (solo > .5) {      // the stress test keeps only the middle line (solo 1) and its bob (2), and the line stretches to any length
        if (i != 4) { gl_Position = vec4(0., 0., 9., 1.); return; }
        if (solo > 1.5) v.z += 121. - reach; else if (v.z < 0.) v.z *= (reach - 7.) / 114.;
      }
      if (v.z < 0.) { q = at + v + cross(w, v) + cross(w, cross(w, v)) / (1. - d.z); m = n + cross(w, n) + cross(w, cross(w, n)) / (1. - d.z); }
    }
    // Any pull is a mix of the three solved ones: movements add up, and von Mises stress combines through r, how alike two of them are.
    vec3 a = s * force / 100.;
    q += off + (ux * force.x + uy * force.y + uz * force.z) * (5. / 2500.); W = q; N = m;
    S = sqrt(max(0., dot(a, a) + 2. * (a.x * a.y * r.x + a.x * a.z * r.y + a.y * a.z * r.z))); gl_Position = vp * vec4(q, 1.); }`;
  const FS = `#version 300 es
  precision highp float; in vec3 N, W; in float S; out vec4 o; uniform vec3 col, eye; uniform float heat, line, alpha;
  vec3 ramp(float t){ t = clamp(t, 0., 1.) * 5.;
    vec3 c[6] = vec3[6](vec3(.12,.31,.85), vec3(.09,.66,.88), vec3(.18,.76,.42), vec3(.91,.84,.16), vec3(.94,.54,.14), vec3(.87,.17,.12));
    int i = int(min(t, 4.)); return mix(c[i], c[i+1], t - float(i)); }
  void main(){
    if (line > .5) { o = vec4(col * alpha, alpha); return; }
    vec3 n = normalize(N), v = normalize(eye - W); if (dot(n, v) < 0.) n = -n;
    vec3 l = normalize(vec3(-.35, -.55, .9)), l2 = normalize(vec3(.9, -.2, .25));
    vec3 c = heat >= 0. ? ramp(S * heat) : col;
    float d = max(dot(n, l), 0.), d2 = max(dot(n, l2), 0.), h = .5 + .5 * n.z;
    float spec = pow(max(dot(n, normalize(l + v)), 0.), 38.), rim = pow(1. - max(dot(n, v), 0.), 4.);
    float k = heat >= 0. ? .5 : 1.;
    c = c * (mix(.34, .62, k == 1. ? h * .6 : 1.) + .55 * d + .16 * d2) + vec3(1.) * (spec * .28 + rim * .14) * k;
    o = vec4(c * alpha, alpha); }`;
  // the ground: a soft shadow under the part and a fine grid that fades out
  const GS = `#version 300 es
  precision highp float; in vec3 N, W; in float S; out vec4 o; uniform float alpha, dots, only; uniform vec3 hang[5];
  void main(){ vec2 g = abs(fract(W.xy / 20. - .5) - .5) / fwidth(W.xy / 20.); float r = length(W.xy);
    float a = (1. - min(min(g.x, g.y), 1.)) * .30 * smoothstep(230., 60., r);
    float sh = .42 * smoothstep(62., 24., length(W.xy - vec2(-20., 3.))) * alpha;
    for (int i = only > .5 ? 4 : 0; i < 5; i++) {                                    // and one under each bob
      vec2 at = i == 4 ? vec2(22., 0.) : vec2(22., 0.) + 45.25 * vec2(i % 2 == 0 ? 1. : -1., i < 2 ? 1. : -1.);
      sh = max(sh, .42 * smoothstep(12., 1., length(W.xy - at - hang[i].xy * (i == 4 ? 121. : 137.))) * dots);
    }
    o = vec4(vec3(.30, .42, .62) * a * (1. - sh) + vec3(.05, .09, .18) * sh, a * (1. - sh) + sh); }`;

  // smoke lines in the wind: one ribbon per piece of line, always facing the viewer, with puffs that travel at the air's own speed
  const WS = `#version 300 es
  layout(location=0) in vec3 a; layout(location=1) in float ta; layout(location=2) in vec4 da; layout(location=3) in vec3 b; layout(location=4) in float tb; layout(location=5) in vec4 db;
  uniform mat4 vp; uniform vec2 px; uniform float height; out float T, V, P, A, E;
  void main(){ float k = float(gl_VertexID >> 1), side = float(gl_VertexID & 1) * 2. - 1.;
    vec4 p = vp * vec4(a / 50., 1.), q = vp * vec4(b / 50., 1.); vec2 d = (q.xy / q.w - p.xy / p.w) / px; d = length(d) > 0. ? normalize(d) : vec2(1., 0.);
    vec4 o = mix(p, q, k); o.xy += (vec2(-d.y, d.x) * side + d * (k * 2. - 1.) * .4) * 1.5 * px * o.w;
    T = mix(ta, tb, k) / 600.; V = mix(da.x, db.x, k) / 12.; P = da.y / 255.; E = side;
    A = exp(-pow((8. + 12. * da.z - height) / 9., 2.)); gl_Position = da.w > .5 || A < .02 ? vec4(2., 2., 2., 1.) : o; }`;
  const AS = `#version 300 es
  precision highp float; in float T, V, P, A, E; out vec4 o; uniform float now, puffs;
  vec3 ramp(float v){ vec3 slow = vec3(.27,.10,.62), mid = vec3(.15,.28,.90), free = vec3(.24,.64,.95), fast = vec3(.98,.60,.12), top = vec3(.86,.14,.10);
    return v < 6. ? mix(slow, mid, v / 6.) : v < 10. ? mix(mid, free, (v - 6.) / 4.) : v < 12. ? mix(free, fast, (v - 10.) / 2.) : mix(fast, top, min((v - 12.) / 3., 1.)); }
  void main(){ float f = fract((now - T) / 16. + P), puff = mix(1., .22 + .78 * smoothstep(1., .55, f) * smoothstep(0., .04, f), puffs);
    float a = A * puff * smoothstep(1., .5, abs(E)) * smoothstep(0., 3., T); o = vec4(ramp(V) * a, a); }`;

  const program = (vs, fs) => {
    const p = gl.createProgram();
    for (const [t, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(p, s); }
    gl.linkProgram(p);
    return { p, u: new Proxy({}, { get: (c, k) => (k in c ? c[k] : (c[k] = gl.getUniformLocation(p, k))) }) };
  };
  const load = async (url) => {
    const r = await fetch(url); if (!r.ok) throw new Error(r.status);
    const b = await r.arrayBuffer(), n = new DataView(b).getUint32(0, true);
    return [JSON.parse(new TextDecoder().decode(new Uint8Array(b, 4, n))), b, 4 + n];
  };
  const vao = (b, at, attrs, index) => {
    const a = gl.createVertexArray(); gl.bindVertexArray(a);
    for (const [loc, [o, n], type, size, stride, norm] of attrs) {
      const bytes = { [gl.SHORT]: 2, [gl.UNSIGNED_SHORT]: 2, [gl.BYTE]: 1 }[type];
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Uint8Array(b, at + o, n * bytes), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, type, norm || false, stride || 0, 0);
    }
    if (index) { gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint8Array(b, at + index[0], index[1] * 2), gl.STATIC_DRAW); }
    return a;
  };

  // ---- five plumb lines as real pendulums. Each bob keeps its own momentum in the room while the point it hangs from
  // is carried round with the groma, so lag, swinging outwards and the way they drift out of step need no special cases.
  // Gravity is set so that they swing about once in 1.3 s, like a tool a few times bigger than this 184 mm model.
  const plumb = () => {
    const G = 3200, AIR = .28, AXIS = [-22, 0], CLEAR = 15, R2 = 13;                    // CLEAR: staff and bob touch; R2: two bobs touch
    const bobs = [[1, 1], [-1, 1], [1, -1], [-1, -1], [0, 0]].map(([x, y], i) => ({ x: 22 + 45.25 * x, y: 45.25 * y, z: i === 4 ? 152 : 168, L: i === 4 ? 121 : 137, p: [0, 0, 0], v: [0, 0, 0] }));
    const turn = (x, y, a) => [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)];
    const rest = (a) => { for (const b of bobs) { b.p = [...turn(b.x, b.y, a), b.z - b.L]; b.v = [0, 0, 0]; } };
    // let go of each one slightly off centre, the way a hand would
    const release = () => bobs.forEach((b, i) => { const w = 1.3 + i * 2.4, k = 26 + 9 * ((i * 3) % 5); b.v[0] += k * Math.cos(w); b.v[1] += k * Math.sin(w); });
    // The wind blows along the groma's x axis. A real 10 m/s would push a small aluminium weight with a fifth of its own
    // weight and lean it 12 degrees; here the push is four times that, as at 20 m/s, so that the wind clearly holds them.
    const PUSH = .84;
    let clock = 0;
    const step = (h, a, wind = 0) => {
      clock += h;
      const [wx, wy] = [Math.cos(a), Math.sin(a)];
      bobs.forEach((b, i) => {
        if (!wind) return;
        const late = clock - b.x * .004, swell = .13 * Math.sin(late * 1.7) + .08 * Math.sin(late * 2.9 + 1), own = .07 * Math.sin(clock * (4.1 + .23 * i) + i * 2);
        const along = G * PUSH * wind * (1 + swell + own), across = G * PUSH * wind * (.09 * Math.sin(clock * (4.6 + .19 * i) + i * 1.3) + .05 * Math.sin(late * 2.1 + 2));
        const slow = Math.exp(-2.6 * wind * h);                                      // moving air also calms a swing
        b.v[0] = b.v[0] * slow + (wx * along - wy * across) * h; b.v[1] = b.v[1] * slow + (wy * along + wx * across) * h;
      });
      for (const b of bobs) {
        if (b.to) {                        // in someone's hand: follow it closely, and keep the speed for when it is let go
          const [x, y] = turn(b.x, b.y, a), c = [x, y, b.z], k = 1 - Math.exp(-28 * h), was = b.p;
          const d = was.map((q, i) => q + (c[i] + b.to[i] * b.L - q) * k - c[i]), l = b.L / Math.hypot(...d);
          b.p = d.map((q, i) => c[i] + q * l); b.v = b.p.map((q, i) => Math.max(-900, Math.min(900, (q - was[i]) / h))); continue;
        }
        const [x, y] = turn(b.x, b.y, a), old = [...b.p], air = Math.exp(-AIR * h);
        b.v[2] -= G * h;
        for (let i = 0; i < 3; i++) { b.v[i] *= air; b.p[i] += b.v[i] * h; }
        const d = [b.p[0] - x, b.p[1] - y, b.p[2] - b.z], k = b.L / Math.hypot(...d);      // the line keeps its length
        b.p = [x + d[0] * k, y + d[1] * k, b.z + d[2] * k];
        for (let i = 0; i < 3; i++) b.v[i] = (b.p[i] - old[i]) / h;
      }
      const [sx, sy] = turn(...AXIS, a);
      const hit = (n, gap, one, two) => {
        for (let i = 0; i < n.length; i++) { one.p[i] += n[i] * gap * (two ? .5 : 1); if (two) two.p[i] -= n[i] * gap * .5; }
        const v = n.reduce((t, c, i) => t + c * (one.v[i] - (two ? two.v[i] : 0)), 0);
        if (v < 0) for (let i = 0; i < n.length; i++) { const j = n[i] * v * 1.4; one.v[i] -= j * (two ? .5 : 1); if (two) two.v[i] += j * .5; }
      };
      for (const b of bobs) { const x = b.p[0] - sx, y = b.p[1] - sy, r = Math.hypot(x, y) || 1; if (r < CLEAR) hit([x / r, y / r], CLEAR - r, b); }
      for (let i = 0; i < 5; i++) for (let j = i + 1; j < 5; j++) {
        const n = bobs[i].p.map((c, k) => c - bobs[j].p[k]), r = Math.hypot(...n) || 1; if (r < R2) hit(n.map((c) => c / r), R2 - r, bobs[i], bobs[j]);
      }
    };
    // paused: everything turns with the groma as one piece
    const carry = (da) => { for (const b of bobs) for (const k of ['p', 'v']) { const [x, y] = turn(b[k][0], b[k][1], da); b[k][0] = x; b[k][1] = y; } };
    // still picture (reduced motion): the steady lean, no gusts
    const lean = () => bobs.flatMap(() => [Math.sin(Math.atan(PUSH)), 0, -Math.cos(Math.atan(PUSH))]);
    // which way each line points, seen from the groma; apart: 1 = taken off the cross, hanging straight
    const lines = (a, apart) => bobs.flatMap((b) => {
      const [x, y] = turn(b.x, b.y, a), [u, v] = turn(b.p[0] - x, b.p[1] - y, -a), k = (1 - apart) / b.L, X = u * k, Y = v * k;
      return [X, Y, -Math.sqrt(Math.max(.04, 1 - X * X - Y * Y))];
    });
    // Pick a weight up: `to` is the way its line should point, in the room (x to the viewer's right, z up); null lets go.
    const hold = (i, to) => { bobs[i].to = to; };
    const put = (i, a) => { const b = bobs[i], [x, y] = turn(b.x, b.y, a); b.p = [x + b.to[0] * b.L, y + b.to[1] * b.L, b.z + b.to[2] * b.L]; b.v = [0, 0, 0]; };
    const push = (i, v, a) => { const [x, y] = turn(Math.cos(a), -Math.sin(a), a); bobs[i].v[0] += v * x; bobs[i].v[1] += v * y; };      // a nudge to the viewer's right
    const root = (i) => [bobs[i].x, bobs[i].y, bobs[i].z], long = (i) => bobs[i].L;
    const quiet = (a) => bobs.every((b) => { if (b.to) return false; const [x, y] = turn(b.x, b.y, a); return Math.hypot(b.p[0] - x, b.p[1] - y) < .12 && Math.hypot(...b.v) < .6; });
    return { rest, release, step, carry, lean, lines, quiet, hold, put, push, root, long };
  };

  const start = async () => {
    const main = program(VS, FS), ground = program(VS, GS);
    const [meta, buf, at] = await load('part.bin?v=3');
    const S = gl.SHORT, B = gl.BYTE;
    const mesh = (m) => ({ name: m.name, count: m.i[1], lines: m.e[1] / 3,
      face: vao(buf, at, [[0, m.p, S, 3], [1, m.n, B, 3, 4, true], [2, m.fp || m.p, S, 3]], m.i),
      edge: vao(buf, at, [[0, m.e, S, 3], [2, m.fe || m.e, S, 3]]) });
    const all = meta.map(mesh), steps = all;
    const quad = gl.createVertexArray(); gl.bindVertexArray(quad); gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    const G = 250 * 100;
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-G, -G, 0, G, -G, 0, -G, G, 0, G, G, 0]), gl.STATIC_DRAW);
    for (const loc of [0, 2]) { gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 3, gl.FLOAT, false, 0, 0); }
    let stress = null;
    const loadStress = async () => {
      if (stress) return;
      stress = {};
      try {
        const [m, b, o] = await load('stress.bin?v=3'), U = gl.UNSIGNED_SHORT, of = (T, [at, n]) => new T(b, o + at, n);
        stress = { count: m.i[1], p: of(Int16Array, m.p), v: of(Uint16Array, m.v), r: of(Int16Array, m.r), u: [m.ux, m.uy, m.uz].map((k) => of(Int16Array, k)),
          face: vao(b, o, [[0, m.p, S, 3], [1, m.n, B, 3, 4, true], [2, m.p, S, 3], [3, m.ux, S, 3], [4, m.v, U, 3], [5, m.uy, S, 3], [6, m.uz, S, 3], [7, m.r, S, 3, 0, true]], m.i) };
        aimLoad(); say();
      } catch { stress = null; }
      wake();
    };

    let wind = null;
    const loadWind = async () => {
      if (wind) return;
      wind = {};
      try {
        const [m, b, o] = await load('flow.bin?v=1'), prog = program(WS, AS), a = gl.createVertexArray(); gl.bindVertexArray(a);
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Uint8Array(b, o, m.n * 12), gl.STATIC_DRAW);
        for (const [loc, size, type, at] of [[0, 3, S, 0], [1, 1, gl.UNSIGNED_SHORT, 6], [2, 4, gl.UNSIGNED_BYTE, 8], [3, 3, S, 12], [4, 1, gl.UNSIGNED_SHORT, 18], [5, 4, gl.UNSIGNED_BYTE, 20]]) {
          gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, type, false, 12, at); gl.vertexAttribDivisor(loc, 1);
        }
        wind = { ...prog, a, count: m.n - 1 };
      } catch { wind = null; }
      wake();
    };

    // ---- state
    let mode = 'model', step = 0, grow = 0, apart = 0, yaw = -.5, pitch = .36, dist = 1, look = [0, 0, 83];
    let aim = yaw, aimPitch = pitch, spin = 0;                // spin: how fast the groma is turning, radians a second
    const hang = plumb(); hang.rest(yaw);
    let touched = false, turned = 0, playing = !still, hold = 0, last = 0, queued = false, seen = true;
    const goal = { apart: 1, height: 168 };
    let height = 8, air = 0, gale = 0, blowing = !still, glide = null;   // smoke height (mm), flow time (ms), and a heading to turn to
    // the stress test, in newtons along x, y, z: what is on the groma now, how fast that changes, where it is heading, and what the panel shows
    let force = [0, 0, 0], rush = [0, 0, 0], want = [0, 0, -300], told = [0, 0, -300], base = [0, 0, -300], pull = null, back = false;
    if (still) { step = 5; grow = 1; }

    const list = $('steps');
    steps.forEach((m, i) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = m.name; b.setAttribute('aria-label', m.name);
      b.addEventListener('click', () => { playing = false; pick(i); }); list.append(b); });
    const mark = () => { [...list.children].forEach((b, i) => { b.classList.toggle('on', i <= step); if (i === step) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current'); });
      $('stepName').textContent = `${step + 1} of ${steps.length}: ${steps[step].name}`; $('prev').disabled = step === 0; $('next').disabled = step === steps.length - 1; };
    const pick = (i) => { step = i; grow = still ? 1 : 0; mark(); wake(); };
    mark();
    for (const [id, d] of [['prev', -1], ['next', 1]]) $(id).addEventListener('click', () => { playing = false; pick(step + d); });

    const modes = ['model', 'assemble', 'test', 'air'];
    const ready = () => mode === 'model' && step === 5 && grow === 1;       // all the weights are there to pick up
    let caption = '';
    const hint = () => {
      const t = ready() ? 'Pick up a weight, or drag beside it to turn.' : { test: 'Pull the weight, or drag beside it to turn.', air: 'Wind blowing past the groma. Colour shows its speed.' }[mode] || 'A groma, the Roman surveying tool. Drag to turn it.';
      if (t !== caption) $('hint').textContent = caption = t;
    };
    // The first time the weights are there, the front one swings a little further with a ring round it, to show that it can be picked up.
    let cue = still ? Infinity : 2.6, front = -1;
    const swing = () => { playing = false; cue = 0; if (!ready()) pick(5), grow = 1; for (let i = 0; i < 5; i++) hang.push(i, 430 + 35 * ((i * 3) % 5), yaw); wake(); };
    $('swing').hidden = still; $('swing').addEventListener('click', swing);
    const setMode = (m, focus) => {
      $('hint').classList.remove('off'); setDown(); mode = m; playing = false; glide = null; over = -1; pull = null; back = false; canvas.style.cursor = '';
      for (const x of modes) { const on = x === m; $('m-' + x).setAttribute('aria-selected', on); $('m-' + x).tabIndex = on ? 0 : -1; $('v-' + x).hidden = !on; }
      if (focus) $('m-' + m).focus();
      if (m === 'model') pick(5), grow = 1;
      if (m === 'assemble') { apart = still ? goal.apart : 0; }
      if (m === 'test') { apart = 0; rush = [0, 0, 0]; weigh(); force = still ? [...want] : [0, 0, 0]; bob.p = null; loadStress(); }
      if (m === 'air') {         // turn so that the wind blows across the view
        height = still ? goal.height : 8; loadWind();
        const to = -.42 + Math.round((yaw + .42) / (2 * Math.PI)) * 2 * Math.PI; if (still) aim = to; else glide = to;
      }
      wake();
    };
    modes.forEach((m, i) => {
      $('m-' + m).addEventListener('click', () => setMode(m));
      $('m-' + m).addEventListener('keydown', (e) => { const d = { ArrowRight: 1, ArrowLeft: 3 }[e.key]; if (d) setMode(modes[(i + d) % 4], true); });
    });
    $('explode').addEventListener('input', (e) => { goal.apart = e.target.value / 100; wake(); });
    const smoke = () => { goal.height = +$('smoke').value; $('smokeOut').textContent = goal.height + ' mm'; };
    $('smoke').addEventListener('input', () => { smoke(); wake(); }); smoke();
    $('blow').hidden = still;        // reduced motion: nothing moves, so nothing to pause
    const blow = () => { $('blow').textContent = blowing ? 'Pause' : 'Play'; };
    $('blow').addEventListener('click', () => { blowing = !blowing; blow(); wake(); }); blow();
    // Highest stress anywhere on the groma for a force, in MPa. The simulation is linear, so the three solved pulls (400 N each) cover every direction.
    const size3 = (f) => Math.hypot(...f);
    const peak = (f) => {
      if (!stress?.count) return 0;
      const { v, r } = stress, [x, y, z] = f.map((c) => c / 40000), k = 2 / 32767; let top = 0;
      for (let i = 0; i < v.length; i += 3) {
        const a = v[i] * x, b = v[i + 1] * y, c = v[i + 2] * z, q = a * a + b * b + c * c + k * (a * b * r[i] + a * c * r[i + 1] + b * c * r[i + 2]);
        if (q > top) top = q;
      }
      return Math.sqrt(top);
    };
    const HOT = 244;                       // the end of the colour scale; the aluminium itself gives way at 276 MPa
    const say = () => {
      const p = peak(told);
      $('loadOut').textContent = $('load').value + ' N';
      $('yours').textContent = Math.round(size3(told.map((c, k) => c - base[k]))) + ' N';
      $('stress').textContent = p.toFixed(1) + ' MPa';
      $('fos').textContent = p > .5 ? (276 / p).toFixed(1) : 'no load';
    };
    // The slider's force acts one way: down like a weight, up, or sideways as seen when that was chosen. It stops at 150 MPa,
    // so that there is always room to pull by hand on top of it.
    let way = [0, 0, -1], side = 'down'; const kept = { down: 300, side: 100, up: 300 };
    const weigh = () => { base = way.map((c) => c * $('load').value); want = [...base]; told = [...want]; };
    const aimLoad = () => {
      way = side === 'side' ? [Math.cos(yaw), -Math.sin(yaw), 0] : [0, 0, side === 'up' ? 1 : -1];
      if (stress?.count) $('load').max = Math.min(500, Math.floor(150 / peak(way.map((c) => c * 100)) * 10) * 10);
      $('load').value = kept[side]; $('loadName').textContent = side === 'down' ? 'Weight' : 'Force'; $('load').setAttribute('aria-label', side === 'down' ? 'Weight on the cross' : 'Force on the cross');
      weigh();
    };
    $('way').addEventListener('change', () => { side = $('way').value; pull = null; back = false; aimLoad(); say(); wake(); });
    $('load').addEventListener('input', () => { kept[side] = +$('load').value; pull = null; back = false; weigh(); say(); wake(); });

    // ---- pulling on the cross
    const HUB = [22, 0, 176], ENDS = [[1, 1], [-1, 1], [1, -1], [-1, -1]].map(([x, y]) => [22 + 45.25 * x, 45.25 * y, 176]);
    const nearest = (p) => { let best = 0, d = 1e9; const q = stress.p; for (let i = 0; i < q.length; i += 3) { const e = Math.hypot(q[i] / 100 - p[0], q[i + 1] / 100 - p[1], q[i + 2] / 100 - p[2]); if (e < d) d = e, best = i; } return best; };
    const bent = (p, i, f) => p.map((c, k) => c + 5 * stress.u.reduce((t, u, a) => t + u[i + k] * f[a], 0) / 2500 / 400);      // drawn 5 times larger
    const spot = (p) => { const [x, y] = where(p); return [x * canvas.clientWidth, y * canvas.clientHeight]; };
    const pos = (e) => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
    // One weight stays on the groma in the stress test, on a line from the middle of the cross: it is what you pull.
    // It has the same gravity as the five in Model. In the hand its line stretches to the pointer.
    const FROM = [22, 0, 152], LINE = 95, bob = { p: null, v: [0, 0, 0], L: LINE, tip: null };      // p, v and tip are in the room, like the plumb lines
    const spin3 = ([x, y, z], a) => [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a), z];
    const eyelet = () => { const b = bent(HUB, nearest(HUB), force); return FROM.map((c, k) => c + b[k] - HUB[k]); };        // where the line is tied, on the bent groma
    const bobSpot = () => spot(spin3(bob.p, -yaw));
    // the point facing the viewer, straight across from c, that is seen at a place on the canvas
    const across = (c, [x, y]) => {
      const right = [Math.cos(yaw), -Math.sin(yaw), 0]; let q = [...c];
      for (let n = 0; n < 4; n++) {
        const o = spot(q), u = spot(q.map((v, k) => v + right[k])), w = spot([q[0], q[1], q[2] + 1]), a = [u[0] - o[0], u[1] - o[1]], b = [w[0] - o[0], w[1] - o[1]], dx = x - o[0], dy = y - o[1], det = a[0] * b[1] - a[1] * b[0];
        const s = (dx * b[1] - dy * b[0]) / det, t = (a[0] * dy - a[1] * dx) / det; q = q.map((v, k) => v + s * right[k] + (k === 2 ? t : 0));
      }
      return q;
    };
    const sway = (dt) => {                 // true while it moves
      const tip = spin3(eyelet(), yaw), was = bob.tip || tip; bob.tip = tip;
      if (!bob.p) { bob.L = LINE; bob.p = [tip[0], tip[1], tip[2] - LINE]; bob.v = still ? [0, 0, 0] : [190, 40, 0]; }      // it swings once when the tab opens
      if (pull?.bob) {
        const c = eyelet(), q = spin3(across(c, pull.at), yaw), d = q.map((v, k) => v - tip[k]), side = Math.hypot(d[0], d[1]) || 1e-6;
        // the line is always tight: lifted, the weight swings up round the cross, and pulled away it stretches the line
        const t = Math.min(1.35, Math.atan2(side, Math.max(-d[2], 1))), L = Math.max(LINE, Math.hypot(side, Math.max(-d[2], 0)));
        const to = [tip[0] + d[0] / side * Math.sin(t) * L, tip[1] + d[1] / side * Math.sin(t) * L, Math.max(17, tip[2] - Math.cos(t) * L)], k = still ? 1 : 1 - Math.exp(-28 * dt), old = bob.p;
        bob.p = old.map((v, i) => v + (to[i] - v) * k); bob.v = bob.p.map((v, i) => still ? 0 : Math.max(-900, Math.min(900, (v - old[i]) / dt)));
        bob.L = Math.hypot(...bob.p.map((v, i) => v - tip[i])); return size3(to.map((v, i) => v - bob.p[i])) > .1;
      }
      if (still) { bob.p = [tip[0], tip[1], tip[2] - LINE]; bob.L = LINE; return false; }
      const n = Math.max(1, Math.round(dt * 480)), h = dt / n, [sx, sy] = spin3([-22, 0, 0], yaw);
      for (let i = 1; i <= n; i++) {
        const c = tip.map((v, k) => was[k] + (v - was[k]) * i / n), old = bob.p, air = Math.exp(-.9 * h);
        bob.L = LINE + (bob.L - LINE) * Math.exp(-14 * h); bob.v[2] -= 3200 * h;
        const d = bob.p.map((v, k) => v + bob.v[k] * air * h - c[k]), l = bob.L / Math.hypot(...d); let q = d.map((v, k) => c[k] + v * l);
        const x = q[0] - sx, y = q[1] - sy, r = Math.hypot(x, y) || 1, hit = r < 15; if (hit) q = [sx + x / r * 15, sy + y / r * 15, q[2]];
        bob.v = q.map((v, k) => Math.max(-900, Math.min(900, (v - old[k]) / h))); bob.p = q;
        if (hit) { const w = (bob.v[0] * x + bob.v[1] * y) / r; if (w < 0) { bob.v[0] -= 1.4 * w * x / r; bob.v[1] -= 1.4 * w * y / r; } }
      }
      return Math.hypot(bob.p[0] - tip[0], bob.p[1] - tip[1]) > .12 || size3(bob.v) > .6 || Math.abs(bob.L - LINE) > .1;
    };
    const onBob = (e) => { if (mode !== 'test' || !stress?.count || !bob.p) return false; const [x, y] = pos(e), [a, b] = bobSpot(); return Math.hypot(x - a, y - b) < (e.pointerType === 'mouse' ? 22 : 36); };
    const near = (e) => {                  // the point of the cross under the pointer, if there is one
      if (mode !== 'test' || !stress?.count) return null;
      const [x, y] = pos(e), hub = nearest(HUB), a = spot(bent(HUB, hub, force)); let hit = null, d = e.pointerType === 'mouse' ? 18 : 36;
      for (const q of ENDS) {
        const b = spot(bent(q, nearest(q), force)), l = [b[0] - a[0], b[1] - a[1]], t = Math.max(0, Math.min(1, ((x - a[0]) * l[0] + (y - a[1]) * l[1]) / (l[0] ** 2 + l[1] ** 2 || 1)));
        const s = Math.hypot(x - a[0] - l[0] * t, y - a[1] - l[1] * t); if (s < d) d = s, hit = HUB.map((c, k) => c + (q[k] - c) * t);
      }
      if (hit) return hit;                 // the bracket and the staff work too: they pull on the middle of the cross
      const rod = [[-22, 0, 164], [-22, 0, 100], [-22, 0, 30]].map((q) => spot(bent(q, nearest(q), force)));
      for (const [f, g] of [[a, rod[0]], [rod[0], rod[1]], [rod[1], rod[2]]]) {
        const l = [g[0] - f[0], g[1] - f[1]], t = Math.max(0, Math.min(1, ((x - f[0]) * l[0] + (y - f[1]) * l[1]) / (l[0] ** 2 + l[1] ** 2 || 1)));
        if (Math.hypot(x - f[0] - l[0] * t, y - f[1] - l[1] * t) < (e.pointerType === 'mouse' ? 16 : 26)) return HUB;
      }
      return null;
    };
    // A pull is like a string from the cross to the pointer: it acts along that line, sideways as you see it or up and
    // down, on top of the weight, and is as strong as it takes to bring the cross that far. Past 150 MPa, or what the slider already causes, it gets harder
    // and harder to add more, so the pull never leaves the colour scale.
    const tug = () => {
      const { p, i, to } = pull, rest = base, o = spot(bent(p, i, rest)), dx = to[0] - o[0], dy = to[1] - o[1], d = Math.hypot(dx, dy) || 1e-6;
      const to3 = [Math.cos(yaw) * dx / d, -Math.sin(yaw) * dx / d, -dy / d], q = spot(bent(p, i, rest.map((v, k) => v + 50 * to3[k])));
      const give = ((q[0] - o[0]) * dx + (q[1] - o[1]) * dy) / d / 50, N = d / Math.max(give, .01) * (pull.bob ? .5 : 1);      // a line gives, so the cross follows the weight only half way; pixels per newton, then newtons
      const mix = (t) => rest.map((v, k) => v + t * N * to3[k]), s = peak(mix(1)), knee = Math.max(150, peak(rest));
      let t = 1;
      if (s > knee) {
        const top = knee + (HOT - knee) * (1 - Math.exp(-(s - knee) / (HOT - knee))); let lo = 0, hi = 1;
        for (let n = 0; n < 9; n++) { t = (lo + hi) / 2; if (peak(mix(t)) > top) hi = t; else lo = t; }
        t = lo;
      }
      want = mix(t); told = [...want]; say(); wake();
    };
    // ---- picking up one weight, in the Model tab
    let lift = null;
    const bobAt = (i) => { const r = hang.root(i), l = hang.lines(yaw, 0), n = hang.long(i); return spot(r.map((c, k) => c + l[3 * i + k] * n)); };
    const bobNear = (e) => {
      if (mode !== 'model' || step !== 5 || grow < 1) return -1;
      const [x, y] = pos(e); let hit = -1, d = e.pointerType === 'mouse' ? 22 : 36;
      for (let i = 0; i < 5; i++) { const [a, b] = bobAt(i), s = Math.hypot(x - a, y - b); if (s < d) d = s, hit = i; }
      return hit;
    };
    const carryTo = (e) => {               // the line stays tight, so the weight goes where the line points at the pointer
      const r = hang.root(lift.i), right = [Math.cos(yaw), -Math.sin(yaw), 0], o = spot(r), u = spot(r.map((c, k) => c + 10 * right[k])), v = spot([r[0], r[1], r[2] - 10]), [x, y] = pos(e);
      const dx = x - lift.by[0] - o[0], dy = y - lift.by[1] - o[1], a = [(u[0] - o[0]) / 10, (u[1] - o[1]) / 10], b = [(v[0] - o[0]) / 10, (v[1] - o[1]) / 10], det = a[0] * b[1] - a[1] * b[0];
      const side = (dx * b[1] - dy * b[0]) / det, down = (a[0] * dy - a[1] * dx) / det, t = Math.max(-1.35, Math.min(1.35, Math.atan2(side, Math.max(down, 1))));
      hang.hold(lift.i, [Math.sin(t), 0, -Math.cos(t)]); if (still) hang.put(lift.i, yaw); wake();
    };
    const setDown = () => { if (!lift) return; hang.hold(lift.i, null); if (still) hang.rest(yaw); lift = null; canvas.style.cursor = ''; wake(); };
    const letGo = () => { if (!pull) return; pull = null; back = true; $('hint').classList.remove('off'); want = [...base]; canvas.style.cursor = ''; wake(); };

    // ---- turning the part
    let drag = null, over = -1;             // over: the weight under the mouse
    canvas.addEventListener('pointerdown', (e) => {
      if (pull || lift || drag) return;     // one finger at a time
      const w = bobNear(e);
      if (w >= 0) {
        const a = bobAt(w), b = pos(e); lift = { i: w, by: [b[0] - a[0], b[1] - a[1]] }; spin = 0; touched = true; cue = 0; aim = yaw; aimPitch = pitch;
        canvas.setPointerCapture(e.pointerId); canvas.style.cursor = 'grabbing'; carryTo(e); return;
      }
      const w2 = onBob(e), p = w2 ? HUB : near(e);
      if (p) {
        const i = nearest(p), a = spot(bent(p, i, force)), b = pos(e), c = w2 && bobSpot();
        pull = { p, i, by: [b[0] - a[0], b[1] - a[1]], to: a, bob: w2, off: w2 && [b[0] - c[0], b[1] - c[1]], at: c, y: a[1] }; back = false; spin = 0; glide = null; touched = true; aim = yaw; aimPitch = pitch;
        $('hint').classList.add('off'); canvas.setPointerCapture(e.pointerId); canvas.style.cursor = 'grabbing'; tug(); return;
      }
      drag = [e.clientX, e.clientY]; touched = true; glide = null; aim = yaw; aimPitch = pitch; canvas.setPointerCapture(e.pointerId);
    });
    // a finger on the groma or on a weight moves that; anywhere else, up and down still scrolls the page
    for (const t of ['touchstart', 'touchmove']) canvas.addEventListener(t, (e) => { if ((pull || lift) && e.cancelable) e.preventDefault(); }, { passive: false });
    canvas.addEventListener('pointermove', (e) => {
      if (pull) { const b = pos(e); pull.to = [b[0] - pull.by[0], b[1] - pull.by[1]];
        if (pull.bob) pull.at = [b[0] - pull.off[0], b[1] - pull.off[1]], pull.to[1] = Math.max(pull.y, pull.to[1]);      // a line can pull but not push
        tug(); return; }
      if (lift) { carryTo(e); return; }
      if (!drag) {
        if (mode === 'model') { const w = bobNear(e); canvas.style.cursor = w >= 0 ? 'grab' : ''; if (w !== over) over = w, wake(); }
        if (mode === 'test') { canvas.style.cursor = onBob(e) || near(e) ? 'grab' : ''; } return; }
      const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; drag = [e.clientX, e.clientY];
      aim += dx * .008; aimPitch = Math.min(1.35, Math.max(.05, aimPitch + dy * .006)); wake();
    });
    const drop = () => { drag = null; letGo(); setDown(); };
    canvas.addEventListener('pointerup', drop); canvas.addEventListener('pointercancel', drop);

    canvas.addEventListener('keydown', (e) => {
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (!d || e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      if (!touched) { touched = true; aim = yaw; aimPitch = pitch; }
      glide = null;
      if (still) aim += d[0] * .2; else spin += d[0] * .5;
      aimPitch = Math.min(1.35, Math.max(.05, aimPitch + d[1] * .12)); wake();
    });

    // ---- drawing
    const mul = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; };
    const low = () => canvas.clientHeight < 520;     // on a phone the load panel covers more of the view
    const camera = (w, h) => {
      const cp = Math.cos(pitch), f = 1 / Math.tan(.2), wide = w / h;
      const far = (775 + (mode === 'assemble' ? 270 * apart : mode === 'test' ? (low() ? 270 : 110) : mode === 'air' ? (low() ? 250 : 130) : mode === 'model' && canvas.clientHeight < 640 ? 100 : 0)) * Math.max(1, .74 / wide) * dist;
      const e = [look[0] + far * cp * Math.sin(-yaw), look[1] - far * cp * Math.cos(yaw), look[2] + far * Math.sin(pitch)];
      const z = [e[0] - look[0], e[1] - look[1], e[2] - look[2]].map((v) => v / far);
      const xl = Math.hypot(z[1], z[0]), x = [-z[1] / xl, z[0] / xl, 0], y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
      const dot = (a) => -(a[0] * e[0] + a[1] * e[1] + a[2] * e[2]);
      const V = [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, dot(x), dot(y), dot(z), 1];
      const n = 50, F = 2500, P = [f / wide, 0, 0, 0, 0, f, 0, 0, 0, 0, (F + n) / (n - F), -1, 0, 0, 2 * F * n / (n - F), 0];
      return [mul(P, V), e];
    };
    const draw = () => {
      const solo = mode === 'test' && stress?.count && bob.p, tie = solo && eyelet(), line = solo && spin3(bob.p, -yaw).map((v, k) => v - tie[k]);
      const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
      if (!w || !h) return;
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      const [vp, eye] = camera(w, h);
      gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);
      gl.useProgram(ground.p); gl.uniformMatrix4fv(ground.u.vp, false, vp); gl.uniform1f(ground.u.grow, 1);
      gl.uniform3f(ground.u.off, 0, 0, -.2); gl.uniform1f(ground.u.alpha, step === 0 && mode === 'model' ? Math.min(1, grow * 1.4) : 1);
      const dirs = still && mode === 'air' ? hang.lean() : hang.lines(yaw, mode === 'assemble' ? apart : 0); if (solo) dirs.splice(12, 3, (tie[0] + line[0] - 22) / 121, (tie[1] + line[1]) / 121, -1);
      gl.uniform1f(ground.u.only, solo ? 1 : 0); gl.uniform3fv(ground.u.hang, dirs); gl.uniform1f(ground.u.hung, 0); gl.uniform1f(ground.u.dots, mode === 'test' ? (solo ? 1 : 0) : mode === 'air' ? 1 : mode === 'assemble' ? 1 - .6 * apart : step === 5 ? grow : 0);
      gl.bindVertexArray(quad); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.enable(gl.DEPTH_TEST); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1);
      const u = main.u;
      gl.useProgram(main.p); gl.uniformMatrix4fv(u.vp, false, vp); gl.uniform3fv(u.eye, eye); gl.uniform3fv(u.hang, dirs); gl.uniform1f(u.alpha, 1);
      const put = (m, k, lift = 0, pale, off) => {
        const [col, up] = PARTS[m.name], hangs = m.name === 'Lines' || m.name === 'Bobs';
        gl.uniform3f(u.off, ...(off || [0, 0, up * lift])); gl.uniform1f(u.hung, hangs ? 1 : 0); gl.uniform1f(u.grow, k); gl.uniform1f(u.heat, -1); gl.uniform1f(u.line, 0); gl.uniform3fv(u.col, pale && m.name !== 'Lines' ? [.84, .87, .91] : col);
        gl.bindVertexArray(m.face); gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
        gl.uniform1f(u.line, 1); gl.uniform3f(u.col, .03, .08, .2); gl.uniform1f(u.alpha, .75);
        gl.bindVertexArray(m.edge); gl.drawArrays(gl.LINES, 0, m.lines); gl.uniform1f(u.alpha, 1);
      };
      if (mode === 'test' && stress?.count) {
        gl.uniform3f(u.off, 0, 0, 0); gl.uniform1f(u.hung, 0); gl.uniform1f(u.grow, 1); gl.uniform1f(u.line, 0);
        gl.uniform3fv(u.force, force.map((c) => c / 400)); gl.uniform1f(u.heat, 1 / HOT);
        gl.bindVertexArray(stress.face); gl.drawElements(gl.TRIANGLES, stress.count, gl.UNSIGNED_SHORT, 0);
        if (solo) {
          const L = size3(line); gl.uniform3f(u.force, 0, 0, 0); gl.uniform1f(u.reach, L); dirs.splice(12, 3, ...line.map((v) => v / L)); gl.uniform3fv(u.hang, dirs);
          for (const m of steps) if (m.name === 'Lines' || m.name === 'Bobs') { gl.uniform1f(u.solo, m.name === 'Lines' ? 1 : 2); put(m, 1, 0, false, tie.map((v, k) => v - FROM[k])); }
          gl.uniform1f(u.solo, 0);
        }
      } else if (mode === 'air') {
        steps.forEach((m) => put(m, 1, 0, true));       // pale, so that the air has the colour
        if (wind?.count) {
          gl.useProgram(wind.p); gl.uniformMatrix4fv(wind.u.vp, false, vp); gl.uniform2f(wind.u.px, 2 * dpr / w, 2 * dpr / h); gl.uniform1f(wind.u.height, height);
          gl.uniform1f(wind.u.now, air); gl.uniform1f(wind.u.puffs, still ? 0 : 1);
          gl.depthMask(false); gl.bindVertexArray(wind.a); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, wind.count); gl.depthMask(true);
        }
      } else if (mode === 'model') steps.slice(0, step + 1).forEach((m, i) => put(m, i < step ? 1 : 1 - (1 - grow) ** 3));
      else steps.forEach((m) => { if (mode === 'assemble' || m.name !== 'Lines' && m.name !== 'Bobs') put(m, 1, apart); });
    };

    const tick = (t) => {
      queued = false;
      const dt = Math.min(.05, (t - last) / 1000 || .016); last = t;
      let busy = false;
      const ease = (a, b, eps) => { if (Math.abs(b - a) < eps) return b; busy = true; return still ? b : a + (b - a) * (1 - Math.exp(-dt * 6)); };
      if (mode === 'model' && grow < 1) { grow = Math.min(1, grow + dt / .85); busy = true; hold = 0; if (grow === 1 && step === 5) hang.release(); }
      else if (playing) { busy = true; hold += dt; if (hold > .35) { if (step < 5) pick(step + 1); else playing = false; } }
      if (mode === 'assemble') apart = ease(apart, goal.apart, .002);
      if (mode === 'test' && stress?.count) {        // the staff is a spring: it dips past the new load, then settles
        const n = Math.ceil(dt / .003), h = dt / n, [K, C] = pull ? [1600, 76] : [260, 7.5];       // firmly in hand, or free to swing back
        if (still) force = [...want];
        else for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) { rush[c] += ((want[c] - force[c]) * K - rush[c] * C) * h; force[c] += rush[c] * h; }
        if (size3(want.map((c, k) => c - force[k])) < .6 && size3(rush) < 6) force = [...want], rush = [0, 0, 0]; else busy = true;
        if (back) {                        // the panel goes back to the slider's force without the wobble
          told = told.map((c, k) => still ? want[k] : want[k] + (c - want[k]) * Math.exp(-dt * 5)); busy = true;
          if (size3(told.map((c, k) => c - want[k])) < 1) told = [...want], back = false;
          say();
        }
      }
      if (mode === 'air' && wind?.count) {           // 12 ms of wind for every second on screen
        height = still ? goal.height : height + (goal.height - height) * (1 - Math.exp(-dt * 2.6));
        if (Math.abs(height - goal.height) > .1) busy = true;
        if (blowing) { air += dt * 12; busy = true; }
      }
      const to = [0, 0, mode === 'assemble' ? 88 + 42 * apart : mode === 'test' ? (low() ? 58 : 76) : mode === 'air' ? (low() ? 74 : 78) : 83];
      look = look.map((v, i) => ease(v, to[i], .05));
      if (still) { yaw = aim; pitch = aimPitch; }
      else {
        const idle = !touched && mode === 'model' && turned < 5.9 ? .2 : 0;       // one slow turn, unless someone takes over
        pitch = drag || touched ? ease(pitch, aimPitch, .0005) : pitch;
        // The groma has weight: it is pulled along by the pointer, and coasts to a stop when let go.
        const n = Math.max(1, Math.round(dt * 480)), h = dt / n, frozen = mode === 'air' && !blowing;
        // In the wind the weights turn with the groma, so they stay streaming downwind and only a little of the turn shakes them.
        gale = mode === 'air' ? gale + (1 - gale) * (1 - Math.exp(-dt * 1.5)) * !frozen : 0;       // the wind picks up over a second or so
        for (let i = 0; i < n; i++) {
          spin += drag ? ((aim - yaw) * 700 - spin * 53) * h : glide !== null ? ((glide - yaw) * 16 - spin * 8) * h : (idle - spin) * 1.8 * h;
          spin = Math.max(-4.5, Math.min(4.5, spin)); yaw += spin * h; if (!touched) turned += spin * h; if (frozen) hang.carry(spin * h); else { hang.carry(spin * h * .94 * gale); hang.step(h, yaw, gale); }
        }
        if (glide !== null) { busy = true; if (Math.abs(glide - yaw) < .002 && Math.abs(spin) < .01) glide = null; }
        if (Math.abs(spin) > .003 || drag && Math.abs(aim - yaw) > .0005 || !frozen && !hang.quiet(yaw)) busy = true; else spin = 0;
      }
      if (mode === 'test' && stress?.count && sway(dt)) busy = true;
      hint();
      if (ready() && cue > 0) {
        if (front < 0) { front = [0, 1, 2, 3, 4].reduce((a, b) => (bobAt(b)[1] > bobAt(a)[1] ? b : a)); if (!still) hang.push(front, 260, yaw); }
        cue -= dt; busy ||= !still;
      }
      draw();
      const ring = lift ? lift.i : !ready() ? -1 : over >= 0 ? over : cue > 0 ? front : -1; $('halo').toggleAttribute('hidden', ring < 0);
      if (ring >= 0) { const [x, y] = bobAt(ring); $('haloRing').setAttribute('cx', x.toFixed(1)); $('haloRing').setAttribute('cy', y.toFixed(1)); }
      if (busy) wake();
    };
    const wake = () => { if (!queued && seen) { queued = true; requestAnimationFrame(tick); } };
    const size = new ResizeObserver(wake); size.observe(canvas);
    const view = new IntersectionObserver((list) => { seen = list.at(-1).isIntersecting; wake(); }); view.observe(stage);
    wake();
    // where a point of the groma (mm) is on the canvas, 0 to 1 from the top left; for tests
    const where = (p) => { const m = camera(canvas.width, canvas.height)[0], c = [0, 1, 3].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]); return [.5 + c[0] / c[2] / 2, .5 - c[1] / c[2] / 2]; };
    say();
    (window.requestIdleCallback || ((f) => setTimeout(f, 1500)))(() => loadStress());       // ready before anyone tries to pull
    window.partView = { weight: () => bob.p && [...bobSpot(), bob.L, (bob.p[0] - bob.tip[0]) / bob.L], bobs: () => [0, 1, 2, 3, 4].map(bobAt), where, force: () => [force, want, told, peak(told)], cross: () => spot(bent(HUB, nearest(HUB), force)), heading: () => [yaw, pitch], lines: () => hang.lines(yaw, 0), setMode, pick: (i) => { playing = false; pick(i); grow = 1; } };
  };

  const plain = () => {      // no WebGL: a picture instead
    const i = new Image(); i.src = 'app.webp?v=3'; i.alt = 'GromaCAD with a groma open'; i.style.cssText = 'width:100%;border-radius:14px;position:relative';
    stage.style.height = 'auto'; stage.replaceChildren(i);
  };
  if (gl) start().catch(plain); else plain();
}
