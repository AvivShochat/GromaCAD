// The 3D part on the page, in plain WebGL 2. Everything it draws was made in GromaCAD: part.bin has the parts of
// a groma (the Roman surveying tool the app is named after), stress.bin the simulation result of its frame (surface, displacement, stress).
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
  uniform mat4 vp; uniform float grow, bend; uniform vec3 off; uniform vec2 swing; out vec3 N, W; out float S;
  void main(){ vec3 q = mix(f, p, grow) / 100. + off + u * 2e-4 * bend; q.xy += swing * max(0., 179. - p.z / 100.); W = q; N = n; S = s; gl_Position = vp * vec4(q, 1.); }`;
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
  precision highp float; in vec3 N, W; in float S; out vec4 o; uniform float alpha, hung; uniform vec2 swing;
  void main(){ vec2 g = abs(fract(W.xy / 20. - .5) - .5) / fwidth(W.xy / 20.); float r = length(W.xy);
    float a = (1. - min(min(g.x, g.y), 1.)) * .30 * smoothstep(230., 60., r);
    float sh = .42 * smoothstep(62., 24., length(W.xy - vec2(-20., 3.))) * alpha;
    vec2 q = W.xy - vec2(22., 0.) - swing * 165.; float d = length(q);               // and one under each bob
    if (d > 30.) d = length(abs(q) - 45.25);
    sh = max(sh, .5 * smoothstep(9., 1., d) * hung);
    o = vec4(vec3(.30, .42, .62) * a * (1. - sh) + vec3(.05, .09, .18) * sh, a * (1. - sh) + sh); }`;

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

  const start = async () => {
    const main = program(VS, FS), ground = program(VS, GS);
    const [meta, buf, at] = await load('part.bin?v=2');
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

    // ---- state
    let mode = 'model', step = 0, grow = 0, apart = 0, loadN = 0, yaw = -.5, pitch = .36, spin = 0, dist = 1, look = [0, 0, 83], sway = [0, 0], push = [0, 0];
    let touched = false, playing = !still, hold = 0, last = 0, queued = false, seen = true;
    const goal = { apart: 1, load: 600 };
    if (still) { step = 5; grow = 1; }

    const list = $('steps');
    steps.forEach((m, i) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = m.name; b.setAttribute('aria-label', m.name);
      b.addEventListener('click', () => { playing = false; pick(i); }); list.append(b); });
    const mark = () => [...list.children].forEach((b, i) => { b.classList.toggle('on', i <= step); if (i === step) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current'); });
    const pick = (i) => { step = i; grow = still ? 1 : 0; mark(); wake(); };
    mark();

    const modes = ['model', 'assemble', 'test'];
    const setMode = (m, focus) => {
      mode = m; playing = false;
      for (const x of modes) { const on = x === m; $('m-' + x).setAttribute('aria-selected', on); $('m-' + x).tabIndex = on ? 0 : -1; $('v-' + x).hidden = !on; }
      if (focus) $('m-' + m).focus();
      if (m === 'model') pick(5), grow = 1;
      if (m === 'assemble') { apart = still ? goal.apart : 0; }
      if (m === 'test') { apart = 0; loadN = still ? goal.load : 0; loadStress(); }
      wake();
    };
    modes.forEach((m, i) => {
      $('m-' + m).addEventListener('click', () => setMode(m));
      $('m-' + m).addEventListener('keydown', (e) => { const d = { ArrowRight: 1, ArrowLeft: 2 }[e.key]; if (d) setMode(modes[(i + d) % 3], true); });
    });
    $('explode').addEventListener('input', (e) => { goal.apart = e.target.value / 100; wake(); });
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
    const kick = (v) => { push[0] += v * Math.cos(yaw); push[1] += v * Math.sin(yaw); };
    let drag = null;
    canvas.addEventListener('pointerdown', (e) => { drag = [e.clientX, e.clientY]; touched = true; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; drag = [e.clientX, e.clientY];
      yaw -= dx * .008; spin = -dx * .008; kick(-dx * .006); pitch = Math.min(1.35, Math.max(.05, pitch + dy * .006)); wake();
    });
    const drop = () => { drag = null; };
    canvas.addEventListener('pointerup', drop); canvas.addEventListener('pointercancel', drop);

    // ---- drawing
    const mul = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; };
    const low = () => canvas.clientHeight < 520;     // on a phone the load panel covers more of the view
    const camera = (w, h) => {
      const cp = Math.cos(pitch), f = 1 / Math.tan(.2), wide = w / h;
      const far = (775 + (mode === 'assemble' ? 270 * apart : mode === 'test' && low() ? 160 : 0)) * Math.max(1, .74 / wide) * dist;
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
      gl.uniform2fv(ground.u.swing, sway); gl.uniform1f(ground.u.hung, mode === 'test' ? 0 : mode === 'assemble' ? 1 - .6 * apart : step === 5 ? grow : 0);
      gl.bindVertexArray(quad); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.enable(gl.DEPTH_TEST); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1);
      const u = main.u;
      gl.useProgram(main.p); gl.uniformMatrix4fv(u.vp, false, vp); gl.uniform3fv(u.eye, eye); gl.uniform1f(u.alpha, 1);
      const put = (m, k, lift = 0) => {
        const [col, up] = PARTS[m.name], hangs = m.name === 'Lines' || m.name === 'Bobs';
        gl.uniform3f(u.off, 0, 0, up * lift); gl.uniform2f(u.swing, ...(hangs ? sway : [0, 0])); gl.uniform1f(u.grow, k); gl.uniform1f(u.bend, 0); gl.uniform1f(u.heat, -1); gl.uniform1f(u.line, 0); gl.uniform3fv(u.col, col);
        gl.bindVertexArray(m.face); gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
        gl.uniform1f(u.line, 1); gl.uniform3f(u.col, .03, .08, .2); gl.uniform1f(u.alpha, .75);
        gl.bindVertexArray(m.edge); gl.drawArrays(gl.LINES, 0, m.lines); gl.uniform1f(u.alpha, 1);
      };
      if (mode === 'test' && stress?.count) {
        gl.uniform3f(u.off, 0, 0, 0); gl.uniform2f(u.swing, 0, 0); gl.uniform1f(u.grow, 1); gl.uniform1f(u.line, 0);
        gl.uniform1f(u.bend, 3 * loadN / 400); gl.uniform1f(u.heat, loadN / 400 / 243.65);
        gl.bindVertexArray(stress.face); gl.drawElements(gl.TRIANGLES, stress.count, gl.UNSIGNED_SHORT, 0);
      } else if (mode === 'model') steps.slice(0, step + 1).forEach((m, i) => put(m, i < step ? 1 : 1 - (1 - grow) ** 3));
      else steps.forEach((m) => { if (mode === 'assemble' || m.name !== 'Lines' && m.name !== 'Bobs') put(m, 1, apart); });
    };

    const tick = (t) => {
      queued = false;
      const dt = Math.min(.05, (t - last) / 1000 || .016); last = t;
      let busy = false;
      const ease = (a, b, eps) => { if (Math.abs(b - a) < eps) return b; busy = true; return still ? b : a + (b - a) * (1 - Math.exp(-dt * 6)); };
      if (mode === 'model' && grow < 1) { grow = Math.min(1, grow + dt / .85); busy = true; hold = 0; if (grow === 1 && step === 5) kick(.28); }
      else if (playing) { busy = true; hold += dt; if (hold > .35) { if (step < 5) pick(step + 1); else playing = false; } }
      if (mode === 'assemble') apart = ease(apart, goal.apart, .002);
      if (mode === 'test' && stress?.count) loadN = ease(loadN, goal.load, 8);
      const to = [0, 0, mode === 'assemble' ? 88 + 42 * apart : mode === 'test' ? (low() ? 58 : 76) : 83];
      look = look.map((v, i) => ease(v, to[i], .05));
      if (!drag) {
        if (Math.abs(spin) > .0004) { yaw += spin; spin *= Math.exp(-dt * 4); busy = true; }
        else if (!still && !touched && mode === 'model') { yaw += dt * .10; busy = true; }     // a slow turn until someone takes over
      }
      // the plumb lines are pendulums: turning the groma, or hanging the bobs, sets them swinging
      if (!still) {
        for (const i of [0, 1]) { push[i] -= (sway[i] * 30 + push[i] * 1.1) * dt; sway[i] = Math.max(-.12, Math.min(.12, sway[i] + push[i] * dt)); }
        if (Math.hypot(...sway) + Math.hypot(...push) > .002) busy = true; else sway = [0, 0], push = [0, 0];
      }
      draw();
      if (busy) wake();
    };
    const wake = () => { if (!queued && seen) { queued = true; requestAnimationFrame(tick); } };
    const size = new ResizeObserver(wake); size.observe(canvas);
    const view = new IntersectionObserver(([e]) => { seen = e.isIntersecting; wake(); }); view.observe(stage);
    wake();
    window.partView = { setMode, pick: (i) => { playing = false; pick(i); grow = 1; } };
  };

  const plain = () => {      // no WebGL: a picture instead
    const i = new Image(); i.src = 'app.webp?v=2'; i.alt = 'GromaCAD with a groma open'; i.style.cssText = 'width:100%;border-radius:14px;position:relative';
    stage.style.height = 'auto'; stage.replaceChildren(i);
  };
  if (gl) start().catch(plain); else plain();
}
