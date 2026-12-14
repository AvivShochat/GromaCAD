# Engine check for Helix, Thicken and the surface features: run with FreeCAD's Python.
#   PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/surface_features_engine.py
import sys, json
import os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'engine'))
import regen
def sk(id, plane, ents): return {"id":id,"type":"sketch","plane":plane,"entities":ents}
EXPECT_ERRORS = {"boolean with surface"}   # the only case that must report an error
FAIL = []
def run(name, feats):
    r = regen.regenerate(feats)
    if bool(r["errors"]) != (name in EXPECT_ERRORS) or not (r["parts"] or any(k.get("curves") for k in r["sketches"])):   # a part, or a curve (helix)
        FAIL.append(name)
    print("==", name, "errors:", r["errors"], "notes:", r["notes"])
    for p in r["parts"]:
        print("   part", p["id"], "surface" if p.get("surface") else "solid", "vol", p["volume"], "faces", len(p["faces"]), "bbox", [round(x,2) for x in p["bbox"]])
    for s in r["sketches"]:
        if s.get("curves"): print("   curve", s["id"], s["curves"][0]["len"], len(s["curves"][0]["p"])//3)
    return r
line = sk("S1","Top",[{"id":"l1","type":"line","a":[0,0],"b":[20,0]},{"id":"a1","type":"arc","c":[20,10],"r":10,"a0":-1.5708,"a1":0}])
circ = sk("S2","Top",[{"id":"c1","type":"circle","c":[0,0],"r":10}])
R=lambda sid,c,a=None: {"kind":"region","sketch":sid,"c":c, **({"a":a} if a else {})}
C=lambda sid,e: {"kind":"skcurve","sketch":sid,"entity":e}
run("surface extrude open", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1"),C("S1","a1")],"depth":15}])
run("surface extrude region sym", [circ, {"id":"E1","type":"extrude","body":"surface","endType":"symmetric","regions":[R("S2",[0,0,0])],"depth":15}])
r=run("thicken surface", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1"),C("S1","a1")],"depth":15},
   {"id":"T1","type":"thicken","surfaces":[{"kind":"part","part":"E1.0"}],"thickness":2,"op":"new"}])
run("thicken both", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1"),C("S1","a1")],"depth":15},
   {"id":"T1","type":"thicken","side":"both","surfaces":[{"kind":"part","part":"E1.0"}],"thickness":2,"op":"new"}])
prof = sk("S3","Front",[{"id":"c1","type":"circle","c":[10,0],"r":1}])
run("helix + spring", [circ, {"id":"H1","type":"helix","base":C("S2","c1"),"mode":"pitchHeight","pitch":4,"height":30},
   prof, {"id":"W1","type":"sweep","regions":[R("S3",[10,0,0])],"path":[C("H1","helix")],"op":"new"}])
run("helix on plane", [{"id":"H1","type":"helix","base":{"kind":"plane","name":"Top"},"setRadius":True,"radius":5,"mode":"turnsHeight","turns":3,"height":10,"leftHanded":True}])
rev = sk("S4","Front",[{"id":"l1","type":"line","a":[10,0],"b":[15,20]},{"id":"ax","type":"line","a":[0,0],"b":[0,10],"construction":True}])
run("surface revolve", [rev, {"id":"R1","type":"revolve","body":"surface","regions":[{"kind":"skline","sketch":"S4","entity":"l1"}],"axis":{"kind":"skline","sketch":"S4","entity":"ax","a":[0,0],"b":[0,10]},"angle":360}])
p1 = sk("S5","Top",[{"id":"c1","type":"circle","c":[0,0],"r":10}])
pl = {"id":"P1","type":"plane","planeType":"offset","ref":"Top","offset":20}
p2 = sk("S8",{"kind":"datum","id":"P1"},[{"id":"c1","type":"circle","c":[0,0],"r":5}])
pl = {"id":"P1","type":"plane","planeType":"offset","ref":"Top","offset":20}
run("surface loft", [p1, pl, p2, {"id":"LO","type":"loft","body":"surface","profiles":[R("S5",[0,0,0]),C("S8","c1")]}])
run("thicken face of solid add", [sk("S6","Top",[{"id":"r","type":"rect","p1":[0,0],"p2":[20,20]}]), {"id":"E1","type":"extrude","regions":[R("S6",[10,10,0])],"depth":20,"op":"new"},
   {"id":"T1","type":"thicken","surfaces":[{"kind":"face","part":"E1.0","c":[10,10,20],"n":[0,0,1]}],"thickness":3,"op":"add"}])
run("knit open (note)", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1"),C("S1","a1")],"depth":15}, {"id":"K","type":"knit","parts":["E1.0"]}])
run("boolean with surface", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1")],"depth":15}, {"id":"B","type":"boolean","op":"union","tools":["E1.0","E1.0"]}])
run("thread", [circ, {"id":"H1","type":"helix","base":C("S2","c1"),"pitch":3,"height":15},
   sk("S9","Front",[{"id":"a","type":"line","a":[10,-1],"b":[11.3,0]},{"id":"b","type":"line","a":[11.3,0],"b":[10,1]},{"id":"c","type":"line","a":[10,1],"b":[10,-1]}]),
   {"id":"W1","type":"sweep","regions":[R("S9",[10.4,0,0])],"path":[C("H1","helix")],"op":"new"}])

box = sk("S6","Top",[{"id":"r","type":"rect","p1":[0,0],"p2":[20,20]}])
ex = {"id":"E1","type":"extrude","regions":[R("S6",[10,10,0])],"depth":20,"op":"new"}
r=run("delete face open", [box, ex, {"id":"D1","type":"deleteFace","heal":False,"faces":[{"kind":"face","part":"E1.0","c":[10,10,20],"n":[0,0,1]}]}])
hole = sk("S7","Top",[{"id":"r","type":"rect","p1":[0,0],"p2":[20,20]},{"id":"c","type":"circle","c":[10,10],"r":3}])
ex2 = {"id":"E1","type":"extrude","regions":[R("S7",[2,2,0])],"depth":20,"op":"new"}
r2=regen.regenerate([hole, ex2]); cf=[f for f in r2["parts"][0]["faces"] if not f["planar"]]
run("delete face heal", [hole, ex2, {"id":"D1","type":"deleteFace","heal":True,"faces":[{"kind":"face","part":"E1.0","c":cf[0]["c"],"n":cf[0]["n"]}]}])
r=run("offset surface", [box, ex, {"id":"O1","type":"offsetSurface","surfaces":[{"kind":"face","part":"E1.0","c":[10,10,20],"n":[0,0,1]}],"distance":5}])
r=run("knit back", [box, ex, {"id":"D1","type":"deleteFace","heal":False,"faces":[{"kind":"face","part":"E1.0","c":[10,10,20],"n":[0,0,1]}]},
   {"id":"F1","type":"fillSurface","edges":[{"kind":"edge","part":"E1.0","c":[10,0,20]},{"kind":"edge","part":"E1.0","c":[20,10,20]},{"kind":"edge","part":"E1.0","c":[10,20,20]},{"kind":"edge","part":"E1.0","c":[0,10,20]}]},
   {"id":"K1","type":"knit","parts":["E1.0","F1.0"]}])
run("trim by plane", [circ, {"id":"E1","type":"extrude","body":"surface","regions":[R("S2",[0,0,0])],"depth":20},
   {"id":"T1","type":"trimSurface","parts":["E1.0"],"tool":{"kind":"plane","name":"Front"}}])
run("trim by plane flip", [circ, {"id":"E1","type":"extrude","body":"surface","regions":[R("S2",[0,0,0])],"depth":20},
   {"id":"T1","type":"trimSurface","parts":["E1.0"],"tool":{"kind":"plane","name":"Front"},"flip":True}])
run("solid extrude next to surface", [circ, {"id":"E1","type":"extrude","body":"surface","regions":[R("S2",[0,0,0])],"depth":20},
   {"id":"E2","type":"extrude","regions":[R("S2",[0,0,0])],"depth":5,"op":"add"}])
run("pattern surface", [line, {"id":"E1","type":"extrude","body":"surface","regions":[C("S1","l1")],"depth":15},
   {"id":"L1","type":"linearPattern","parts":["E1.0"],"direction":{"kind":"axis","d":[0,1,0]},"count":3,"distance":5,"op":"add"}])
print("FAILED:" if FAIL else "ALL OK", FAIL)
sys.exit(1 if FAIL else 0)
