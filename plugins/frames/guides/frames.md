# Frames from standard beams

Draw a frame as single lines, and **Frame** puts a beam on every line: tube, angle, channel, I-beam, aluminium slot profile, bar or timber. It trims the beams where they meet and counts what you have to cut and buy.

## Build a frame

1. Sketch the frame as lines. Each line is the **middle** of a beam, and lines share their end points at the corners. For a frame in three dimensions, use several sketches on different planes.
2. Click **Frame** in the toolbar, next to the sheet metal tools, and click a line. **Add the sketch's other lines** takes the rest. Edges of a part work too.
3. Pick the **Profile** and its **Size**. **Another size…** lets you type your own, and *My own profile* uses a closed region you drew.
4. Look at the corners (below), then click ✓. Every beam is a part of its own.

Lines and arcs that run smoothly into each other become one bent beam.

## Place the profile

The small picture shows the profile looking along the beam. Click one of its nine points to put that point on your line, for example a corner when your sketch shows the outside of the frame. **Turn** and **Mirror** set how it sits.

## Corners

| Choice | What happens |
|---|---|
| Mitre | Both beams are cut at an angle and meet in the middle |
| One runs past the other | One keeps its full length, the other ends on its face |
| Leave square | Both end at the corner point, without trimming |

- To change **one corner**, click its dot in the view and choose which beam runs through.
- Where **three or more** beams meet, the flat ones are joined and the others end on them. Or let the upright one run through.
- A line that ends **along** another line gives a beam that ends on the other one's face. On round tubes the end is shaped to fit.
- **Gap** leaves room for a weld.
- **End on these parts too** trims the beams against parts made earlier, such as a plate or another Frame with a different profile.

## Cut list

Click **Cut list** in the same toolbar group. Equal pieces are counted together, with their length, the angle of each cut and their weight. Below it you see how many bars to buy and how to cut them.

- Lengths are measured along the **longest side** of a beam, which is what you mark on the bar.
- Angles are the saw's setting: *square* is a straight cut, 45° a mitre.
- Set the **bar length** you can buy and how much a **saw cut** takes away.
- **Save as CSV** opens in any spreadsheet.
- In an assembly, the list counts every copy.

> Aluminium slot profiles have no common standard. The shape here is a typical one, so check your supplier's drawing and weight before you order.

AI agents can do all of this with *add_frame* and *get_cut_list*.
