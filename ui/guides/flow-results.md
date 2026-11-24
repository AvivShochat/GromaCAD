# Looking at flow results

After an airflow or flow-inside run, Strata keeps the whole 3D flow, so you can look at it any way without running again. Use the chips under **Show**:

| Chip | Shows | Good for |
|---|---|---|
| **Slice** | A flat cut through the fluid, coloured by speed, pressure and more | Where the fluid is fast or slow; the wake behind a part |
| **Arrows** | Which way the fluid moves on the slice | Swirls, flow going backwards |
| **Streamlines** | Paths the fluid follows, with moving dots | How the flow wraps around or through the part |
| **Wake shape** | A 3D surface where the fluid has one chosen speed | The size of the wake, vortices |

Each one has **Adjust** for more control:

- **Slice**: cut along X, Y or Z, slide the **Position**, choose **Colour by** (speed, pressure, Cp, vorticity…), set the colour range and opacity.
- **Streamlines**: how many, where they start (around the part, a rake upstream, or the slice), the moving dots and their speed.
- **Wake shape**: which quantity and which level. *Q* shows vortices.

## The part's colours

The legend's top menu chooses what colours the part: **pressure**, **Cp** (pressure compared with the oncoming flow), **wall shear stress** (where the fluid rubs hardest) and **y+** (whether the mesh near the wall is fine enough; below about 5 or 30–300 is fine for the default model).

Hover over the model or the slice to read the value under the cursor.

> Tip: if streamlines look sparse, raise **How many** under Streamlines → Adjust; if they look jagged, set **3D flow kept for viewing** to *High* in More settings → Expert and run again.
