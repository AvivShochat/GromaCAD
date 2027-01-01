# Check walls, draft and smoothness

The **Check surfaces** button, next to Check design at the end of the Part Design toolbar, colours your parts to answer three questions. Nothing in your design changes. Close the panel, or press Esc, to get the normal colours back.

## Is every wall thick enough?

**Thickness** measures how thick the material is behind every point of the surface. Everything thinner than **Thinnest allowed** is red, and the colours go through yellow and green to blue for thick places.

- For 3D printing, set about two lines of your nozzle: **0.8 mm** for a 0.4 mm nozzle. That is what it starts with.
- Move the mouse over the part to read the thickness there.
- Every thin place is listed, the largest first. Click one to zoom to it; a black dot marks its thinnest spot.
- **Thins out to a sharp edge** means the part ends in a point, like the back of a wing. A printer leaves that last bit out or makes it ragged.
- With several parts, each one gets its colours as soon as it is measured. You can press Stop, or keep working, meanwhile.
- A surface without thickness can't be measured. Use Thicken on it first.

## Will it come out of a mould?

**Draft** is how far a wall leans. A wall that stands straight along the way the mould opens rubs all the way out.

- Pick the **Pull direction**: X, Y, Z, or **Face** to use the flat face or plane you selected.
- Green faces come out along that direction, blue ones the other way (the other half of the mould). Red faces lean less than **Least draft**.
- To fix a red wall, use the **Draft** tool, or give the extrude a draft angle.
- The colours show how faces lean, not whether something is in the way. A hook or a side hole can be green and still hold the part in the mould.

## Is the surface smooth?

**Smoothness** has two views:

- **Stripes** shows the part as if it mirrored rows of lamps. Turn the view and watch: on a smooth surface the stripes flow on. Where they jump there is an edge, and where they have a corner the surface starts to bend suddenly.
- **How tightly it bends** colours bulges orange and hollows blue, the stronger the tighter. Move the mouse over the part to read the radius.

**Almost smooth edges** are listed and drawn red. There two faces meet at a small angle, up to 10 degrees, which is usually a mistake: you see it in the light, but not in the normal view.

## Good to know

- If you change the model, thickness and smoothness say they are out of date. Click **Check again**. Draft follows by itself.
- The check works in a Part Design. For a part in an assembly, open its Part Design.
- Thickness is measured at many points, close together but not everywhere, so a very small thin spot on a large part can be missed. Values on round faces are right to about 0.05 mm.
- An AI agent can do the same checks with `check_surfaces`, and look at the colours with `screenshot`.
