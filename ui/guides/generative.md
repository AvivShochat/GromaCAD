# Let Groma design the part: Generative Part

A Generative Part grows the lightest stiff shape that joins your mounting points and carries your loads. You say where material may go, what must stay, and how the part is held and pushed. Groma works out the rest and gives you a smooth shape ready to print.

1. Add the tab: **+** at the bottom → **Create Generative Part**.
2. **Parts**: click **Edit parts** and model them like in any Part Design, then click **Done** to come back.
   - A block for the space the part may fill: the **design space**.
   - The bits that must stay exactly as they are, such as a mounting plate or a ring around a bolt hole.
   - Use **From another tab** to bring in parts you already modelled. They stay linked and update when you change them.
3. Give each part a role in the list (or right-click it in the model):
   - **Design space**: material may grow anywhere inside it.
   - **Keep**: kept exactly. Round holes in Keep parts stay open, so bolts still fit.
   - **Avoid**: no material here. Use it for clearance around bolts, cables or other parts.
   - **Off**: left out of the study.
4. **Hold it and load it**: add a **Fixed** support on the faces that are bolted down, and a **Force**, **Pressure** or **Gravity** load, just like in a Simulation. Faces of Keep parts work best.
   - Faces of Keep parts that carry a support or a load stay clear: no material grows over them, so a wall plate still sits flat on the wall. To keep another face clear, pick it and click **Clear face**. A flat face stays flat, such as the face a motor or servo sits on; a round face stays round, such as the outside of a boss or a seat for a shaft or bearing. Turn the automatic part off in **More settings** if you want material to wrap over the support and load faces.
5. **Goal**: choose the material and how much of the design space it may fill (or a target mass in grams). **Thinnest member** keeps struts thick enough to print well.
6. Click **Generate**. The shape grows live in the view. A coarse run takes about a minute.

## The result

- **Mass** and **Volume** of the shape, and a strength check of the smooth shape: **Lowest safety factor** (below 1 means it would break), **Highest stress** and **Largest deflection**. Switch **Show** to **Stress** or **Safety factor** to see where it works hardest.
- **Threshold** trims thin members (higher) or keeps more of them (lower) without solving again.
- **To Part Design** adds the shape to a Part Design as a solid body, a little simplified so it stays quick to work with. From there you can insert it into an Assembly or cut extra holes in it. For printing, use **Export / print**, which keeps every detail.
- **Export / print** downloads STL or 3MF, or opens the shape in your slicer.

> Tip: if the result looks stringy, raise the fill or the thinnest member. If it misses a load point, make sure the load faces touch the design space or a Keep part.
