# Mechanisms that move

Mates can let parts move, and Groma works out how everything connected to them follows.

## Pick the mate that moves the right way

| Mate | The part can |
|---|---|
| Revolute | turn on an axis, like a hinge |
| Slider | slide along a line |
| Cylindrical | turn and slide on one axis |
| Pin slot | turn, and slide along a slot |
| Planar | slide on a flat face and turn |
| Ball | turn any way about a point |
| Parallel | move freely while the axes stay parallel |
| Screw | move along the axis as it turns |
| Tangent | roll or slide while two faces stay in touch |

**Drag** a part to move it. To set an exact position, double-click its mate and type the value. Give it a **minimum** and **maximum** there to stop it at its limits.

## Linkages

Mates may form a loop, so four-bar linkages, crank sliders, scissor lifts and clamps work:

1. Fix the base and add the joints one by one.
2. Add the last joint. It closes the loop.
3. Drag any part. Every joint in the loop moves together and stops where the mechanism can go no further.

## Cams, rollers and balls

1. Click **Tangent mate** (in the menu of mates).
2. Pick a face of each part: a roller and a flat face, a pin and a slot, a follower and a cam.
3. For a cam or slot made of several faces, tick **Follow the smooth outline** so the contact goes all the way round.
4. If the part sits on the wrong side, tick **Other side**.

A tangent mate only keeps the faces in touch. Use other mates to guide the parts, such as a revolute for the cam and a slider for the follower. Two cams against each other are not supported; use a gear relation for gears.

## Gears and racks

**Gear relation** makes one turning mate turn another at a ratio. **Rack and pinion relation** makes a turn drive a slide. Add the mates first, then the relation.

## Play it

Click **Animate**, tick the motions, set where each starts and ends, and press play (**Space**). In a linkage, tick one motion and the rest follow. **Check collisions** lists parts that hit each other on the way. Closing puts everything back; the check mark keeps the pose.

> **Joint**, in a Part Design, lets parts move inside it, such as a servo horn. In the assembly, insert it as **Whole Part Design** to keep its motion.
