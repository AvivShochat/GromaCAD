// The 3D part on the page, in plain WebGL 2. Everything it draws was made in GromaCAD: part.bin has the parts of
// a groma (the Roman surveying tool the app is named after), flow.bin smoke lines through its OpenFOAM result, stress.bin the simulation result of its frame (surface, displacement, stress).
{
  const $ = (id) => document.getElementById(id);
  const canvas = $('gl'), stage = $('stage');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const gl = canvas.getContext('webgl2', { antialias: true, alpha: true, premultipliedAlpha: true });
  const BLUE = [.17, .42, .93], STEEL = [.70, .75, .82], AMBER = [.96, .64, .20], BLACK = [.13, .15, .19];
  // colour of each part, and how far it lifts when the groma is pulled apart (mm)
  const PARTS = { Foot: [BLUE, 0], Staff: [BLUE, 24], Bracket: [STEEL, 50], Cross: [AMBER, 82], Lines: [BLACK, 62], Bobs: [AMBER, 42] };

  const VS = `#version 300 es
  layout(location=0) in vec3 p; layout(location=1) in vec3 n; layout(location=2) in vec3 f; layout(location=3) in vec3 u; layout(location=4) in float s;
  uniform mat4 vp; uniform float grow, bend; uniform vec3 off, hang[5]; uniform float hung; out vec3 N, W; out float S;
  void main(){ vec3 q = mix(f, p, grow) / 100., m = n;
    if (hung > .5) {        // turn each plumb line and its bob about the point it hangs from
      vec2 r = p.xy / 100. - vec2(22., 0.); int i = length(r) < 20. ? 4 : (r.x > 0. ? 0 : 1) + (r.y > 0. ? 0 : 2);
      vec3 at = i == 4 ? vec3(22., 0., 152.) : vec3(vec2(22., 0.) + sign(r) * 45.25, 168.), d = hang[i], w = vec3(d.y, -d.x, 0.), v = q - at;
      if (v.z < 0.) { q = at + v + cross(w, v) + cross(w, cross(w, v)) / (1. - d.z); m = n + cross(w, n) + cross(w, cross(w, n)) / (1. - d.z); }
    }
    q += off + u * 2e-4 * bend; W = q; N = m; S = s; gl_Position = vp * vec4(q, 1.); }`;
  const FS = `#version 300 es
  precision highp float; in vec3 N, W; in float S; out vec4 o; uniform vec3 col, eye; uniform float heat, line, alpha;
  vec3 ramp(float t){ t = clamp(t, 0., 1.) * 5.;
    vec3 c[6] = vec3[6](vec3(.12,.31,.85), vec3(.09,.66,.88), vec3(.18,.76,.42), vec3(.91,.84,.16), vec3(.94,.54,.14), vec3(.87,.17,.12));
    int i = int(min(t, 4.)); return mix(c[i], c[i+1], t - float(i)); }
  void main(){
    if (line > .5) { o = vec4(col * alpha, alpha); return; }
    vec3 n = normalize(N), v = normalize(eye - W); if (dot(n, v) < 0.) n = -n;
    vec3 l = normalize(vec3(-.35, -.55, .9)), l2 = normalize(vec3(.9, -.2, .25));
    vec3 c = heat >= 0. ? ramp(S / 200. * heat) : col;
    float d = max(dot(n, l), 0.), d2 = max(dot(n, l2), 0.), h = .5 + .5 * n.z;
    float spec = pow(max(dot(n, normalize(l + v)), 0.), 38.), rim = pow(1. - max(dot(n, v), 0.), 4.);
    float k = heat >= 0. ? .5 : 1.;
    c = c * (mix(.34, .62, k == 1. ? h * .6 : 1.) + .55 * d + .16 * d2) + vec3(1.) * (spec * .28 + rim * .14) * k;
    o = vec4(c * alpha, alpha); }`;
  // the ground: a soft shadow under the part and a fine grid that fades out
  const GS = `#version 300 es
  precision highp float; in vec3 N, W; in float S; out vec4 o; uniform float alpha, dots; uniform vec3 hang[5];
  void main(){ vec2 g = abs(fract(W.xy / 20. - .5) - .5) / fwidth(W.xy / 20.); float r = length(W.xy);
    float a = (1. - min(min(g.x, g.y), 1.)) * .30 * smoothstep(230., 60., r);
    float sh = .42 * smoothstep(62., 24., length(W.xy - vec2(-20., 3.))) * alpha;
    for (int i = 0; i < 5; i++) {                                                    // and one under each bob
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
    // The wind blows along the groma's x axis. PUSH is wind force over weight for one bob: half the air's density x 10 m/s
    // squared x 200 mm2 x a drag coefficient of 0.7, over the 4.1 g it weighs in aluminium. That leans it about 12 degrees.
    // The gusts on top are made up: a slow swell, and each bob's own flutter, mostly sideways as air peels off it in turns.
    const PUSH = .21;
    let clock = 0;
    const step = (h, a, wind = 0) => {
      clock += h;
      const [wx, wy] = [Math.cos(a), Math.sin(a)];
      bobs.forEach((b, i) => {
        if (!wind) return;
        const late = clock - b.x * .004, swell = .28 * Math.sin(late * 1.7) + .17 * Math.sin(late * 2.9 + 1), own = .16 * Math.sin(clock * (4.1 + .23 * i) + i * 2);
        const along = G * PUSH * wind * (1 + swell + own), across = G * PUSH * wind * (.24 * Math.sin(clock * (4.6 + .19 * i) + i * 1.3) + .12 * Math.sin(late * 2.1 + 2));
        const slow = Math.exp(-.9 * wind * h);                                       // moving air also calms a swing
        b.v[0] = b.v[0] * slow + (wx * along - wy * across) * h; b.v[1] = b.v[1] * slow + (wy * along + wx * across) * h;
      });
      for (const b of bobs) {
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
    const quiet = (a) => bobs.every((b) => { const [x, y] = turn(b.x, b.y, a); return Math.hypot(b.p[0] - x, b.p[1] - y) < .12 && Math.hypot(...b.v) < .6; });
    return { rest, release, step, carry, lean, lines, quiet };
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
        const [m, b, o] = await load('stress.bin?v=2');
        stress = { count: m.i[1], face: vao(b, o, [[0, m.p, S, 3], [1, m.n, B, 3, 4, true], [2, m.p, S, 3], [3, m.u, S, 3], [4, m.s, gl.UNSIGNED_SHORT, 1]], m.i) };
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
    let mode = 'model', step = 0, grow = 0, apart = 0, loadN = 0, yaw = -.5, pitch = .36, dist = 1, look = [0, 0, 83], loadV = 0;
    let aim = yaw, aimPitch = pitch, spin = 0;                // spin: how fast the groma is turning, radians a second
    const hang = plumb(); hang.rest(yaw);
    let touched = false, turned = 0, playing = !still, hold = 0, last = 0, queued = false, seen = true;
    const goal = { apart: 1, load: 600, height: 168 };
    let height = 8, air = 0, gale = 0, blowing = !still, glide = null;   // smoke height (mm), flow time (ms), and a heading to turn to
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
    const setMode = (m, focus) => {
      mode = m; playing = false; glide = null;
      for (const x of modes) { const on = x === m; $('m-' + x).setAttribute('aria-selected', on); $('m-' + x).tabIndex = on ? 0 : -1; $('v-' + x).hidden = !on; }
      if (focus) $('m-' + m).focus();
      if (m === 'model') pick(5), grow = 1;
      if (m === 'assemble') { apart = still ? goal.apart : 0; }
      if (m === 'test') { apart = 0; loadV = 0; loadN = still ? goal.load : 0; loadStress(); }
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
    // a linear simulation: stress and bending are proportional to the load (solved once, at 400 N)
    const say = () => {
      const N = +$('load').value;
      $('loadOut').textContent = N.toLocaleString('en') + ' N';
      $('stress').textContent = (121.825 * N / 400).toFixed(1) + ' MPa';
      $('fos').textContent = N ? (2.266 * 400 / N).toFixed(1) : 'no load';
    };
    $('load').addEventListener('input', (e) => { goal.load = +e.target.value; say(); wake(); });
    say();

    // ---- turning the part
    let drag = null;
    canvas.addEventListener('pointerdown', (e) => { drag = [e.clientX, e.clientY]; touched = true; glide = null; aim = yaw; aimPitch = pitch; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; drag = [e.clientX, e.clientY];
      aim += dx * .008; aimPitch = Math.min(1.35, Math.max(.05, aimPitch + dy * .006)); wake();
    });
    const drop = () => { drag = null; };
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
      const far = (775 + (mode === 'assemble' ? 270 * apart : mode === 'test' && low() ? 160 : mode === 'air' ? (low() ? 190 : 90) : mode === 'model' && canvas.clientHeight < 640 ? 100 : 0)) * Math.max(1, .74 / wide) * dist;
      const e = [look[0] + far * cp * Math.sin(-yaw), look[1] - far * cp * Math.cos(yaw), look[2] + far * Math.sin(pitch)];
      const z = [e[0] - look[0], e[1] - look[1], e[2] - look[2]].map((v) => v / far);
      const xl = Math.hypot(z[1], z[0]), x = [-z[1] / xl, z[0] / xl, 0], y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
      const dot = (a) => -(a[0] * e[0] + a[1] * e[1] + a[2] * e[2]);
      const V = [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, dot(x), dot(y), dot(z), 1];
      const n = 50, F = 2500, P = [f / wide, 0, 0, 0, 0, f, 0, 0, 0, 0, (F + n) / (n - F), -1, 0, 0, 2 * F * n / (n - F), 0];
      return [mul(P, V), e];
    };
    const draw = () => {
      const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
      if (!w || !h) return;
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      const [vp, eye] = camera(w, h);
      gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);
      gl.useProgram(ground.p); gl.uniformMatrix4fv(ground.u.vp, false, vp); gl.uniform1f(ground.u.grow, 1); gl.uniform1f(ground.u.bend, 0);
      gl.uniform3f(ground.u.off, 0, 0, -.2); gl.uniform1f(ground.u.alpha, step === 0 && mode === 'model' ? Math.min(1, grow * 1.4) : 1);
      const dirs = still && mode === 'air' ? hang.lean() : hang.lines(yaw, mode === 'assemble' ? apart : 0); gl.uniform3fv(ground.u.hang, dirs); gl.uniform1f(ground.u.hung, 0); gl.uniform1f(ground.u.dots, mode === 'test' ? 0 : mode === 'air' ? 1 : mode === 'assemble' ? 1 - .6 * apart : step === 5 ? grow : 0);
      gl.bindVertexArray(quad); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.enable(gl.DEPTH_TEST); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1);
      const u = main.u;
      gl.useProgram(main.p); gl.uniformMatrix4fv(u.vp, false, vp); gl.uniform3fv(u.eye, eye); gl.uniform3fv(u.hang, dirs); gl.uniform1f(u.alpha, 1);
      const put = (m, k, lift = 0, pale) => {
        const [col, up] = PARTS[m.name], hangs = m.name === 'Lines' || m.name === 'Bobs';
        gl.uniform3f(u.off, 0, 0, up * lift); gl.uniform1f(u.hung, hangs ? 1 : 0); gl.uniform1f(u.grow, k); gl.uniform1f(u.bend, 0); gl.uniform1f(u.heat, -1); gl.uniform1f(u.line, 0); gl.uniform3fv(u.col, pale && m.name !== 'Lines' ? [.84, .87, .91] : col);
        gl.bindVertexArray(m.face); gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
        gl.uniform1f(u.line, 1); gl.uniform3f(u.col, .03, .08, .2); gl.uniform1f(u.alpha, .75);
        gl.bindVertexArray(m.edge); gl.drawArrays(gl.LINES, 0, m.lines); gl.uniform1f(u.alpha, 1);
      };
      if (mode === 'test' && stress?.count) {
        gl.uniform3f(u.off, 0, 0, 0); gl.uniform1f(u.hung, 0); gl.uniform1f(u.grow, 1); gl.uniform1f(u.line, 0);
        gl.uniform1f(u.bend, 3 * loadN / 400); gl.uniform1f(u.heat, loadN / 400 / 243.65);
        gl.bindVertexArray(stress.face); gl.drawElements(gl.TRIANGLES, stress.count, gl.UNSIGNED_SHORT, 0);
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
        if (still) loadN = goal.load;
        else for (let i = 0; i < 4; i++) { loadV += ((goal.load - loadN) * 260 - loadV * 7.5) * dt / 4; loadN += loadV * dt / 4; }
        if (Math.abs(loadN - goal.load) < 1 && Math.abs(loadV) < 8) loadN = goal.load, loadV = 0; else busy = true;
      }
      if (mode === 'air' && wind?.count) {           // 12 ms of wind for every second on screen
        height = still ? goal.height : height + (goal.height - height) * (1 - Math.exp(-dt * 2.6));
        if (Math.abs(height - goal.height) > .1) busy = true;
        if (blowing) { air += dt * 12; busy = true; }
      }
      const to = [0, 0, mode === 'assemble' ? 88 + 42 * apart : mode === 'test' ? (low() ? 58 : 76) : mode === 'air' ? (low() ? 84 : 78) : 83];
      look = look.map((v, i) => ease(v, to[i], .05));
      if (still) { yaw = aim; pitch = aimPitch; }
      else {
        const idle = !touched && mode === 'model' && turned < 5.9 ? .2 : 0;       // one slow turn, unless someone takes over
        pitch = drag || touched ? ease(pitch, aimPitch, .0005) : pitch;
        // The groma has weight: it is pulled along by the pointer, and coasts to a stop when let go.
        const n = Math.max(1, Math.round(dt * 480)), h = dt / n, frozen = mode === 'air' && !blowing;
        gale = mode === 'air' ? gale + (1 - gale) * (1 - Math.exp(-dt * 1.5)) * !frozen : 0;       // the wind picks up over a second or so
        for (let i = 0; i < n; i++) {
          spin += drag ? ((aim - yaw) * 700 - spin * 53) * h : glide !== null ? ((glide - yaw) * 16 - spin * 8) * h : (idle - spin) * 1.8 * h;
          spin = Math.max(-4.5, Math.min(4.5, spin)); yaw += spin * h; if (!touched) turned += spin * h; if (frozen) hang.carry(spin * h); else hang.step(h, yaw, gale);
        }
        if (glide !== null) { busy = true; if (Math.abs(glide - yaw) < .002 && Math.abs(spin) < .01) glide = null; }
        if (Math.abs(spin) > .003 || drag && Math.abs(aim - yaw) > .0005 || !frozen && !hang.quiet(yaw)) busy = true; else spin = 0;
      }
      draw();
      if (busy) wake();
    };
    const wake = () => { if (!queued && seen) { queued = true; requestAnimationFrame(tick); } };
    const size = new ResizeObserver(wake); size.observe(canvas);
    const view = new IntersectionObserver((list) => { seen = list.at(-1).isIntersecting; wake(); }); view.observe(stage);
    wake();
    // where a point of the groma (mm) is on the canvas, 0 to 1 from the top left; for tests
    const where = (p) => { const m = camera(canvas.width, canvas.height)[0], c = [0, 1, 3].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]); return [.5 + c[0] / c[2] / 2, .5 - c[1] / c[2] / 2]; };
    window.partView = { where, heading: () => [yaw, pitch], lines: () => hang.lines(yaw, 0), setMode, pick: (i) => { playing = false; pick(i); grow = 1; } };
  };

  const plain = () => {      // no WebGL: a picture instead
    const i = new Image(); i.src = 'app.webp?v=3'; i.alt = 'GromaCAD with a groma open'; i.style.cssText = 'width:100%;border-radius:14px;position:relative';
    stage.style.height = 'auto'; stage.replaceChildren(i);
  };
  if (gl) start().catch(plain); else plain();
}
