# Libraries: screws, nuts and electronics

A **Library** tab keeps the standard parts and models you use again and again. Each model can have **parameters**, so one "Socket head cap screw" covers every size and length.

## Make a library

Click **+** at the bottom left → **Create Library**.

## Add models

- **Standard part**: the first toolbar button. Choose from screws (socket head, button head, countersunk, hex bolt), nuts, washers, heat-set inserts, standoffs, bearings, dowel pins, and electronics (pin headers, circuit boards, LEDs, box components). Sizes follow ISO tables from M2 to M12. Threads are not modelled.
- **Import a model**: a STEP or STL file, for example a board downloaded from the maker. You can also drop the file on the window while the Library is open.
- **Model your own**: opens an empty model with the normal Part Design tools. Add **Variables** for the sizes that should change, then right-click the model → **Parameters…** and tick them. You can give a list of choices (like 10, 12, 16) or leave it open.

## Use them

1. Click a model in the list. Pick its size under the list to preview it.
2. **Make default** keeps those values for new instances.
3. **Insert into assembly** puts it in your assembly. Or use **Insert** in the assembly, where library models are listed under the Part Designs.
4. In the assembly, right-click a library instance → **Change parameters…** to make that one an M4×16 instead of an M3×10. Each instance keeps its own size.

Double-click a model (or click **Edit model**) to change it. Click **Done** at the top of the feature list to go back to the library.
