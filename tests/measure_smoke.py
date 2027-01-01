"""Measure panel: plain clicks (no Shift) build up a selection in a Part Design and in an assembly, and the
panel in the bottom-right corner shows area, radius / diameter, vertex coordinates, min / max / parallel
distance with ΔX ΔY ΔZ, and in an assembly the faces of instances. With the FreeCAD engine it also checks
the exact min distance (POST /api/measure). Needs a server (--mock is enough).
Usage: python tests/measure_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import json, os, re, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Measure smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


# the panel as {label: value text}; sub rows (ΔX ΔY ΔZ) are keyed "<parent> ΔX"
PANEL = """() => { const box = document.getElementById('measure'); if (!box || box.hidden) return null;
  const out = {}; let parent = '';
  for (const r of box.querySelectorAll('.mrow')) {
    const k = r.firstChild.textContent, v = r.lastChild.textContent;
    if (r.classList.contains('msub')) out[parent + ' ' + k] = v; else { parent = k; out[k] = v; }
  }
  return out; }"""

# screen point of a face / edge picked by what it is, so the test does not depend on face order
FIND = """([what, inst]) => { const { vp } = window.groma; let hit = null;
  for (const g of [vp.parts, vp.asm]) g.traverse((o) => {
    const u = o.userData; if (hit || !u?.key || (inst && !String(u.inst || '').startsWith(inst))) return;
    o.updateWorldMatrix(true, false);
    const W = (a) => new o.position.constructor(...a).applyMatrix4(o.matrixWorld);
    if (what.face && u.kind === 'face' && u.n && Math.abs(u.n[2] - 1) < 1e-6) {
      const c = W(u.c); if (Math.abs(c.z - what.face[2]) < 1e-3 && Math.abs(c.x - what.face[0]) < 1 && Math.abs(c.y - what.face[1]) < 1) hit = { o, p: c };
    }
    if (what.circle && u.kind === 'edge' && u.curve === 'circle' && Math.abs(u.r - what.circle) < 1e-3) {
      const p = o.geometry.attributes.position; hit = { o, p: new o.position.constructor(p.getX(0), p.getY(0), p.getZ(0)).applyMatrix4(o.matrixWorld) };
    }
    if (what.point && u.kind === 'edge') {
      const p = o.geometry.attributes.position;
      for (const i of [0, p.count - 1]) { const v = new o.position.constructor(p.getX(i), p.getY(i), p.getZ(i)).applyMatrix4(o.matrixWorld);
        if (v.distanceTo(new o.position.constructor(...what.point)) < 1e-3) {
          hit = { o, p: v }; break; } }
    }
  });
  if (!hit) return null;
  const r = vp.canvas.getBoundingClientRect(), s = vp.project(hit.p);
  return { x: r.left + s.x, y: r.top + s.y, key: hit.o.userData.key }; }"""

with sync_playwright() as p:
    call("create_document", name=DOC)
    call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}])
    call("extrude", sketch="Plate", depth=10)
    call("create_sketch", plane="Top", name="Pin", entities=[{"type": "circle", "cx": 100, "cy": 0, "r": 6}])
    call("extrude", sketch="Pin", depth=20)
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL); pg.wait_for_timeout(2500)
    check("document open", pg.evaluate("groma.app.docName") == DOC)
    engine = pg.evaluate("groma.app.engine")
    print("engine:", engine)
    panel = lambda: pg.evaluate(PANEL)
    sel = lambda: pg.evaluate("groma.app.selection.map((s) => s.sub?.kind || s.kind)")

    def view(name):
        pg.evaluate(f"() => {{ groma.vp.setView('{name}', false); groma.vp.fit?.(); }}"); pg.wait_for_timeout(400)

    def click(what, inst=None, dx=0, dy=0):
        pt = pg.evaluate(FIND, [what, inst])
        if not pt:
            check(f"found {what}", False); return None
        pg.mouse.move(pt["x"] + dx, pt["y"] + dy); pg.wait_for_timeout(60)
        pg.mouse.click(pt["x"] + dx, pt["y"] + dy); pg.wait_for_timeout(350)
        return pt

    def clear():
        pg.evaluate("() => { groma.app.selection = []; groma.app.emit('selection'); }"); pg.wait_for_timeout(150)

    # ---------------------------------------------------------------- Part Design
    view("top")
    click({"face": [0, 0, 10]}, dx=-30)     # the plate's top face, away from its centre text
    m = panel() or {}
    check("one face: area 4000 mm²", m.get("Area", "").startswith("4000"), m)
    click({"face": [100, 0, 20]})              # the pin's top face, no Shift
    check("a plain click adds to the selection", sel() == ["face", "face"], sel())
    m = panel() or {}
    check("two faces: parallel distance 10", m.get("Parallel distance") == "10.000 mm", m)
    check("two faces: min distance with ΔX ΔY ΔZ", all(k in m for k in ("Min distance", "Min distance ΔX", "Min distance ΔY", "Min distance ΔZ")), m)
    check("two faces: max distance", "Max distance" in m, m)
    pg.screenshot(path=os.path.join(OUT, "measure_faces.png"))
    if engine == "freecad":     # plate top (x -40..40, z 10) to pin top (x 94..106, z 20): exact √(54² + 10²)
        pg.wait_for_timeout(2500)
        m = panel() or {}
        check("exact min distance from the engine", m.get("Min distance") == "%.3f mm" % (54 ** 2 + 10 ** 2) ** 0.5, m)
        key = pg.evaluate("""() => { let k = null; groma.vp.parts.traverse((o) => { if (!k && o.userData?.surf === 'cylinder') k = o.userData.key; }); return k; }""")
        if key:
            pg.evaluate("(k) => { const a = groma.app; a.selection = [a.selection[0], { kind: 'face', part: k.split('|')[1], key: k, label: 'Pin side' }]; a.emit('selection'); }", key)
            pg.wait_for_timeout(2500)
            m = panel() or {}
            check("plate top to the pin's round side: exact 54 (sideways)", m.get("Min distance") == "%.3f mm" % 54, m)
            pg.evaluate("(k) => { const a = groma.app; a.selection = [{ kind: 'face', part: k.split('|')[1], key: k, label: 'Pin side' }]; a.emit('selection'); }", key)
            pg.wait_for_timeout(300)
            m = panel() or {}
            check("cylinder face: radius 6, diameter 12", m.get("Radius") == "6.000 mm" and m.get("Diameter") == "12.000 mm", m)
        check("found the pin's round face", bool(key))
        clear(); click({"face": [0, 0, 10]}, dx=-30); click({"face": [100, 0, 20]})
    click({"face": [100, 0, 20]})
    check("clicking a selected face again takes it out", sel() == ["face"], sel())
    vpb = pg.locator("#gl").bounding_box()
    pg.mouse.click(vpb["x"] + 30, vpb["y"] + vpb["height"] - 30); pg.wait_for_timeout(250)
    check("a click on empty space clears the selection", sel() == [], sel())
    check("panel hidden with nothing selected", panel() is None)

    click({"circle": 6})
    m = panel() or {}
    check("circle edge: radius 6, diameter 12", m.get("Radius") == "6.000 mm" and m.get("Diameter") == "12.000 mm", m)
    clear()

    view("iso")
    click({"point": [40, 25, 10]})
    m = panel() or {}
    check("click near an edge's end picks the vertex", sel() == ["vertex"] and m.get("X") == "40.000 mm" and m.get("Y") == "25.000 mm", (sel(), m))
    click({"point": [-40, -25, 10]})
    m = panel() or {}
    check("two vertices: distance with ΔX 80, ΔY 50", sel() == ["vertex", "vertex"] and m.get("Min distance ΔX") == "80.000 mm"
          and m.get("Min distance ΔY") == "50.000 mm" and m.get("Min distance") == "%.3f mm" % (80 ** 2 + 50 ** 2) ** 0.5, m)
    check("the min distance line is drawn", pg.evaluate("groma.vp.measureGroup.children.length") >= 1)
    pg.screenshot(path=os.path.join(OUT, "measure_vertices.png"))

    # hovering an X / Y / Z row shows what it measures: a labelled leg along that axis
    TAG = "() => [...document.querySelectorAll('.measure-tag')].map((t) => [t.textContent, Math.round(parseFloat(t.style.left)), Math.round(parseFloat(t.style.top))])"
    HOVER = lambda label: (pg.locator("#measure .mrow").filter(has=pg.locator("span", has_text=label)).first.hover(), pg.wait_for_timeout(250))
    HOVER("ΔX")
    tag = pg.evaluate(TAG)
    want = pg.evaluate("() => { const V = groma.vp.target.constructor, p = groma.vp.project(new V(0, 25, 10)), q = groma.vp.project(new V(0, -25, 10)); return [p, q].map((v) => [Math.round(v.x), Math.round(v.y)]); }")
    check("hovering ΔX labels its leg, halfway along X", len(tag) == 1 and tag[0][0] == "ΔX 80.000" and tag[0][1:] in want, (tag, want))
    pg.screenshot(path=os.path.join(OUT, "measure_hover_dx.png"))
    HOVER("ΔY")
    check("hovering ΔY moves on to its leg", [t[0] for t in pg.evaluate(TAG)] == ["ΔY 50.000"], pg.evaluate(TAG))
    HOVER("ΔZ")
    check("a zero ΔZ still says 0", [t[0] for t in pg.evaluate(TAG)] == ["ΔZ 0.000"], pg.evaluate(TAG))
    pg.mouse.move(700, 300); pg.wait_for_timeout(250)
    check("leaving the panel takes the legs away", pg.evaluate(TAG) == [], pg.evaluate(TAG))
    clear()
    click({"point": [40, 25, 10]})
    HOVER("Z")
    check("one vertex: hovering Z shows its height", [t[0] for t in pg.evaluate(TAG)] == ["Z 10.000"], pg.evaluate(TAG))
    clear()
    check("clearing the selection clears the legs", pg.evaluate(TAG) == [])

    # planes: a default one and one the user made, alone and with a face
    call("create_plane", **{"from": "Top"}, type="offset", offset=30, name="High")
    pg.wait_for_timeout(1200)
    PLANE = """([name, withFace]) => { const { app, vp } = groma; let key = null, face = null;
      for (const g of [vp.planes, vp.datums]) g.traverse((o) => { if (o.userData?.kind === 'plane' && o.userData.label.startsWith(name)) key = o.userData.key; });
      vp.parts.traverse((o) => { const u = o.userData; if (u?.kind === 'face' && u.n && u.n[2] > 0.999 && Math.abs(u.c[2] - 10) < 1e-3) face = u; });
      if (!key || !face) return [key, !!face];
      app.selection = [{ kind: 'plane', key, label: name }];
      if (withFace) app.selection.push({ kind: 'face', part: face.part, key: face.key, label: 'Plate top' });
      app.emit('selection'); return true; }"""
    for name, d in (("Top", 10), ("High", 20)):
        n0 = len(errors)
        found = pg.evaluate(PLANE, [name, False]); pg.wait_for_timeout(250)
        check(f"{name} plane selected alone: no error", found is True and len(errors) == n0, (found, errors[n0:]))
        pg.evaluate(PLANE, [name, True]); pg.wait_for_timeout(400)
        m = panel() or {}
        check(f"{name} plane to the plate's top: parallel distance {d}", m.get("Parallel distance") == "%.3f mm" % d and "Max distance" not in m, m)
    clear()

    # ---------------------------------------------------------------- assembly
    asm = pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'assembly')?.name")
    call("add_instance", assembly=asm, part="Part 1", position=[0, 0, 0])
    call("add_instance", assembly=asm, part="Part 1", position=[200, 0, 25])
    pg.wait_for_timeout(800)
    pg.locator(".tab", has_text=asm).first.click(); pg.wait_for_timeout(1500)
    ids = pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'assembly').instances.map((i) => i.id)")
    view("top")
    click({"face": [0, 0, 10]}, ids[0], dx=-30)
    click({"face": [200, 0, 35]}, ids[1], dx=-30)
    s = pg.evaluate("groma.app.selection.map((s) => [s.kind, s.sub?.kind])")
    check("assembly: clicks pick faces of two instances", s == [["instance", "face"], ["instance", "face"]], s)
    m = panel() or {}
    check("assembly: parallel distance 25", m.get("Parallel distance") == "25.000 mm", m)
    check("assembly: min distance √(120² + 25²)", m.get("Min distance") == "%.3f mm" % (120 ** 2 + 25 ** 2) ** 0.5, m)
    pg.screenshot(path=os.path.join(OUT, "measure_assembly.png"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    check("Esc clears the selection", sel() == [])

    errs = [e for e in errors if "favicon" not in e]
    check("no page errors", not errs, errs[:3])
    b.close()

print("FAILED: " + ", ".join(fails) if fails else "all measure checks passed")
sys.exit(1 if fails else 0)
