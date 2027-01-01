# 3D print a part

## 1. Check the part

Click **Check design** in the toolbar. It finds bad geometry before the printer does. For thin walls, use [Check surfaces](#check-surfaces): most printers need walls of 0.8 mm or more.

## 2. Send it to your slicer

A slicer is the program that turns a part into instructions for your printer, such as Bambu Studio, OrcaSlicer, PrusaSlicer or Cura.

1. Click **Export / 3D print** at the top right.
2. Choose **Open in …**. GromaCAD lists the slicers it finds on your computer.

If yours is not in the list, choose **Save as 3MF** and open that file in the slicer. If it can't read 3MF, use **Save as STL**. Both are in millimetres.

With more than one part, select the one you want first, or pick it from the list.

## 3. Lay it on the bed

In the slicer, put the largest flat face down. A part is weakest when it is pulled apart between its layers, so lay long thin parts on their side.

## Good to know

- Holes come out a little small. For a part that has to slide, make the hole 0.2 to 0.4 mm larger than the shaft.
- Overhangs steeper than 45° need supports. A chamfer under an edge often avoids them.
- To see if it is strong enough as printed, run a [strength simulation](#strength): it knows about infill, walls and layers.

AI agents use export_part and open_in_slicer.
