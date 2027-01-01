# Technical drawings

A **Drawing** tab is a sheet of paper with views of a part or an assembly, dimensions and a title block, ready to print
as a PDF or to send as a DXF.

## Make a drawing

1. Click **+** at the bottom left › **Create Drawing**.
2. Pick the **Model** (a Part Design, one of its parts, an assembly or a library item) and the **Orientation** of the
   first view. Leave the two boxes ticked to get the views next to it (top and side) and an isometric view. Click **OK**.
3. The scale is picked so everything fits on the sheet (A3 by default). Change the sheet size, scale and projection
   method, and fill in the title block, with **Sheet and title block…** in the left panel (or double-click the title block).

Views show hidden edges dashed and holes with centre marks. Double-click a view to change its scale, hide hidden lines,
tangent edges or centre marks, or set its label.

## Move around

- **Scroll** to zoom, **middle-drag** or **right-drag** to pan, **F** to fit the sheet.
- **Drag** a view to move it. Views projected from it move along and stay lined up with it.
- Drag dimensions, notes, balloons and the parts list to tidy them up. **Delete** removes the selected item.

## More views

- **Projected view**: click a view, then move to its side and click. Right, left, above and below give the standard views
  (first angle: the view from the left goes on the right; third angle: the other way round). The corners give pictorial views.
- **Section view**: click two points across a view to draw the cut line. The section is placed next to it with the cut
  faces hatched; each part of an assembly gets its own hatch angle. Double-click the section to look the other way.
- **Detail view**: click the middle of the area to enlarge, then click again to set the circle's size. Double-click the
  detail to change the enlargement (2× by default).

## Dimensions and notes

- **Dimension** (**D**): click two points (corners, ends of edges, circle centres), then click where the text goes.
  Move the mouse above or below for a horizontal dimension, to the side for a vertical one, and in between for an aligned one.
  - Click a straight edge to dimension its length; click a second edge before placing for the angle between them.
  - Click a circle for its diameter (an arc gives a radius; hold **Shift** to swap).
  - Double-click a dimension to add a tolerance (`±0.1`, `H7`) or text around the value: `4x <> THRU` (`<>` is the value).
- Dimensions follow the model: change the part and they show the new sizes. One that lost the point it measured turns red.
- **Note**: click where it goes and type. Double-click it to change the text or size.

## Assemblies: balloons and parts list

A drawing of an assembly shows a **parts list** above the title block: one row per different part, with how many there are.
**Balloon** (**B**): click a part in a view, then where the bubble goes; it gets that part's item number.

- **Double-click the list** to choose its columns, such as material, mass or part number.
- What the list says comes from the [parts list](#parts-list) of the assembly. Change materials, order or descriptions there, and the drawing and its balloons follow.

## Export

**PDF** for printing and sending, **DXF** (millimetres, layers for visible, hidden, centre lines, dimensions and text) for
laser cutters and other CAD programs, **SVG** for the web. The buttons are in the toolbar and the left panel.

> AI agents can make drawings too: `create_drawing`, `add_drawing_dimension`, `add_drawing_view`, `add_balloons` and `export_drawing`.
