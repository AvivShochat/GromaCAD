# Put parts together (assemblies)

An **Assembly** tab holds copies of your parts, placed against each other with **mates**. The copies stay linked: change the part and the assembly follows.

## Add the parts

1. Click **+** at the bottom left → **Create Assembly**.
2. Click **Insert** (**I**), tick the parts you want and accept.
3. Right-click the part everything else is built on → **Fix**, so it stays where it is.

Screws and other standard parts come from a [Library](#library).

## Mate them

1. Click **Fastened mate** (**J**), or another mate next to it.
2. Click a face or edge of the first part, then one of the second. Round edges and holes use their centre.
3. If it faces the wrong way, tick **Flip primary axis**, or turn it with **↻ 90°**.

**Fastened** locks two parts together. **Revolute** lets a part turn and **Slider** lets it slide. The rest are in [Mechanisms that move](#mechanisms).

Mates stay on their face or edge when a part changes size. They are listed on the left: double-click one to change it. Mates in red cannot all hold at once; point at one to see how far off it is.

## Repeat a part

Right-click a part:

- **Duplicate** puts a free copy next to it.
- **Linear pattern…** makes a row. Pick an edge or face for the direction, or **X**, **Y** or **Z**, then give the count and spacing.
- **Circular pattern…** goes around a round edge or face.

The copies are held to the first part and move with it. The pattern is one row in the Mates list: double-click it to change the count. If you delete a copy it stays out; right-click the row → **Bring back deleted copies** returns it.

## Pull it apart to see inside

Click **Exploded view** and drag the slider. Parts move out along the mates that hold them. Only the picture changes, and closing it puts everything back.

To shape a part so that it fits the others, see [Edit a part inside its assembly](#edit-in-place).

## Count the parts

**Parts list** in the toolbar shows every part with its count, size, material and mass. See [Parts lists](#parts-list).

> Finished? [Check your design](#check-design) finds parts that run into each other.
