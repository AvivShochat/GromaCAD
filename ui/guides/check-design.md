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

Overlaps inside a Part Design are sometimes on purpose, for example just before a Boolean. In an assembly they almost always mean a part is in the wrong place, or a screw has no hole.

The first check of a big assembly can take several seconds while every pair of touching parts is tested. Checking again is quick: only parts you changed are tested again.
