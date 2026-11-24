# Will it break? Strength simulation

Strata calculates the stress in a part under load and tells you how close it is to breaking (CalculiX does the maths).

1. Add a **Simulation** tab: **+** at the bottom → **Create Simulation**. Choose **Strength** at the top of the panel.
2. Choose the **Material**. For 3D prints keep **3D printed** on and pick how it is printed (Light, Standard, Strong, Solid, or your own infill and walls): printed parts are weaker than solid ones.
3. **Fixed**: click it, then click the faces that are bolted down or held. ✓.
4. Add a **Force** (N), **Pressure** (MPa) or **Gravity** (g) and click the faces it acts on. ✓.
5. Click **Run simulation**.

## Reading the result

- **Lowest safety factor** is the main answer: how many times stronger the part is than it needs to be.
  - **below 1**: expected to break,
  - **1–2**: works but has little margin,
  - **above 2**: comfortable.
- The colours show stress; switch to **Safety factor** or **Displacement** in the legend. Hover the part to read values.
- The bent shape is exaggerated so you can see it; the real deflection is in **Max displacement**.

> Tip: if the weak spot is a sharp inside corner, add a **Fillet** there and run again.
