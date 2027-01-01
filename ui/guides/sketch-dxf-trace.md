# Use a DXF drawing or a picture in a sketch

## Bring in a DXF drawing

Laser cutting files, outlines from a supplier, a drawing from another program: a DXF becomes normal sketch lines, arcs, circles and curves.

1. Start a sketch (**Shift+S**, then click a plane or a flat face).
2. Click **Import DXF** in the sketch toolbar and choose the file. You can also drop the file on the window.
3. The drawing shows in the sketch before it is added. In the dialog, tick the **layers** you need and check the **units** and the size.
4. Place it with **Right**, **Up** and **Turn**, then press **Enter** or click **Add to sketch**.
5. Dimension it, trim it or extrude it like anything you drew yourself.

Orange marks show ends that touch nothing. An outline with such a gap can't be extruded. Raise **Join ends within** a little, for example to 0.1 mm, and small gaps close.

The lines keep their shape but have no dimensions yet, so they are blue and can be dragged. Add dimensions where you want to change something.

- Texts, dimensions and hatches are left out. The dialog says how many.
- One sketch takes up to 4,000 lines and curves. Leave out layers you don't need.
- DWG files can't be read. Save the drawing as DXF (text, not binary) in the program it comes from.

## Trace a picture

Put a photo, a scan or a hand drawing behind the sketch and draw over it.

1. Open a sketch and click **Picture** in the sketch toolbar. Choose the file, drop it on the window, or paste it with **Ctrl+V**.
2. Click **Set size from a known length**. Click two points whose real distance you know, such as the ends of a ruler, and type that distance.
3. If the picture is crooked, click **Straighten** and then two points along an edge that should be level or upright.
4. Drag the picture where you want it. The corners resize it and the orange dot turns it. **Strength** makes it fainter.
5. Click **Done** and draw over it. The picture stays put while you draw.

Click **Picture** again to move, hide or remove it. It is only shown while the sketch is open and never becomes part of the model. It is saved with the document and in project files.

> Tip: take photos from straight above and from far away, with a ruler lying next to the part at the same height. Close up, a camera bends the edges.

HEIC photos from a phone must be saved as JPG or PNG first. To put a picture on the part itself, use the **Photo** tool.

## With an AI agent

Ask for it in your own words: "import plate.dxf on the Top plane, only the layer Cut" or "put this photo behind Sketch 1, the ruler in it is 100 mm". The agent uses import_dxf and trace_picture.
