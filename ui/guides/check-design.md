# Check your design

The **Check design** button (the magnifying glass) looks for problems you might not see:

- **In a Part Design**: parts that overlap each other, features that failed, parts that are surfaces instead of solids, broken geometry, and very short edges where fillets tend to fail.
- **In an Assembly**: parts that run into each other (with how much they overlap), more than one fixed part, parts that are neither fixed nor mated, and mates pointing at deleted parts.

The results open in a panel at the right of the model. Every overlap is drawn **in red** inside the model, so you can see exactly where two parts run into each other, even through other parts. Each overlap is listed by the two part names, with how much volume they share and how deep the overlap goes.

- Hover an overlap in the list to light it up in the model.
- Click it to zoom to it: both parts are selected and see-through, everything else fades. Click it again to see everything.
- Click any other finding to select the part or feature it is about.
- If you change the model while the panel is open, it tells you the results are out of date. Click **Check again** (or ↻).
- Esc or the X closes the panel and removes the red.

For walls that are too thin, draft and smooth surfaces, use **Check surfaces**, the button beside it.

Overlaps inside a Part Design are sometimes on purpose, for example just before a Boolean. In an assembly they almost always mean a part is in the wrong place, or a screw has no hole.

The first check of a big assembly can take several seconds while every pair of touching parts is tested. Checking again is quick: only parts you changed are tested again.

## Collisions while parts move

If something can move (joints in a Part Design, mates that move (revolute, slider, cylindrical, planar, ball and the rest, gear and rack relations included), or a whole Part Design with joints inserted into an assembly), the check also moves each of them through its range and lists the parts that run into each other on the way, under **Collisions while moving**. The panel opens with the normal results first and shows "Moving each joint through its range…" while this runs.

- Only parts whose position changes are tested, each against everything else. Parts that move together, or stay still together, are not tested again.
- It also finds collisions between steps: a thin arm that sweeps through a thin post is found even when no step lands on it.
- Each finding says when it happens (for example "-82° to -69°") and how much the parts overlap at the worst point. Click it to see the mechanism in that pose, with the overlap in red. Click it again to go back. Nothing in your design is changed.
- A joint or mate with no limits is turned one full turn. A slider with no limits is skipped and says so.
- Two parts that overlap through the whole motion and are already listed under Overlaps are not listed twice.

To check several joints moving together, open **Animate**, tick the rows and set their start and end values, then click **Check collisions**. The motion runs from start to end once and the Check panel shows what collided.

