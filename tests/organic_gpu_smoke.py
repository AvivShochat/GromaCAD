"""The brushes on the graphics card (plugins/organic/ui/claygpu.js) give the same surface as the ones on the processor.
Needs only Chrome, no engine. Without a graphics card Chrome imitates one: slow, but the same answers.

Usage: python tests/organic_gpu_smoke.py            every brush, a tube, two faces, grab with a mirror
       python tests/organic_gpu_smoke.py --speed    on a computer with a graphics card: also how long a frame takes"""
import functools, http.server, os, sys, threading
from playwright.sync_api import sync_playwright

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SPEED = "--speed" in sys.argv
CHROME = next((c for c in (os.environ.get("CHROME"), "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome") if c and os.path.exists(c)), None)


class Files(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Files, directory=ROOT))
threading.Thread(target=server.serve_forever, daemon=True).start()
SETUP = """async (any) => {
  const { Body, Clay, greville } = await import('/plugins/organic/ui/clay.js'), { GpuBrushes } = await import('/plugins/organic/ui/claygpu.js');
  const gpu = await GpuBrushes.start(any);
  if (!gpu) return null;
  const rim = (nu, nv) => Uint8Array.from({ length: nu * nv }, (_, k) => +(k < nv || k >= nu * nv - nv || k % nv === 0 || k % nv === nv - 1));
  const hills = (c) => { for (let k = 0; k < c.p.length; k += 3) if (!c.lock[k / 3]) c.p[k + 2] += 3 * Math.sin(c.p[k] / 9) * Math.cos(c.p[k + 1] / 7); c.update(); return c; };
  const flat = (nu = 83, nv = 51, size = [100, 60]) => hills(new Clay({ grid: [nu, nv], size, lock: rim(nu, nv) }));
  const tube = () => {
    const nu = 64, nv = 35, n = nu * nv, gv = greville(nv), pts = new Float32Array(n * 9), lock = [];
    for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
      const k = i * nv + j, a = i / nu * 2 * Math.PI;
      pts.set([10 * Math.cos(a), 10 * Math.sin(a), gv[j]], k * 3); pts.set([-Math.sin(a), Math.cos(a), 0], (n + k) * 3); pts.set([Math.cos(a), Math.sin(a), 0], (2 * n + k) * 3);
      lock.push(+(j === 0 || j === nv - 1));
    }
    return new Clay({ grid: [nu, nv], wrap: [true, false], size: [62.8, 32], lock, points: pts });
  };
  const beside = () => {                 // a second flat face that goes on where the first one ends
    const c = flat(), n = c.nu * c.nv, pts = new Float32Array(n * 9);
    for (let k = 0; k < n; k++) { pts.set([c.base[k * 3] + 100, c.base[k * 3 + 1], 0], k * 3); pts.set([1, 0, 0], (n + k) * 3); pts.set([0, 0, 1], (2 * n + k) * 3); }
    return [c, new Clay({ grid: [c.nu, c.nv], size: [100, 60], lock: rim(c.nu, c.nv), points: pts })];
  };
  const onProcessor = (b, steps) => {
    for (const s of steps) {
      if (s.dab) b.dab(s.dab, s.p, s.r, s.s, s.sign, s.n);
      else if (s.hold) b.holds = s.hold.map((h) => b.hold(h.p, h.r, h.n));
      else if (s.pull) b.pull(b.holds.map((h, k) => [h, s.pull[k]]));
      else for (const h of b.holds) b.settle(h);
    }
  };
  // the farthest any point is from where the processor puts it, and how far the strokes moved any point
  const off = async (make, frames) => {
    const A = new Body(make()), B = new Body(make());
    for (const f of frames) { onProcessor(A, f); await gpu.run(B.clays, f); }
    const drawn = Math.max(...A.clays.map((c, k) => c.pos.reduce((m, x, i) => Math.max(m, Math.abs(x - B.clays[k].pos[i])), 0)));
    const normals = Math.max(...A.clays.map((c, k) => c.nrm.reduce((m, x, i) => Math.max(m, Math.abs(x - B.clays[k].nrm[i])), 0)));
    await gpu.sync();
    const points = Math.max(...A.clays.map((c, k) => c.p.reduce((m, x, i) => Math.max(m, Math.abs(x - B.clays[k].p[i])), 0)));
    const moved = Math.max(...make().map((c, k) => c.p.reduce((m, x, i) => Math.max(m, Math.abs(x - A.clays[k].p[i])), 0)));
    return { off: Math.max(drawn, points), normals, moved, still: B.clays.map((c) => c.encode().disp === '').every(Boolean) };
  };
  Object.assign(window, { T: { Body, Clay, gpu, flat, tube, beside, off, hills, rim, onProcessor } });
  return (await navigator.gpu.requestAdapter()).info.vendor;
}"""
CASES = """async () => {
  const { flat, tube, beside, off, Clay, rim } = T, out = [], up = [0, 0, 1];
  const line = (dab, sign, extra = {}) => [0, 1, 2].map((f) => [0, 1, 2, 3].map((k) => ({ dab, p: [30 + (f * 4 + k) * 3, 30, 1], r: 12, s: 0.6, sign, n: up, ...extra })));
  for (const b of ['clay', 'inflate', 'smooth', 'flatten', 'crease', 'erase']) out.push([b, await off(() => [flat()], line(b, 1))]);
  out.push(['clay, pushed in', await off(() => [flat()], line('clay', -1))]);
  out.push(['clay, no direction given', await off(() => [flat()], line('clay', 1, { n: null }))]);
  out.push(['over the seam of a tube', await off(() => [tube()], ['clay', 'smooth'].map((dab) => [0, 1, 2].map((k) => ({ dab, p: [10, 0, 12 + k * 2], r: 7, s: 0.6, sign: 1, n: [1, 0, 0] }))))]);
  out.push(['over two faces', await off(beside, ['clay', 'flatten'].map((dab) => [0, 1, 2].map((k) => ({ dab, p: [94 + k * 5, 30, 0], r: 15, s: 0.6, sign: 1, n: up }))))]);
  const hold = [{ hold: [{ p: [30, 30, 0], r: 14, n: up }, { p: [70, 30, 0], r: 14, n: up }] }];
  out.push(['grab, mirrored', await off(() => [flat()], [hold, [{ pull: [[2, 1, 5], [-2, 1, 5]] }], [{ pull: [[3, 1, 9], [-3, 1, 9]] }], [{ settle: true }]])]);
  const still = await off(() => [new Clay({ grid: [83, 51], size: [100, 60], lock: rim(83, 51) })], line('smooth', 1));
  return { out, still: still.still };
}"""
TIMES = """async () => {
  const { Body, Clay, gpu, hills, rim, onProcessor } = T, out = [], med = (a) => a.sort((x, y) => x - y)[a.length >> 1];
  for (const s of [160, 320, 640]) for (const [name, r] of [['small', 10], ['middle', 20], ['big', 50]]) {
    const n = s + 3, row = [s, name];
    for (const card of [false, true]) {
      const b = new Body([hills(new Clay({ grid: [n, n], size: [170, 170], lock: rim(n, n) }))]), t = [];
      await gpu.run(b.clays, [{ dab: 'clay', p: [20, 20, 0], r: 1, s: 0, sign: 1, n: [0, 0, 1] }]);
      for (let k = 0; k < 9; k++) {
        const steps = [0, 1, 2, 3].map((m) => ({ dab: 'clay', p: [60 + (k * 4 + m) * r * 0.05, 85, 3], r, s: 0.5, sign: 1, n: [0, 0, 1] })), a = performance.now();
        if (card) await gpu.run(b.clays, steps); else onProcessor(b, steps);
        t.push(performance.now() - a);
      }
      row.push(med(t));
      if (card) { const a = performance.now(); await gpu.sync(); row.push(performance.now() - a); }
      else { const a = performance.now(); for (let k = 0; k < 40; k++) b.clays[0].hit([20 + k * 3, 85, 100], [0.1, 0.05, -1]); row.push((performance.now() - a) / 40); }
    }
    out.push(row);
  }
  return out;
}"""
fails = 0


def check(name, ok, info=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "   %s" % (info,)))


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--enable-unsafe-webgpu"] + (["--enable-gpu", "--ignore-gpu-blocklist"] if SPEED else ["--use-webgpu-adapter=swiftshader"]))
    pg = b.new_page()
    pg.on("console", lambda m: print("page:", m.text[:500]))
    pg.goto("http://127.0.0.1:%d/README.md" % server.server_port)
    card = pg.evaluate(SETUP, not SPEED)
    check("the brushes start on a graphics card (%s)" % card, card)
    if card:
        r = pg.evaluate(CASES)
        for name, x in r["out"]:
            # letting go of two holds relaxes them together on the card, one after the other on the processor: same where they are apart
            check("%s: the same surface, to %.5f mm of %.1f" % (name, x["off"], x["moved"]), x["off"] < 2e-3 and x["normals"] < 5e-3 and x["moved"] > 0.1, x)
        check("smoothing a flat face leaves it untouched", r["still"])
        check("the card reported no error", not pg.evaluate("T.gpu.lost"), pg.evaluate("T.gpu.error"))
        if SPEED:
            print("ms for a frame of 4 touches, 170 mm face\n%6s %-7s %10s %6s %16s %14s" % ("cells", "brush", "processor", "card", "end of stroke", "under pointer"))
            for s, name, cpu, hit, gpu, sync in pg.evaluate(TIMES):
                print("%6d %-7s %10.1f %6.1f %16.1f %14.2f" % (s, name, cpu, gpu, sync, hit))
    b.close()
print("\n%d failed" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
