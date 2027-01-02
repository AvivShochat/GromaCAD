# Holes, ribs and drafted walls

## Make screw holes

1. Start a sketch on the face, press **P** (Point) and click where each hole goes. Finish the sketch.
2. Click **Hole** (**Shift+H**) and click a point. **Add the other points of the sketch** picks the rest. Circles and round edges work as positions too.
3. Choose the shape: **Simple**, **Counterbore** (a flat pocket for a screw head) or **Countersink** (a cone for a flat-head screw).
4. Choose what the hole is for:
   - **Screw to pass through**: pick the screw, M2 to M20, and a close, normal or loose fit. The size of the head's pocket comes with it.
   - **Tapped thread**: the hole is drilled for a tap. The thread itself is not drawn.
   - **Custom size**: type the diameter yourself.
5. Choose how deep: **Through all**, **Blind** (with a drill tip, or tick **Flat bottom**) or **Up to next**, which stops at the next wall.

One Hole makes as many holes as you pick, and changing its size changes them all.

> Need a real thread, for example to print it? Use **Thread**. See [Springs, threads and surfaces](#springs-surfaces).

## Choose where an extrude stops

The **End type** in Extrude does the measuring for you:

- **Up to next** stops at the first wall it meets.
- **Up to face** stops at a face you pick, flat or round. **Stop short by** leaves a gap before it.
- **Through all** goes through everything.

**Second direction** extrudes the other way too, with its own end. **Start offset** starts away from the sketch. **Draft** makes the walls lean.

## Lean walls so a part leaves its mould

1. Click **Draft** (in the group after **Shell**).
2. Pick the **Neutral plane**: the flat face or plane where the part keeps its size.
3. Pick the side faces and type the angle. The arrow button leans them the other way.

Add draft before you fillet other edges.

## Stiffen a part with a rib

1. Sketch one open line where the rib's edge should run. It doesn't have to reach the walls.
2. Click **Rib** (in the same group as Draft), pick the line and type the **Thickness**.
3. **In the sketch plane** makes a gusset in a corner. **Square to the sketch** makes stiffeners across the floor of a tray.

If the rib grows the wrong way, click **Other side**.

## A fillet that changes size

In **Fillet**, tick **Variable radius** and give a **Start radius** and an **End radius**, or drag the arrow at each end of the edge. The button next to the start radius swaps the ends.

## Take a fillet off again

**Reverse fillet** makes a rounded edge sharp: the faces beside it run on until they meet. It is meant for models you didn't draw here, such as STEP files, where there is no Fillet in the feature list to delete.

1. Click **Reverse fillet** (next to **Fillet**).
2. Click the rounded edges. One click takes the whole edge. A smaller fillet around it comes back along the new corner.
3. Tick **Also every fillet they connect to** to clear everything that runs on from there.

Where a fillet runs into a curve, the corner carries on straight from the end of the curve. Where other fillets meet it, the corner may end flat: take those off too for a clean one. Keep clicking while it works: each fillet disappears as soon as it is done. Ones that can't come off are named.

To change a fillet's size, take it off and add a new **Fillet** on the sharp edge.

If a corner can't be made sharp, Groma says so and leaves the part as it was. Holes aren't fillets: use **Delete face** for those.

> Reverse fillet is mainly meant for STEP files. On a mesh (STL, OBJ, 3MF, PLY) the round faces are only estimated from triangles, so the result is approximate and some corners may not work.
