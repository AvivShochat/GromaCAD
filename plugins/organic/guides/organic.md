# Edit a face organically

**Experimental.** Sculpt a flat face like clay, and keep everything around it exact. Use it for grips, housings and fairings that also need holes and mating faces for assembly.

## Sculpt a face

1. Click **Edit organically** in the toolbar and pick a flat face of a solid part.
2. Choose a brush and drag on the face. Right drag still turns the view.
3. Press **Enter** to accept. It becomes one step in the feature list, and you can open it again to go on.

| Brush | What it does |
|-------|--------------|
| **Grab** | Takes hold of the surface and drags it, also sideways |
| **Clay** | Builds up material |
| **Inflate** | Swells the surface outwards |
| **Smooth** | Evens out bumps |
| **Flatten** | Presses towards a flat area |
| **Crease** | Pulls a sharp ridge |
| **Erase** | Brings the surface back to the flat face |

- **Shift** smooths with any brush. **Ctrl** turns Clay, Inflate and Crease around, to push in.
- **[** and **]** change the brush size, **Ctrl+Z** undoes a stroke. A pen's pressure changes the strength.
- **Mirror along / across** repeats each stroke on the other side of the face.
- **Detail** sets how fine the surface is. High is slower, and fillets next to a detailed sculpt can take long.
- **Leave the edges level** makes the sculpt start flat at the outline, instead of rising right from the edge.

## Combine it with exact features

- The face's outline never moves, so the other faces and edges stay exact.
- Holes, cuts and bosses after the sculpt are true cylinders and flat faces.
- When the part changes size, the sculpt stretches with it. Its height stays the same.
- When the outline itself changes, for example with a new hole, the sculpt is eased back to flat next to the new edge.

## Export

The result is a smooth surface, not triangles. **STL** gives a watertight mesh for 3D printing, and **STEP** keeps the smooth surface for other CAD programs.

## Limits for now

- One flat face at a time. Round faces and whole organic bodies aren't possible yet.
- The surface is one stretched sheet: it can bulge and lean over, but can't grow arms or holes of its own.
- A sculpt that runs through itself or through another face of the part is refused.
