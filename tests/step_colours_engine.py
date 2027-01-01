"""A coloured STEP file keeps its colours. Needs FreeCAD with its material cards (Mod/Material), which the trimmed Linux
runtime used to lack: parts came in grey.

    PYTHONPATH=<FreeCAD>/lib <FreeCAD python> tests/step_colours_engine.py"""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: E402,F401   before Part
import Part  # noqa: E402
import regen  # noqa: E402

RED = ("#900001=COLOUR_RGB('',1.,0.,0.);\n#900002=FILL_AREA_STYLE_COLOUR('',#900001);\n#900003=FILL_AREA_STYLE('',(#900002));\n"
       "#900004=SURFACE_STYLE_FILL_AREA(#900003);\n#900005=SURFACE_SIDE_STYLE('',(#900004));\n"
       "#900006=SURFACE_STYLE_USAGE(.BOTH.,#900005);\n#900007=PRESENTATION_STYLE_ASSIGNMENT((#900006));\n"
       "#900008=STYLED_ITEM('color',(#900007),#%s);\nENDSEC;\nEND-ISO")

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "red.step")
    Part.makeBox(10, 20, 30).exportStep(path)
    with open(path) as fh:
        text = fh.read()
    solid = re.search(r"#(\d+)\s*=\s*MANIFOLD_SOLID_BREP", text).group(1)
    with open(path, "w") as fh:
        fh.write(text.replace("ENDSEC;\nEND-ISO", RED % solid))
    bodies, notes = regen.load_model(path)
ok = len(bodies) == 1 and bodies[0][2] == [0xFF0000] * 6 and not notes
print("PASS" if ok else "FAIL", "a red box comes in red:", [b[2] for b in bodies], notes)
sys.exit(0 if ok else 1)
