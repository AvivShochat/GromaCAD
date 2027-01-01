# Import a 3D model

You can bring in parts made in other programs or downloaded from the web.

## Which files work

- **STEP (.step, .stp), IGES (.iges, .igs), BREP** keep exact faces and edges. You can sketch on their faces, fillet their edges, shell them and cut holes, just like parts you made in Groma. Use STEP when you have the choice.
- **STL, OBJ, 3MF, PLY** are meshes made of triangles. Groma finds the flat and round faces in them, so you can sketch on them, extrude, fillet and move their faces like on any other part.

## How to import

1. Open a Part Design.
2. Click **Import** in the toolbar (the arrow into a box), then **Choose file…**. Or just drag the file from your folder onto the Groma window.
3. Set **Units in file**. Most STL files use millimetres. If the part looks 25 times too small, the file is in inches.
4. Choose where it goes:
   - **On Top plane**: centred and standing on the Top plane (good for most parts).
   - **Centered**: its middle at the origin.
   - **As in file**: where the other program put it.
5. Move or rotate it with **Move X Y Z** and **Rotate X Y Z** if needed, then press the green check.

## Meshes: turning triangles into faces

The mesh shows right away, and the faces light up as they are found: **blue** is flat, **green** is round. A card below shows how far it is.

- In a hurry, or importing a sculpted figure? Click **Keep triangles** on the card. You can still move, cut and print the part.
- **Color what was found** in the dialog shows the result on the part. Orange areas are still triangles.
- For a 3D scan or a rough mesh, raise **Tolerance** a little to find more faces.
- To make a rounded edge sharp again, use **Reverse fillet**. It works best on STEP files; on a mesh the result is approximate. See [Holes, ribs and drafted walls](#holes-ribs).
- To change the size of a hole or push a wall, use **Move face**. See [Curves, patterns and shaping](#advanced-shapes).

Finely sculpted areas and screw threads stay triangles. Most parts take a few seconds to half a minute; a very detailed one can take a couple of minutes.

> Imported a mesh in an older version? Double-click it in the feature list and choose **Find faces**.

## Files with several bodies

Each body in the file becomes its own part, named after the file. Files with many bodies, like a circuit board with all its chips and pins, come in as one part; change **Bodies** to **Separate parts** to split them. Hover over the Import row in the feature list to see notes, for example if a large mesh was reduced.

## Tips

- Large meshes are reduced to **Max triangles** (60000 by default) so Groma stays fast. Raise it for more detail.
- A mesh with holes in it (not closed) is imported as a surface, not a solid. Repair it in the program that made it, or export it again as a closed mesh.
- The file is saved with your document, so it still opens if you delete the original.
- An AI agent connected to Groma can import models too, with the import_model tool.
