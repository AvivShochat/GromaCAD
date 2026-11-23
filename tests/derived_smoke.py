"""Derived parts across documents + sweep/loft/split dialogs open (run after ui_smoke.py)."""
import os, sys, json
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/strata_shots"
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto("http://127.0.0.1:8765/"); pg.wait_for_timeout(1200)
    pg.evaluate("""async () => {
      const doc = { format: 'strata/1', name: 'Second', versions: [], tabs: [
        { id: 'T2', type: 'partStudio', name: 'Part Studio 1', features: [], rollback: null, partNames: {}, partColors: {}, hidden: {} }], activeTab: 'T2' };
      await fetch('/api/doc?name=Second', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(doc) });
      localStorage.setItem('strata.lastDoc', 'Second'); }""")
    pg.reload(); pg.wait_for_timeout(1500)
    pg.evaluate("() => window.strata.run('tool.derived')"); pg.wait_for_timeout(800)
    sels = pg.locator(".fdialog select")
    sels.nth(0).select_option("Untitled document"); pg.wait_for_timeout(800)
    opts = sels.nth(1).locator("option").all_inner_texts(); print("studios:", opts)
    sels.nth(1).select_option(index=1); pg.wait_for_timeout(1200)
    cb = pg.locator(".fdialog input[type=checkbox]")
    print("parts offered:", cb.count())
    if cb.count(): cb.first.check()
    pg.wait_for_timeout(800)
    pg.screenshot(path=os.path.join(OUT, "50_derived_dialog.png"))
    pg.locator(".fd-btn.ok").click(); pg.wait_for_timeout(1000)
    pg.keyboard.press("f"); pg.wait_for_timeout(500)
    pg.screenshot(path=os.path.join(OUT, "51_derived.png"))
    print("parts in Second:", pg.locator(".parts-list .row").all_inner_texts())
    for tool in ("sweep", "loft", "split"):
        pg.evaluate(f"() => window.strata.run('tool.{tool}')"); pg.wait_for_timeout(300)
        print(tool, "dialog:", pg.locator(".fd-title").inner_text())
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    pg.evaluate("() => localStorage.setItem('strata.lastDoc', 'Untitled document')")
    b.close()
print("errors:", errors[:10])
