# Edit a part inside its assembly

Make a part fit what is around it: reach up to the next part, copy its hole, or start a sketch on its face. The rest of the assembly stays in view while you work.

## Go in

1. Open the assembly, right-click the part → **Edit in place**. You can also select it and click **Edit in place** in the toolbar.
2. The other parts turn see-through. The part you edit stays solid, and its features are on the left.
3. Click **Done** to go back to the assembly.

**Hide others** clears the view when the other parts are in the way.

## Use the other parts

Click their faces, edges and corners like those of your own part:

- **Sketch on a face.** Click **Sketch**, then a face of another part.
- **Copy an edge.** In a sketch, click **Use**, then an edge or hole of another part.
- **Reach a part.** In **Extrude**, set the end to **Up to face** and click its face.
- **Planes, directions and axes.** A face or edge of another part works there too.

Other parts can only be looked at from here. A fillet, for example, needs an edge of the part you are editing.

## When something changes

- **You change the shape of the other part.** Your part follows by itself. Make the hole smaller, and the plug that came from it gets smaller too.
- **The assembly moves.** Your part keeps its shape, so a turning hinge never bends it. If a part it was fitted to now sits somewhere else, a yellow line says so. Click **Update positions** to fit your part to the new place.
- **You take the other part out of the assembly.** Your part stays as it was. If you delete the Part Design it came from, the features that used it turn red.

Two parts can't be fitted to each other: one leads and the other follows.

If the same part is in the assembly several times, every copy changes, because they are all one part.

> Next: [put parts together](#assembly) or [check your design](#check-design).
