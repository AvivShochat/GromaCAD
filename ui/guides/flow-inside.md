# Flow inside a tube or duct

Use this for anything the fluid flows **through**: pipes, hoses, ducts, nozzles, manifolds, cooling channels. You pick where the fluid goes in and out; Strata fills the inside with fluid and works out the pressure drop and the flow.

## 1. Have a part with a passage

Any hollow part works, e.g. the tube from [Make a bent tube](#tube-sweep). Every opening must be an inlet or an outlet: close any other holes, or pick them as outlets too.

If you have modelled the fluid itself as a solid (the shape of the air or water), that works too: then you pick faces of that solid.

## 2. Set up the simulation

1. Add a **Simulation** tab (**+** → **Create Simulation**) and choose **Flow**.
2. Choose **Inside the part**.
3. **Inlet → Pick**, then click the end face where the fluid goes in. For a tube that is the flat **ring** at its end. Click ✓.
4. **Outlet → Pick**, click the ring at the other end, ✓.
   The inlet shows a blue arrow going in, the outlet a green arrow coming out.
5. Choose the **Fluid** (air, water…).
6. **Set at the inlet**: a **Speed** (m/s) or a **Flow rate** (L/min).
7. Click **Run simulation**.

Strata closes each opening with a lid, takes the space inside as the fluid, meshes it and runs OpenFOAM. It decides by itself whether the flow is smooth (laminar) or turbulent from the Reynolds number.

## 3. Read the result

- **Pressure drop**: how much pressure the pump or fan must supply to push this flow through, in Pa (also mbar and psi).
- **Flow rate**, **Inlet speed**, **Outlet speed**.
- **Reynolds number**: below about 2300 the flow is laminar, above about 4000 turbulent.
- **Loss coefficient K**: pressure drop ÷ (½ ρ v²). Bends, steps and narrow spots raise it. Use it to compare designs.
- **Pumping power**: pressure drop × flow rate, the power the fluid needs (not counting the pump's own losses).
- **In/out mismatch**: should be well under 1 %. If not, run with a finer mesh or more iterations.

The tube turns see-through and the fluid inside is coloured by **pressure on the walls**. Choose **Speed next to the walls** or **Wall shear stress** in the legend. Turn on **Slice** and **Streamlines** to see the flow inside — streamlines start at the inlet.

## More settings

- **Outlet pressure**: 0 means open to the air. Set it if the outlet feeds into something pressurised.
- **Mesh**: coarse for a quick look, fine for numbers you will rely on.
- **Expert**: turbulence model, boundary layers, unsteady flow (start-up, pulsing). See [Flow settings for experts](#flow-expert).

> Tip: to compare two designs, keep the same flow rate and compare the pressure drop.
