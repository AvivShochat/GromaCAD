# Check your design

The **Check design** button (the magnifying glass) looks for problems you might not see:

- **In a Part Studio**: parts that overlap each other, features that failed, parts that are surfaces instead of solids, broken geometry, and very short edges where fillets tend to fail.
- **In an Assembly**: parts that run into each other (with how much they overlap), more than one fixed part, parts that are neither fixed nor mated, and mates pointing at deleted parts.

Click a finding to select the parts involved.

Overlaps inside a Part Studio are sometimes on purpose, for example just before a Boolean. In an assembly they almost always mean a part is in the wrong place, or a screw has no hole.
