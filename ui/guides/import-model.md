# Import a 3D model

You can bring in parts made in other programs or downloaded from the web.

## Which files work

- **STEP (.step, .stp), IGES (.iges, .igs), BREP** keep exact faces and edges. You can sketch on their faces, fillet their edges, shell them and cut holes, just like parts you made in Strata. Use STEP when you have the choice.
- **STL, OBJ, 3MF, PLY** are meshes made of triangles. They become solid parts you can move, cut with Boolean, put in assemblies and simulate. Rounded faces are made of many small flat faces, so fillets and sketches on them don't work well.

## How to import

1. Open a Part Studio.
2. Click **Import** in the toolbar (the arrow into a box), then **Choose file…**. Or just drag the file from your folder onto the Strata window.
3. Set **Units in file**. Most STL files use millimetres. If the part looks 25 times too small, the file is in inches.
4. Choose where it goes:
   - **On Top plane**: centred and standing on the Top plane (good for most parts).
   - **Centered**: its middle at the origin.
   - **As in file**: where the other program put it.
5. Move or rotate it with **Move X Y Z** and **Rotate X Y Z** if needed, then press the green check.

Each body in the file becomes its own part, named after the file. Files with many bodies, like a circuit board with all its chips and pins, come in as one part; change **Bodies** to **Separate parts** to split them. Hover over the Import row in the feature list to see notes, for example if a large mesh was reduced.

## Tips

- Large meshes are reduced to **Max triangles** (60000 by default) so Strata stays fast. Raise it for more detail.
- A mesh with holes in it (not closed) is imported as a surface, not a solid. Repair it in the program that made it, or export it again as a closed mesh.
- The file is saved with your document, so it still opens if you delete the original.
- An AI agent connected to Strata can import models too, with the import_model tool.
