# Springs, threads and surfaces

## Make a spring

1. Sketch a circle on **Top** (**Shift+S**, click Top, **C**): its size is the spring's coil diameter. **Enter** to finish.
2. Click **Helix** in the toolbar and click the circle. Set **Pitch** (the distance between coils) and **Height**, or switch **Size by** to use turns. Click ✓.
3. Sketch the wire on **Front**: a small circle centred on the helix start (where the helix touches the Front plane, at the coil radius).
4. Click **Sweep**. **Faces and sketch regions to sweep**: the small circle. **Sweep path**: click the helix. Click ✓.

> A helix is swept with a frame that follows it exactly, so the wire keeps its shape all the way round.

## Add a thread

1. Make a rod or a hole the size of the screw (8 mm for M8).
2. Click **Thread** and click its round face. Groma picks the nearest metric size; change it, or set your own pitch.
3. For 3D printing set **Clearance** to about 0.1 to 0.2 mm on both the screw and the nut.

> Threads are real geometry and take a few seconds to rebuild, so add them last.

For another tooth shape, sweep it yourself:

1. Click **Helix** and click the rod's round face: the helix sits on it, starting at its end.
2. Sketch the thread's tooth (a small triangle) on a plane through the rod's axis, touching the rod at the helix start.
3. **Sweep** it along the helix with **Add** (an outside thread) or **Remove** (cut into a hole for a nut).

## Surfaces

A surface is a part with no thickness (shown in a warm colour). Make one with the **Surface** tab of **Extrude**, **Revolve**, **Sweep** or **Loft**: they also take open sketch curves, so a single line extrudes into a wall.

- **Thicken** turns a surface (or faces of a part) into a solid: one side or both, as a new part or added to / cut from others.
- **Offset surface** makes a copy of faces at a distance.
- **Fill** spans a closed loop of edges or sketch curves. Tick *Tangent* to blend into the faces next to picked edges.
- **Knit** joins surfaces along their edges. When they close up, the result is a solid.
- **Trim surface** cuts a surface with a plane, a face or a solid and keeps one side (the arrow button keeps the other).
- **Delete face** removes faces from any part. With **Heal** on, the gap closes from the faces around it (a quick way to remove a hole or boss; for a fillet, use **Reverse fillet**); with it off, the part opens into a surface.

> Booleans, fillets and simulations work on solids: thicken or knit a surface before using them.
