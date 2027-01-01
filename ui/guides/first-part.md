# Make your first part

Every part starts as a flat **sketch** that you turn into 3D.

## 1. Start a sketch

1. Click **Sketch** in the toolbar (or **Shift+S**).
2. Click a plane: **Top**, **Front** or **Right**. The view turns to face it.

## 2. Draw

- **Corner rectangle** (**R**): click two corners.
- **Center point circle** (**C**): click the centre, then the edge.
- **Line** (**L**): click point after point; **Esc** ends the line.

While you draw a line, circle or rectangle you can **type its size** and press **Enter** (for a rectangle `60, 40`).

Groma adds simple rules (horizontal, vertical, touching) as you draw.

## 3. Set the sizes

1. Press **D** (Dimension) and click a line or circle once, then click where the number should go.
2. Type the size in mm and press **Enter**.
3. To set the distance between two things: **D**, click the first, **Shift+click** the second.

Double-click a dimension later to change it. A size in brackets is a reference: the rest of the sketch already fixes it.

The sketch dialog says **Fully defined** (and the curves turn black) when nothing can move by accident.

## Round or cut the corners

1. Press **Shift+F** (Fillet) or **Shift+C** (Chamfer).
2. Click a corner, type the size and press **Enter**.
3. Click more corners. They follow the first one's size.

To do every corner at once, select the shape first and then the tool. See [Text and corners in sketches](#sketch-text-corners).

## Cutting and joining curves

- **Trim**: click the piece of a curve you don't want. It is cut back to where other curves cross it (the piece turns red before you click).
- **Extend**: click near the end of a line or arc. It grows until it meets the next curve.
- **Split**: click a curve to cut it in two there (or at the crossing you click near).

Every non-construction curve divides the areas it crosses: draw a line through a circle and you can pick either half to extrude. **Shift+click** picks several areas. Construction lines (**Q**) never divide areas.

## 4. Finish the sketch

Press **Enter** (or the ✓ in the sketch dialog). The view turns back to 3D.

## 5. Extrude

1. Click **Extrude** (**Shift+E**).
2. If the sketch has one area, it is picked already. Otherwise click the area you want (it highlights).
3. Type the **depth** and press **Enter**.

The sketch steps out of the way once it is used. Point at its row in the list to see it, or click its eye to keep it on screen.

You now have a part. It appears in the **Parts** list at the bottom of the left panel.

Next: [holes for screws, ribs and other ways to end an extrude](#holes-ribs), [3D print it](#print), or [put parts together](#assembly).

> Tip: draw a circle inside a circle and extrude the ring between them to get a tube.
