# Sculpt a part organically

**Experimental.** Brush on any part like clay, and keep everything you don't touch exact. Use it for grips, housings and fairings that also need holes and mating faces for assembly.

## Sculpt

1. Click **Edit organically** in the toolbar.
2. Choose a brush and drag anywhere on a part: flat faces, cylinders, lofts, sweeps. You don't pick a face first. Right drag still turns the view.
3. Press **Enter** to accept. It becomes one step in the feature list, and you can open it again to go on.

| Brush | What it does |
|-------|--------------|
| **Grab** | Takes hold of the surface and drags it, also sideways |
| **Clay** | Builds up material |
| **Inflate** | Swells the surface outwards |
| **Smooth** | Evens out bumps |
| **Flatten** | Presses towards a flat area |
| **Crease** | Pulls a sharp ridge |
| **Erase** | Brings back the original surface |

- **Shift** smooths with any brush. **Ctrl** turns Clay, Inflate and Crease around, to push in.
- **[** and **]** change the brush size, **Ctrl+Z** undoes a stroke. A pen's pressure changes the strength.
- **Mirror along / across** repeats each stroke on the other side: about the middle of a flat face, or about the middle of the part when the first face you brushed is round.
- **Detail** sets how fine the surface is. The higher levels are slower to check and finish, and fillets next to a detailed
  sculpt can take long. **Ultra** and **Finest** are for small details on a large face; there the brushes run on your graphics
  card when Chrome or Edge can use it, and a big brush may stutter without one.

## Edges and holes

- Edges between faces stay where they are. A stroke can run across one and shapes both faces, but the edge itself holds still.
- **Let edges between faces move** frees them: a stroke over an edge moves it, and **Smooth** rounds it. Only edges that run along a whole side of both faces can move, such as those of a box or of a square loft. The rim of a cylinder can't.
- Holes stay exact. A stroke over a hole flows around it.
- **Leave the edges level** makes the sculpt start level at the outline, instead of rising right from the edge.

## Combine it with exact features

- Only the area you brushed turns organic. The rest of a face stays the flat face or cylinder it was, so you can still sketch on it and mate to it.
- Holes, cuts and bosses after the sculpt are true cylinders and flat faces.
- When the part changes size, the sculpt stretches with it. Its height stays the same.
- When the outline itself changes, for example with a new hole, the sculpt is eased back next to the new edge.

## Figures and scans

An imported STL, OBJ or 3MF without flat or round faces, such as a figure or a scan, stays made of triangles. You sculpt it with the same brushes.

- The mesh must be closed. A scan with gaps comes in as an open surface, which can't be sculpted.
- **Smooth** also evens out the mesh's own bumps.
- A higher **Detail** splits long triangles, so that small brushes have something to move.
- A hole through thousands of triangles can take half a minute. The line at the top shows that it is working.

## With an AI agent

An AI agent connected to GromaCAD can sculpt too. Ask for it in words, such as "make finger grooves on the front of this handle". It uses the same brushes, and you can open its sculpt and go on by hand.

## Export

The result is a smooth surface, not triangles, except on figures and scans: those stay triangles in STEP too. **STL** gives a watertight mesh for 3D printing, and **STEP** keeps the smooth surface for other CAD programs.

## Limits for now

- Each face is a stretched sheet: it can bulge and lean over, but can't grow arms or holes of its own.
- The sculpted area has a thin outline in the 3D view, where it meets the exact part of the face.
- The tip of a cone and the poles of a ball can't be sculpted.
- A sculpt that runs through itself or through another face of the part is refused. This happens most with strong strokes right next to an edge, on both sides of it: use less strength there, or a smaller brush.
- A thin rim or narrow step may need a higher **Detail** before it can be sculpted.
