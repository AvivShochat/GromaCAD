# Flow settings for experts

Everything below is under **More settings → Expert** in a Flow simulation. Beginners can ignore all of it.

## Mesh

- **Mesh** coarse / medium / fine sets the cell size. Thin parts are refined automatically so there are several cells across them.
- **Surface refinement** (around) or **Wall refinement level** (inside): extra splitting of cells at the part.
- **Boundary layers**: thin cells along the walls for accurate shear and heat transfer.
- **Tunnel size** (around): how far the tunnel reaches upstream, downstream and to the sides, in part lengths.

## Physics

- **Turbulence model**: k-ω SST (default), k-ε, realizable k-ε or laminar. For flow inside, *Automatic* picks laminar below Reynolds 2300.
- **Turbulence intensity** at the inlet.
- **Density** and **viscosity** for any fluid not in the list.
- **Angle of attack** and **yaw** (around): tilt the flow.

## Time

- **Steady** (simpleFoam) finds the settled flow.
- **Over time** (pimpleFoam) follows the flow moment by moment: vortex shedding behind a cylinder, start-up, pulsing. Set the **flow time** and the **max Courant number** (time-step limit). Strata reports mean forces, the lift swing, the shedding frequency and the Strouhal number.

## OpenFOAM directly

- **OpenFOAM files (raw entries)**: text typed here is added to the end of controlDict, fvSchemes, fvSolution, snappyHexMeshDict or transportProperties, so it overrides what Strata wrote. Use it for extra function objects or different schemes.
- **Open case folder**: opens the OpenFOAM case on your PC. Open **case.foam** in ParaView for any view Strata doesn't have.
- **Solver log**: every step Strata ran, with timings.

## On Windows

Strata uses the Windows OpenFOAM build if it works, otherwise OpenFOAM in WSL (Windows Subsystem for Linux). Smart App Control can block parts of the Windows build; Strata notices and switches to WSL by itself.
