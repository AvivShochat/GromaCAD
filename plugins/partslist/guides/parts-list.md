# Parts lists

Every assembly can show a **parts list** (a bill of materials): one row for each different part, with how many there are, its size, material and mass.

## Open it

1. Open an assembly and click **Parts list** in the toolbar.
2. The list opens under the 3D view. Drag its top edge to make it taller.
3. Click a row to select those parts in the model. Select a part in the model to find its row.

Equal parts are counted together. A screw in two lengths gets two rows. Hidden parts are counted, suppressed parts are not.

## Choose materials and see the mass

Click a **Material** cell and type or pick one. **Enter** goes to the next row, **Tab** to the next cell. The mass is worked out from the part's volume, and the total is at the top.

- A material that isn't in the list: type its name, then its density.
- Screws, nuts, bearings and other standard parts start with what they are usually made of, in *italics*. Click to change it.
- Masses are for solid parts. A 3D print with infill is lighter: show the **Mass each** column and type what one weighs.

Material, part number and description are kept with the part, so every assembly and drawing that uses it shows the same. In a Part Design, right-click a part and choose **Material and part number…**.

## Arrange the list

- Click a heading to sort. Click again for the other direction. Click **Item** for the original order.
- Right-click a row to move it or to **leave it out of the list**.
- **Columns** picks what shows. **Add a column of your own…** makes one for a supplier, a price or anything else.
- If a Part Design was inserted whole, **Count a whole Part Design as one item** in the same menu puts it in one row.

## Export

**Export** saves the list for Excel, Google Sheets or LibreOffice, or copies it to paste somewhere else.

## On a drawing

A drawing of the assembly shows the same list, and **balloons** use the same item numbers. Double-click the list on the sheet to choose its columns. Export the drawing for a PDF. See [Technical drawings](#drawings).

> AI agents can do all of this: `get_parts_list`, `set_part_details`, `set_parts_list` and `export_parts_list`.
