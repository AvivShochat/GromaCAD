# Sheet metal and foam board

Sheet parts are flat material of one thickness, bent or folded. Groma keeps track of every bend, so it can lay the part out flat and give you a **cutting template** (DXF for a laser or CNC cutter, SVG to print at 1:1).

**Foam board mode** is for paper-faced foam board builds such as RC planes: thickness 5 mm, sharp folds where the outside paper is the hinge, and a template that shows where to cut, take out a strip, bevel or score.

## Start a sheet: Base flange

1. Sketch the outline of the flat sheet (a closed shape), or a chain of straight lines for a bent profile such as a U channel. **Enter** to finish.
2. Click **Base flange** (the sheet metal group in the toolbar). Choose **Sheet metal** or **Foam board** at the top.
3. Click the region (a flat sheet) or the lines (a bent profile; set its **Depth**). Pick a **Material** preset or type a **Thickness**; the arrow button puts the thickness on the other side of the sketch.
4. Sheet metal: set the inside **Bend radius** and the **K-factor** (where the neutral line sits: 0 inside, 0.5 middle). Foam board: pick the **Folds** style. Click ✓.

## Add flanges and folds

- **Edge flange**: click straight edges of the sheet. An edge on the top face bends up, on the bottom face down (the arrow flips it). **Length** is to the outside corner, or from the end of the bend. **Position** *Outside flush with the edge* keeps the old outline. **Start/End offset** make a flange shorter than its edge, with a bend relief cut beside it.
- **Fold**: draw a line across a flat face of the sheet (a sketch on that face), then **Fold** along it. The line is the middle of the fold, the side joined to the rest of the sheet stays put, and the drawn outline stays exactly the size of the flat sheet.
- **Holes**: cut them with **Extrude** set to **Remove**, before or after bending. They are cut into the flat sheet too, even across a bend.

> Do sheet features first. Fillets, added bodies and other changes from non-sheet features aren't part of the flat sheet, so a sheet feature after them reports an error.

## Foam board folds

All folds hinge on the outside paper, which keeps its length, so the template matches the outside sizes of your build.

- **B-fold**: take out a strip of foam one thickness wide, keep the bottom paper, fold to 90°: a square corner.
- **A-fold**: one cut through the foam (not the bottom paper), then fold.
- **V-groove**: two bevel cuts meeting at the bottom paper; the corner closes as a mitre.
- **C-fold**: take out a strip two thicknesses wide; folds right over (180°), for a folded edge.
- **Round fold**: score lines on the inside spread over the bend (set the inside radius), for curved leading edges and fuselage tops.

## Flat pattern and templates

- **Flat pattern** (toolbar) shows sheet parts unfolded. Suppress it, or move the rollback bar above it, to see them folded again.
- Right-click a sheet part: **Flat pattern…** previews the template and has **Print**, **Export SVG** and **Export DXF**.
- Line types: black = cut through; red = cut through the foam, not the bottom paper; shaded red = take out the foam strip; pink dashes = bevel cuts; green dots = score (top paper only); blue dashes = bend or fold line. **Purple** marks are on the back face: those folds bend the other way.
- DXF layers: CUT, BEND, FOAMCUT, GROOVE, BEVEL, FOLD, SCORE, with *_BACK* for back-face marks. Units are millimetres.

> Print the SVG at 100% (no "fit to page") and check the scale against the flat size written under the legend.
