# Airflow around a part

Like a wind tunnel: air blows past the part and Strata shows the drag, lift and the flow around it. The work is done by OpenFOAM.

1. Add a **Simulation** tab (**+** → **Create Simulation**) and choose **Flow** at the top.
2. Keep **Around the part** selected.
3. Set the **Fluid** (air or water), the **Speed** and which way the air **flows toward** (+X, −Z …).
4. Click **Run simulation**. A medium run takes a few minutes; the panel shows progress and the drag as it settles.

## What you get

- **Drag** and **Lift** in newtons, and the coefficients **Cd** and **Cl**.
- The part coloured by **pressure** (red pushes, blue sucks). Choose Cp, wall shear or y+ in the legend.
- A **slice** of the air coloured by speed. Turn on **Arrows**, **Streamlines** or **Wake shape** under **Show** — see [Looking at flow results](#flow-results).

## Useful settings (More settings)

- **Ground under the part**: for cars and anything on the floor.
- **It spins**: propellers, fans and rotors. Set the rpm and axis; you get thrust, torque, power and efficiency.
- **Mesh**: coarse is quick for trying things; fine is more accurate.

> Tip: thin parts (tubes, blades, sheets) are meshed finer automatically. If a result looks blotchy, try **Fine**.
