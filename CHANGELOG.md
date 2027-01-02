# Changelog

## Unreleased, for 0.40

- **Designs with Derived parts are no longer rebuilt after every change.** Any change to the project, even moving a tab into a folder,
  built such a design again, in every open window. On a drone with parts from five tabs that took 15 to 50 seconds each time. Now it is
  built again only when a Part Design its parts come from changes, also through another one, and the finished model is kept like that
  of any other design, so it opens at once. (engine/savedmodels.py, ui/js/sources.js, ui/js/state.js, tests/sources.test.mjs,
  tests/derived_rebuild_smoke.py)
- Fixed: after you changed a Part Design that another one derives parts from, the other one could go on showing the old parts.
- Fixed: the moving dots in an airflow picture could stop with an error right at the start. (ui/js/flowviz.js)
- Fixed: moving the mouse over the model before the project was loaded gave an error. (ui/js/main.js)
- Installing an update with Setup while GromaCAD runs is no longer reported as a crash of the engine. (GromaCAD.iss)

## v0.39-dev, "0.39 Experimental" — 2027-01-02
- **Folders inside folders** for tabs. Drag a folder onto another, or right-click it: New folder inside, Move this folder into,
  Take out of. Deleting a folder keeps its tabs and inner folders. Insert parts shows the same folders. Older versions open such
  a project with all its tabs, and show the folders side by side. AI agents: edit_tab move_folder. (ui/js/tabfolders.js,
  tests/tabfolders.test.mjs, tests/tab_folders_smoke.py)
- **The list of all tabs** (next to +) sits on its button. With many folders it floated far above it, over the feature list. It takes
  at most 70% of the window's height and scrolls, and marks the open tab. The menus of + and of folders sit in place too.
- Fixed: the tab right behind a folder could not be put into it.
- **Reverse fillet keeps up with your clicks.** Each click only works on the new fillet, where it used to do all of them again. The
  part shows each fillet gone as soon as it is done, and you can go on clicking meanwhile. On one part with six fillets, one of
  which can't come off, clicking them one by one took 16 seconds of waiting in total instead of 37.
  (engine/unfillet.py, unfillet_worker.py, builder_process.py, ui/js/standins.js, tests/reverse_fillet_engine.py)
- **Following an AI agent stops the moment you click.** When the window was already on its way to the agent's project, a click on
  your own tab came too late and the window went there anyway. (ui/js/projects.js, tests/work_alongside_smoke.py)
- **AI agents know what GromaCAD can do.** The guide for agents was only a page on your computer, which most agents never opened. Now they
  ask for it by topic (holes, variables, drawings, assemblies, simulation...) and learn which tool is made for what. In our test, a
  motor bracket with a drawing took agents 206 and 245 steps with the guide, and 423 and 772 without. A new agent is told to read it with the
  first answer it gets. What it reads first is a short list of the tools by kind of work, so it costs few tokens. (get_guide, engine/guide.py, engine/agentdesk.py, docs/llms-guide.md,
  tests/guide_test.py)
- **What AI agents build follows your variables.** A sketch an agent made with a variable kept a plain number, without a word. Now it
  gets a dimension with the variable in it and follows, as your own sketches do. The few things that can't follow (arc angles, the
  number of sides of a polygon, math curves) are named to the agent. Extrudes, fillets, holes, patterns and the other features can be made
  with a variable right away, where the agent had to make them with a number first. Sketches also follow when no window is open, and
  a revolve's axis moves with its line. (engine/live.py, engine/sketchsolve.py, tests/follow_variables_engine.py, tests/sketch_follow.test.mjs)
- **AI agents hear what an update brought.** An agent that used GromaCAD before an update gets a few lines on what it can do now, with its
  first answer after it. (engine/agentnews.py, tests/agent_news_test.py)
- **Drawing dimensions stay on their points.** After a change of the model a dimension could jump to another point nearby and show a
  wrong size without a warning, in drawings made by hand too. Now it finds its own point again, however far it moved. When that can't be
  told for certain, it turns red and the Problems list says so: **Keep it** accepts where it is now. In drawings from before, a dimension
  that isn't exactly on a point any more asks once. (plugins/drawings/engine/anchors.py, tests/drawing_anchors_test.py)
- **Balloons, section lines, detail circles and note arrows go along** with the hole, edge or part they were put on. They stayed at the same
  spot of the sheet's view, so after a change of the model a section could miss its hole. When one can't be placed for certain it
  turns red, with **Keep it** in the Problems list. In older drawings they start to follow the next time something is added to the drawing.
  In very large views (over 1,500 corners) they stay where they are, except balloons, which stay with their part.
- **Fixed: a plate with holes could turn into a small disc.** After a big change of a sketch, by a variable or by hand, an extrude could
  silently take another area of the sketch, such as the inside of a hole. Features now know their area by the lines and circles round it,
  however far it moves. This goes for every feature made from sketch areas, and for older projects from their next change on. When the
  lines round an area are deleted, the feature says so and doesn't take the next hole. (engine/areas.py, ui/js/areas.js,
  tests/areas_test.py, tests/areas.test.mjs)
- **Antigravity in Connect an AI agent.** One click on Add covers Google's Antigravity app, its code editor and its command line. Gemini CLI,
  a different app that shares a folder with it, is no longer shown as found when only Antigravity is there. (engine/server.py,
  tests/codex_setup_test.py)
- Fixed: a plane an AI agent made with a negative offset went to the wrong side when the offset got a negative variable later.
- For plugin makers: plugin API 1.4, number fields of agent tools that take variables (`NUM` and `num`, docs/PLUGINS.md).

## v0.38-dev, "0.38 Experimental" — 2027-01-02
- **Work on while AI agents work.** Your window no longer jumps to the project or tab an agent is working in. Open and build what you
  like meanwhile. Several agents can work at the same time, each in its own project.
  - A dot on a project's tab shows where an agent is. Click it to go there, or to follow the agent as it works.
  - Agents take their pictures in a view of their own. They still show you something when you ask them to.
  - You and an agent can change the same project at the same moment: both changes are kept. Ctrl+Z takes back your step and
    leaves what agents did in other tabs.
  - A long step of an agent no longer holds up your edits or other agents. In our test another project's edit waited 9 seconds
    for a 10 second step before, and under half a second now. Computers with one core or little free memory still take turns.
  - AI agents: show_user on set_view, select, play_motion, show_comment and run_window_command. (engine/agentdesk.py, engine/docmerge.py,
    engine/builder.py, ui/js/background.js, tests/work_alongside_smoke.py, side_by_side_engine.py, docmerge_test.py)
- **Tabs for your open projects** in the top bar. Each keeps its view, tab and undo steps, and they are there again after a
  restart. Alt+Page Up / Page Down go through them, Alt+W closes one. (ui/js/projects.js)
- **Easier to look at and to find your way in**, after a design review of the whole app.
  - Finished parts look solid: a sketch hides once a feature uses it, and the planes hide once there is a part. Point at one in the
    list to see it, or click its eye to keep it shown. (showUsed on a sketch, state.js)
  - The toolbar fits small windows. What does not fit is under **More**, and the tool search is always there. It lists matching
    tools, menu entries and guides as you type. (ui/js/toolbar.js, toolsearch.js)
  - **Export / 3D print** is a button in the top bar, with 3MF added to the formats, a message that says what was saved, and a guide.
    AI agents: format "3mf" in export_part. (ui/js/exportmenu.js, engine/threemf.py, ui/guides/print.md)
  - After a sketch the view turns back to 3D. Extrude and Revolve take the area by themselves when there is only one, and the green
    check waits, and says why, until something is picked.
  - Edges you point at or pick are thicker. Hints and errors are easier to read, and hints in empty panels are buttons.
  - Simulation scrolls to its progress and results, and the legend shows the safety factor. After Insert the view zooms out when
    something lies outside it.
  - **Open an example** on the welcome card: a bracket with an assembly and a simulation. (ui/examples/bracket.json)
  - Small fixes: the size label no longer covers the box you type in; Undo in the toolbar works while drawing; Esc closes every
    box; the chosen option is always highlighted; a number that can't be used says why; "N" sits inside the force box; the boxes for
    the base views of a drawing; the run icon; a clear message when the engine stops; opening a sketch shows all of its picture.
  - Tests: tests/design_smoke.py.
- **Reverse fillet takes off more fillets.** In a sample of fillets on public parts, 102 of 127 now come off on STEP
  files (65 before) and 65 of 96 on meshes.
  - A fillet that runs into a curve comes off: the corner carries on straight from the end of the curve.
  - Also fillets with a chamfer around their end, and ones that other fillets run into (the corner may end flat there).
  - An awkward edge elsewhere on the part, or one fillet that can't come off, no longer stops the others.
  - A fillet where the kernel hangs is given up after about 20 seconds instead of 45, and the next ones are still tried.
  - Still hard: free-form fillets along curved edges, and crowded or ragged spots on meshes.
    (engine/unfillet.py, tests/reverse_fillet_engine.py)
- **Exact surface areas and centres of mass** on freeform parts, in Measure, for sketch areas, in Groma Script and for AI agents. They were up to 1 %
  off on parts with spline faces or outlines, as volumes were before 0.33. Nothing changes on other parts.
  (engine/volume.py, tests/volume_engine.py)
- **Linux and Mac: an older copy no longer opens instead of the new one.** When GromaCAD from another folder, or the version from before an
  update, is still running in the background, starting GromaCAD asks, closes it and opens the right one. If the new copy has no
  designs yet, those of the other one are copied into it; the originals stay. Windows has had this since 0.34.
  (scripts/gromacad, engine/othercopy.py, tests/launcher_test.py)
- **Linux: an AI app you allowed is no longer asked about again** when it happens to close a file at that moment. (engine/caller.py)
- AI agents: create_tab refuses a tab type that doesn't exist and names the ones that do. It made an assembly tab before.

## v0.37-dev, "0.37 Experimental" — 2027-01-01
- **One window after an update (Windows).** When GromaCAD is open while Setup installs over it, that window continues in the
  new version and no second one opens. Also when you update from an older version. With no window open, a new one opens as before.
  (Groma.vbs, scripts/show-window.ps1, .github/workflows/windows-setup.yml)

## v0.36-dev, "0.36 Experimental" — 2027-01-01
- **More ways to point in Comments.**
  - An × on each selected item takes it out of the selection.
  - **Brush** over an area of a part, for example where a seam should go, or draw a **Line** on it. It goes round edges and over
    curved faces, and stays on the surface when the model changes.
  - **Draw on picture**: arrows, circles, pen and words on a picture of the view, or on the picture of a comment you already wrote.
  - AI agents get the faces and points under the paint, what your arrows point at, and the picture with your drawing. They can mark
    a place on a part for you in the same way.
- **Comments are conversations now.** When the AI has finished, or asks something, the comment moves to "For you to look at". You
  mark it done, or write back and it is the AI's turn again. The AI no longer marks comments done itself.
  - (ui/js/commentpaint.js, ui/js/paintmath.js, ui/js/inkpad.js, answer_comment status finished / question / note,
    tests/comments_mark_smoke.py)
- **"Preview" versions are now called "Experimental"**, so it is clear they are less tested than the stable version. Shown on the
  download page, in release titles, in Setup and in the app. Tags still end in -dev. The warnings about GromaCAD as a whole
  now say "early software".
- **About GromaCAD shows your version** at the top (☰ › About GromaCAD…), also without internet.
- **DXF drawings in sketches.** Import DXF in the sketch toolbar, or a DXF dropped on the window, brings a 2D drawing in as
  lines, arcs, circles and curves you can dimension, trim and extrude. Choose its layers and units, place and turn it, and see
  it before it is added. Small gaps are closed, double lines dropped, dashed lines become construction lines, and ends that
  meet nothing are marked. Texts, dimensions and hatches are left out. DWG files are not read. AI agents use import_dxf.
- **Trace a picture.** Picture in the sketch toolbar puts a photo, scan or drawing behind the sketch. Set its real size from a
  known length, straighten it, move, turn and fade it. It shows while the sketch is open and is saved in the project file.
  What a phone hides in its photos, such as where they were taken, is not kept. AI agents use trace_picture.
- Sketches with thousands of lines stay quick to drag and draw in.
  - (engine/dxf.py, engine/splinemath.py, engine/agentsketch.py, ui/js/sketchdxf.js, ui/js/sketchpicture.js, ui/js/solver.js,
    tests/dxf_test.py, sketch_trace_smoke.py, sketch_trace_agent.py, sketch_dxf_engine.py)
- Files and downloads that AI agents ask for are checked more strictly, also for DXF drawings and pictures to trace.
  (engine/safeurl.py, engine/agentsketch.py, tests/agent_security_test.py)
- **Edit a part inside its assembly.** Right-click a part in an assembly and choose **Edit in place**. The rest of the assembly
  stays around it, see-through, and you can use its faces, edges and corners: sketch on a neighbour's face, copy its hole
  with Use, extrude up to it, take a plane, direction or axis from it.
  - The part follows when the **shape** of a neighbour changes. When the assembly **moves**, the part keeps its shape; the panel
    says which neighbour moved and **Update positions** refits it.
  - Two parts can't be fitted to each other; the app says so when you try.
  - AI agents: edit_in_place, then 'around:<instance>' wherever a tool takes a part. Guide under **?**.
  - (engine/incontext.py, ui/js/fits.js, ui/js/fitmath.js, tests/fits_engine.py, fits_fields_engine.py, fits_smoke.py, fits_twin.test.mjs)
- **Nothing waits for a project that is still opening.** The menu and help open at once even when the engine is busy or the
  computer is low on memory; recent documents are filled in when they arrive. Opening another document or a live demo stops
  the builds of the one you left, so it starts right away. Very large assemblies stay easier to use while their parts arrive.
  (ui/js/later.js, tests/opening_smoke.py)
- **Choose what AI agents may change without asking.** New under **☰ › AI agent permissions…**: ask before every change, ask
  before big steps (new projects, deleting, files), ask only about files, downloads and other programs (how it starts), or allow everything. Or choose for each kind of change. A question can be answered with **Allow for an hour**.
  - **Each AI app is asked about by itself**, with the program that is really asking and where it is. Apps you allowed are
    listed, can have their own setting, and can be removed. An app you allowed in 0.35 is asked about once more.
  - AI agents can't change these settings or answer for you. Importing a DXF or a picture to trace from a file on your
    computer now asks too, and so does downloading a model or picture from the internet.
  - (engine/permissions.py, engine/caller.py, ui/js/permissions.js, tests/agent_gate_test.py, caller_test.py, agent_allow_smoke.py)

## v0.35-dev, "0.35 Preview" — 2027-01-01
- **You decide whether AI agents may use GromaCAD.** The window now asks the first time an AI agent wants to control
  GromaCAD on this computer. Allow is remembered and covers all AI agents on it. It asks again each time before an agent does something outside your designs — saving a file on your
  computer, opening your slicer, or reading a file you didn't give it. Normal modeling and viewing keep working.
  If no GromaCAD window is open, those outside-your-designs actions are declined until you open one. In server
  mode GromaCAD doesn't ask: it trusts whoever signs in with the access code or an agent key, and AI agents on the
  server's own computer.
- **Each AI agent can have its own key (server mode).** In **Connect an AI agent** you can give an agent its own
  access key, shown once, and remove just that agent later without signing the others out. The shared access code
  still works.
- **AI agents and shared projects stay with safe content.** A download an agent asks for (importing a model, the
  Photo tool) is limited to the public internet, and a simulation's expert settings are kept to plain settings, so
  opening a project someone sent you can't do more than show and rebuild its model.

## v0.34-dev, "0.34 Preview" — 2027-01-01
- **Fixed: after installing on Windows, an older copy could open instead.** When another GromaCAD from a different folder was
  still running in the background (an AI app connected to it keeps it running), the new one opened a window onto it. Setup
  and the shortcut now ask, close the other copy, and bring its designs along if the new one has none. The originals stay where they are.
  (Groma.vbs, scripts/packaging/GromaCAD.iss, tested by .github/workflows/windows-setup.yml)

## v0.33-dev, "0.33 Preview" — 2027-01-01
- **Parts lists for assemblies.** The new **Parts list** button opens a table under the model: every different part with its
  number, count, size, material and mass, and the total mass. Type a material, part number or description right in the table,
  sort it, leave parts out, or add columns of your own such as Supplier. Screws, nuts and bearings come with their size,
  standard and usual material. Click a row to see its parts in the model, and the other way round.
  - **Export** to Excel or CSV, or copy it. Drawings show the same list with the columns you choose, and balloons keep
    pointing at the right number when the list changes order.
  - Right-click a part in a Part Design for **Material and part number…**. Every assembly that uses the part knows them.
  - AI agents: get_parts_list, set_part_details, set_parts_list, export_parts_list. New guide: Parts lists.
  - For developers: plugins/partslist, tests/partslist_engine.py, tests/partslist_smoke.py. Plugin API 1.3: `MATERIALS`,
    `part_size`, `find_asm`, `studio_parts`, `config_*` in groma_sdk. Rebuild results have each part's exact `size`.
- **Exact volumes and masses.** Parts with spline outlines or freeform faces showed a volume, and so a mass, that was up to a
  few percent off. Measure, parts lists, drawings, cut lists, overlaps and AI agents now all use the exact volume.
  (engine/volume.py, `part_volume` in groma_sdk, tests/volume_engine.py)
- **Fixed: Use on a rounded edge drew a full circle** in a sketch on the same part. It now draws just the arc. A length field
  takes the radius of a picked rounded edge, as it was meant to, instead of the diameter. (tests/arc_edges_smoke.py)
- **Fixed: black lines all over an imported mesh** after cutting a hole through it. Only the edges of the hole are drawn now.
  (tests/mesh_faces_engine.py)
- **Check surfaces: see in colour what is too thin, too steep or not smooth.** A new button beside Check design. **Thickness**
  marks every wall thinner than you allow in red (0.8 mm to start with, for 3D printing) and lists the thin places; **Draft**
  shows faces that would stick in a mould; **Smoothness** shows zebra stripes or how tightly the surface bends, and finds edges
  that are almost but not quite smooth. Point at the part to read the value there. There is a guide under **?**.
  - AI agents: `check_surfaces`, and `surface_check` in `screenshot` for the picture.
  - (engine/surfacecheck.py, ui/js/surfacecheck.js, /api/check/surface, tests/surface_check_engine.py, tests/surface_check_smoke.py)
- **Frames from standard beams.** Draw the lines of a frame, pick a profile, and every line becomes a beam: square,
  rectangular and round tubes, angles, channels, I-beams, aluminium slot profiles, bars, timber, or a profile you sketch.
  Edges of parts work too. Corners are mitred or one beam runs past the other; click a corner to change only that one.
  Beams that meet another beam or part end on its face, and tubes that meet a round tube are shaped to fit it.
  - **Cut list**: every piece with its length, the angles to saw and its weight, and how many bars to buy and how to cut
    them. Save it as CSV.
  - AI agents: add_frame, get_cut_list, list_beam_profiles. Guide: **?** > Frames from standard beams.
  - For developers: a feature can note facts about a part (`set_part_info`). (plugins/frames, tests/frames_test.py,
    tests/frames_engine.py, tests/frames_smoke.py)
- **Reverse fillet.** Click a rounded edge and it turns sharp again: the faces beside it run on until they meet. For models
  that weren't drawn here, such as STEP files. One click takes the whole edge, a smaller fillet around it is put back along
  the new corner, and "Also every fillet they connect to" clears everything connected. If a corner can't be made sharp, it
  says why and the part stays as it was.
  - Mainly meant for STEP files. On meshes (STL, OBJ, 3MF, PLY) the result is approximate and some corners may not work.
  - AI agents: reverse_fillet. Engine: engine/unfillet.py, in a helper process (unfillet_worker.py) that is stopped when a
    fillet takes too long. Tests: tests/reverse_fillet_engine.py.
- **Show your AI what to change, without screenshots.** Select something and say "make this thicker": a connected AI agent reads what
  is selected, and it stays selected through the change, so "a bit more" works too.
- **Comments.** Press M, select faces, edges, parts, features or sketch items, and write what should change. Each comment gets a
  numbered pin and keeps a picture. They need no internet and no AI running: later, tell your AI to work through them. It makes the
  changes, answers under each comment and marks it done. Pins follow the model, and say so when what they were on is gone. Comments
  are saved in the document and in project files. Ones from someone else's file are marked, and the AI asks before acting on them.
  - New agent tools: list_comments, get_comment_picture, answer_comment, add_comment, edit_comment, delete_comment, show_comment.
  - (ui/js/comments.js, ui/js/commentmath.js, engine/comments.py, engine/commenttools.py, tests/comments_smoke.py, tests/comments.test.mjs)
- **Photos and logos on parts.** The new Photo tool puts a PNG, JPG, WebP or SVG on a face: as a relief for 3D printing
  (shades become heights), as a sharp cut-out for logos and line art, or just as a picture on the surface. Raise it or engrave
  it. It rolls around cylinders and cones or goes on straight, on free-form faces too. Drag it on the model to move it, pull a
  corner to resize it, turn it with the orange dot. Drop a picture on the window to start. See-through parts of a PNG stay
  empty, "Dark is high" makes a lithophane. The picture is saved in the project file. AI agents use add_photo.
  - A picture rolled all the way round leaves a small gap at the back. Patterned or mirrored copies keep the relief, not the colors.
  - (plugins/photos, engine/gridmesh.py, ui/js/pictures.js, plugin API 1.2.0, tests/photos_engine.py, photos_smoke.py, photos_agent.py)
- **AI agents can work the window too.** An agent can now open tabs, turn and zoom the view, pull an assembly apart, cut it open,
  hide and show things, select and highlight, play a mechanism, press any toolbar button, undo and redo. It also sees what you
  have selected, so "round this edge" works. A dialog or sketch you have open is left alone, and with several windows open it
  uses the one you touched last. Tools: get_view, set_view, select, set_visibility, play_motion, run_window_command,
  list_window_commands.
  - Agents can also insert derived parts (derive_parts), rename documents, rename, sort, copy and delete Library models, reorder
    tabs, bring back deleted pattern copies, and stop saving to a project file.
  - A test now fails when a button, shortcut or menu entry has no agent tool (tests/agent_parity_test.py).
  - The exploded view stays apart when the document changes while it is open.
  - (engine/agentview.py, engine/windows.py, ui/js/agentview.js, ui/js/ticker.js, /api/ui/answer, tests/agent_view_smoke.py)
- **Features GromaCAD doesn't have: an AI agent can add them, and so can you.** The new **Custom features** button in the Part
  Design toolbar holds features written in Groma Script, a small safe language. They have a dialog with a live preview,
  rebuild like any other feature, and can be used by you and by the agent, in every document. Three examples come with it:
  Airfoil wing (NACA sections with chord, thickness, camber, sweep and twist), Coil spring and Bolt circle.
  - **See how a shape is made.** The dialog lists the build steps (Airfoil points, Root section, Tip section, Wing); click one
    and the model shows it. **Show the code** opens the script in a tab, where you can change it.
  - **Tools, not one-off shapes.** What an agent adds is checked first: it has to build, every input has to change the model,
    its build has to be in steps, and long tables of fixed numbers are refused without a reason.
  - Write your own, save it for all documents, and export or import it as a file. Guides under **?**.
  - New in Groma Script: `step`, `sweep`, `path`, `helix` and smooth outlines (`spline`).
  - (plugins/custom-features, engine/featlang.py, plugin API 1.2, agent tools get_feature_language, list_custom_features,
    get_custom_feature, create_custom_feature, add_custom_feature, remove_saved_feature; tests/custom_features_agent.py,
    tests/custom_features_ui_smoke.py)
- **Security: only GromaCAD's own window and your own programs can use the engine.** Requests made by other web pages open in
  your browser are refused, and other sites can't show GromaCAD inside their pages. AI apps, scripts, the phone viewer and
  server mode work as before. (engine/remote.py foreign(), tests/own_page_only_test.py)
- **Nothing gets stuck any more.** Building happens beside the app, so menus, help, tabs and saving answer at once, however
  heavy the model is. (Before, one fillet of a plate with 900 holes froze everything for almost a minute.) Closing or
  reloading a window in the middle of a build no longer makes the next one wait.
- **You see what is being built.** A line at the top says what the app is doing, how far it really is and for how long, with
  a **Stop** button; the feature list ticks along, and the edges being worked on light up. A new part appears as it is built
  and fills up with finished faces. A feature you stopped is marked; change it, or right-click it and choose **Build again**.
- **STEP and IGES files show right away**: first all their edges, then the finished faces, then the part.
- Checks, exports, measurements, drawings and updates show their progress too, and can be stopped.
- Fillets and chamfers of hundreds of edges take about half as long.
  - For developers: the rule and how to follow it are in docs/ARCHITECTURE.md, "Always show what is happening". Plugin API
    1.2: `report_progress`, routes with `geometry=True`, `engineFetch`. Tests: tests/always_answers_engine.py, tests/waits.test.mjs.
- **Help covers the new tools.** New guides under **?**: Holes, ribs and drafted walls; Put parts together; Mechanisms that move;
  Measure and look inside; One part, several versions; Saving, sharing and updates. The guides for importing models and for
  AI agents now describe Find faces, ChatGPT and Codex. (ui/guides)
  - Tables in the guides show all their rows; most were left out, such as the mouse buttons in Getting around Groma.
- **Importing a mesh never holds you up.** The mesh shows right away, and the faces found in it light up as they come: blue
  for flat, green for round. A card below says what happens now and how much of the surface is found. Other Part Designs keep
  updating meanwhile. "Keep triangles" on the card ends the search at any moment, and closing the dialog stops it.
  - Sculpted shapes are recognized in about a second and keep their triangles: a sculpt of a million triangles comes in after
    about 25 seconds instead of 9 minutes. "Keep triangles" is much faster too, and damaged meshes no longer hang.
  - If the geometry kernel stops on a mesh, only the import is affected: it comes in as triangles.
  - (engine/meshjobs.py, engine/mesh_worker.py, ui/js/meshlive.js, /api/mesh/live, tests/mesh_live_engine.py)
- **STEP files keep their colors.** The installed versions lacked FreeCAD's material cards, so colored STEP parts came in
  grey. (scripts/packaging/build_runtime*.py, tests/step_colours_engine.py)
- **Selecting a plane no longer breaks the Measure panel.** Picking Top, Front, Right or a plane of your own raised an error,
  so the panel stayed as it was. With a face or point picked too, it shows the distance to the plane again.
- **Something to see while parts are built.** An assembly shows a box in place of every part right away, and each real part
  as soon as it is ready, quickest first. After an update that builds shapes in a new way you see the parts as they were
  last time, faded, instead of boxes. A Part Design that takes long is shown growing, feature by feature. The note at the
  top says how far it is ("Building parts: 43 of 60 ready", "Building Fillet 3, 14 of 40"). None of these stand-ins can be
  picked, mated or measured, and the view now fits everything from the start instead of jumping.
- **Updating GromaCAD no longer rebuilds your projects**, unless the update changes how shapes are built. (Before, any
  change in the app did.) The first update to this version still rebuilds once.
- **Big assemblies are lighter to draw**: with more than 60 parts, each part is drawn as one piece instead of one piece per
  face and edge.
  - (ui/js/standins.js, ui/js/viewport.js bigGeometry, engine/savedmodels.py, /api/regen/progress, /api/regen/look,
    tests/standins_smoke.py)
- **The open tab is ready first.** Opening a document builds the tab you see right away; the other tabs are built after it,
  a few at a time, by helper processes that give way to the window and the engine. A small note at the top says how many
  are left. Open a tab that isn't built yet and it goes first; an assembly gets its own parts first. In a test document
  with 60 Part Designs the open one can be edited after about 1.5 s, on two cores too (it was 5 s, and 16 s on two cores).
  - Insert parts lists designs that are still being built and fills in as they arrive.
  - (ui/js/state.js "what is built when", engine/buildpool.py slots, tests/open_tab_smoke.py)
- **An opening screen.** GromaCAD shows its name and "Made by Aviv Shochat" while a window opens; the start card and About say it too.
- **Imported meshes can be edited.** Importing an STL, OBJ, 3MF or PLY now finds the flat and round faces in it (cylinders,
  holes, countersinks, balls, fillets), so you can sketch on them, extrude, move or fillet them like on any part. The dialog
  says how many were found and how closely they fit, and "Color what was found" shows it on the part. Smooth blends become
  curved faces; finely sculpted areas stay triangles. "Tolerance" helps with scans and rough meshes. Imports made before keep their triangles: edit one and choose
  "Find faces" to switch it over.
  - Dense meshes come in much faster, and a mesh whose parts touch along an edge or that is hollow inside becomes proper solids.
  - Fillets along curved edges, fillets around tight corners, flat chamfers and flat walls next to fillets each become one face.
  - Smooth areas where fillets run together become curved faces instead of triangles or many small pieces.
  - Finding the faces of a very dense mesh (60,000 triangles, 800 round faces) takes about half the time it did at first.
  - AI agents: import_model has `faces` and `tolerance`. Engine: engine/meshfaces.py. Tests: tests/mesh_faces_engine.py.

## v0.32-dev, "0.32 Preview" — 2026-12-31
- **One-click OpenFOAM on the Mac.** The flow settings now have **Set up OpenFOAM** on macOS too: it downloads the free OpenFOAM
  app (https://github.com/gerlero/openfoam-app, about 270 MB), checks it, puts it in ~/Applications and starts it once. No
  Homebrew, Terminal or password. Macs with an Apple chip need macOS 14 or later, Intel Macs macOS 13 or later; older ones say so
  instead of offering the button. An OpenFOAM app installed by hand or with Homebrew is found by itself.
  Engine: engine/openfoam_mac.py. Tests: tests/openfoam_mac_test.py (stand-in app) and tests/openfoam_mac_real.py (GitHub's
  Macs, .github/workflows/mac-openfoam.yml).

## v0.31 — 2026-12-31 (stable)
Everything in 0.30 Preview, v0.29-dev.2 and v0.29-dev.1 below, now on master, plus:
- **Updating from v0.28 keeps the plugins.** The updater in v0.28 and v0.29-dev doesn't know the plugins folder and left it out,
  so Drawings, Sheet metal, Libraries and Generative would have been missing after an update. The plugins now also travel inside
  engine/ and are put in place at the first start.
- **Each stable release is tested as an update**: v0.28 is installed on Windows, Linux and macOS, designs are made in it, it
  updates itself, and every part must come out the same (.github/scripts/update_check.py).

## v0.30-dev, "0.30 Preview" — 2026-12-31
- **Every release has its own number.** Previews are no longer v0.29-dev.1, v0.29-dev.2: this is 0.30 Preview (tag
  `v0.30-dev`), the next release is 0.31, and stable versions have no label. A preview is never offered an older stable version.
- **Releases are built and published in one step** for Windows, Linux and macOS (.github/workflows/release.yml).
- **The download page offers both versions**: the stable one first, the develop preview below it, for each system.
  `install.sh` with `GROMA_DEVELOP=1` installs the newest develop build on Linux and macOS.
- **Fixes.**
  - Flat faces that the kernel stores as free-form surfaces, such as the sides of a loft between two squares, count as
    flat: sketch on them, extrude them, or mirror and split with them.
  - Closing or reloading the window while the engine is answering no longer opens an error report in the next window.
  - Adding Groma to an AI app on Linux or macOS keeps that app's settings file as private as it was, and keeps a link a link.
  - The Windows build's tests find the bundled plugins again. Tests: tests/closed_window_test.py, tests/codex_setup_test.py,
    tests/advanced_shapes_engine.py.
- **Advanced shapes.**
  - **3D curves**: Curve through points (picked or typed), Project curve (onto faces, or from two sketches) and
    Intersection curve. Sweep along them, guide a loft or place copies on them.
  - **Loft** takes guide curves, and can leave an end square to the profile or tangent to a part. **Sweep** has twist
    and a scale at the end.
  - **Patterns and Mirror repeat features** (holes, cuts, bosses), not only whole parts. Linear pattern has a second
    direction, and there are new Curve, Sketch and Fill patterns. Click a dot in the 3D view to skip a copy.
  - **Move face** pushes, slides or turns faces of any part, imported models too; it also moves and resizes holes.
  - **Thread** cuts a real metric thread (M1.6 to M64 or your own pitch) into a rod or hole, with clearance for printing.
  - **Wrap** raises or engraves a sketch on a cylinder, cone or any other face.
  - A dialog field that takes points accepts the corners of parts.
  - AI agents: curve_through_points, project_curve, intersection_curve, curve_pattern, sketch_pattern, fill_pattern,
    move_face, thread, wrap; linear_pattern, circular_pattern and mirror take `features`; sweep and loft have the new options.
  - Engine: engine/advanced.py and engine/skin.py; dialogs: ui/js/advanced.js. Tests: tests/advanced_shapes_engine.py
    (real kernel), tests/advanced_shapes_smoke.py (browser), tests/advanced_shapes_agent.py (agent tools, running engine).
- **Hole.** Simple, counterbore and countersink holes for a metric screw (M2 to M20, close / normal / loose fit),
  tapped (drilled for the thread; the thread is not modelled) or any custom size. Pick sketch points, circles or round
  edges; one Hole can make many. Through all, blind (drill tip or flat bottom) or up to next. Shift+H.
- **Extrude end options.** Up to next, up to face (flat or round, with a "stop short by" distance), a second direction with
  its own end type, a start offset, and draft (walls that lean in or out).
- **Draft** leans side faces about a neutral plane, round corners and hole walls included. **Rib** fills a thin wall from
  an open sketch line up to the part's walls, in the sketch plane (a gusset) or square to it (stiffeners in a tray).
- **Variable-radius fillet**: a start and an end radius along each edge, with a drag arrow at both ends.
- Agent tools for all of it: `hole`, `draft`, `rib`, `extrude` (up_to_next, up_to_face, second, start_offset,
  draft_angle) and `fillet` (end_radius). Tests: tests/part_tools_engine.py and tests/part_tools_smoke.py, both in CI.
- **The first open is faster too.** Part Designs that were never built are now built side by side on several processor
  cores, straight in full detail (engine/buildpool.py). The helpers stop 45 s after the last one is done. One core
  stays free for the window, and a computer with two cores or little free memory gets fewer helpers or none.
  GROMA_BUILD_WORKERS sets the number (0: off).
- **Preparing the 3D view takes about 25% less time**, with the same triangles and shading (engine/regen.py, numpy).
- **The overlap check only runs when you ask for it.** It used to run by itself after every edit an AI agent made (Part
  Designs up to 25 parts, assemblies up to 20). Now it runs from Check design, from Check collisions in Animate, or
  when an agent is asked for it (check_design with `overlaps: true`; its answer says `overlaps_tested`).
- **Faster overlap checks in assemblies.** The same two parts in the same position to each other, like a bolt in each
  hole, are tested once, and moving a whole group tests nothing again. (tests/overlap_repeats_engine.py)
- **Documents open without rebuilding.** A Part Design that was built before is read from disk instead, in full
  detail: a test assembly of 60 Part Designs and 500 parts opens in about a second instead of 26. Models are kept in
  documents/_built (at most 300 MB; the ones used longest ago go first) and are only used while the features, imported
  files, FreeCAD and GromaCAD's own code are the same, so an old result is never shown. The shapes needed for editing
  are built in the background when you open a Part Design's tab. Part Designs with Derived parts or errors are still
  rebuilt. Deleting the folder is safe; GROMA_SAVED_MODELS=0 turns it off. (engine/savedmodels.py)
- **Big assemblies no longer get stuck opening.** Each Part Design that arrived made the window ask again for all the
  missing ones, which restarted the rebuilds already waiting: after 95 s, 4 of 60 were there. Each is now asked for
  once, parts used many times share their drawing data, and only what changed is redrawn.
- **Sketch fillet and chamfer.** Click a corner (Shift+F / Shift+C), or the two lines or arcs that make it, and type
  the size. The next corners get the same size and follow the first one's dimension. Select a whole shape first and
  the tool does all its corners. Chamfers can have equal distances, two distances, or a distance and an angle. Sizes
  you gave the shape stay corner to corner, so a 100 mm plate stays 100 mm when its corners are rounded. Lines that
  cross or stop short of each other are cut or extended to the corner. (ui/js/sketchcorners.js)
- **Sketch text** (Shift+T). Letters to extrude, engrave or cut through, with a live preview while you type. The whole
  text is one area to pick, and its holes (O, A, 8) are real holes. Its box can be dimensioned and constrained like
  any rectangle; the height is that of a capital letter. Uses the TrueType fonts of the computer plus three that come
  with GromaCAD: Heebo regular and bold (Latin and Hebrew) and a stencil font for cutting letters out of sheet.
  Hebrew runs right to left. The outlines are stored in the document, so it looks the same without the font.
  (engine/textoutline.py, ui/js/sketchtext.js)
- **Better sketching.** Type an exact size while drawing a line, circle or rectangle ("60, 40" and Enter). A dimension
  of something already fixed is added as a reference, in brackets, instead of being refused; right-click a dimension to
  switch it. The sketch dialog says whether the sketch is fully defined and how much is still free. New: circle through
  3 points, aligned rectangle, polygons with their sides on the circle, tangent between two arcs or circles, two lines
  in line with each other (Coincident), Concentric with a point.
  - Trimming or extending a dimensioned line no longer keeps its old length, which made the sketch jump at the next
    drag. A line snapped onto a spline or ellipse no longer gets a constraint the solver cannot follow.
  - A size typed the moment a dimension is placed is no longer lost on a slow computer.
  - Agents: `text`, `fillet` and `chamfer` in create_sketch / update_sketch.
  - Tests: tests/sketch_corners.test.mjs, sketch_agent.test.mjs, sketch_text_engine.py and sketch_corners_smoke.py, all in CI.
- **Linux and Mac: technical drawings work in the installed app.** Their bundled FreeCAD was trimmed before drawings
  existed and had no TechDraw, so every view failed (Windows was fixed in v0.29-dev.2). The Linux package is now built
  and checked by .github/workflows/linux-build.yml like the other two: a drawing is made and exported on the trimmed
  copy and on the installed one.
- **Drawings on the phone.** The phone viewer lists a document's drawings next to its Part Designs and assemblies and
  shows the sheet: one finger moves it, a pinch zooms, a double tap fits. View only. A plugin can add its own kind of
  sheet there with a `ui/phone.js` (docs/PLUGINS.md). Test: tests/phone_drawing_smoke.py.
- **Measure: hover ΔX, ΔY or ΔZ to see what it measures.** The model shows the way between the two points along the axes,
  with the hovered part thick, in its axis colour and labelled. Also for a point's or a circle centre's X, Y, Z (from
  the origin), a part's size and the span of several picks.
- **Patterns of parts in an assembly.** Right-click a part (or select it and use the toolbar) for a linear or circular
  pattern: pick an edge or face for the direction, or X, Y, Z. The copies are held to the first part and move with it.
  - The pattern is one row in the Mates list: double-click to change the count or spacing. A deleted copy stays out;
    Bring back deleted copies undoes that. Deleting the first part leaves the copies where they are.
  - Agents: pattern_instance makes, changes and removes them; get_assembly lists `patterns`.
- **Duplicate** in a part's right-click menu puts a free copy next to it.
- **Exploded view** in the assembly toolbar pulls the parts apart along the mates that hold them, with a slider. Only the
  picture changes. (ui/js/asmpattern.js, tests/pattern_smoke.py)
- **Simpler setup.** Getting from the download to a first part takes fewer steps.
  - Windows Setup has two pages before it installs (folder, options) instead of four; updating shows only the options.
    The licence and summary pages are gone, and it asks about FreeCAD only when the computer already has one to use.
    A failed engine download can be tried again without losing the copy that is installed.
  - A new install opens with a start card: watch a first part being made, start a sketch, or open a .groma file.
    It goes away once you start something. (ui/js/welcome.js, tests/welcome_smoke.py)
  - The first start may take up to 90 seconds before GromaCAD says the engine didn't start (it was 20, which a slow
    disk or a virus scan could exceed right after installing).
  - CI: windows-setup.yml installs, opens and uninstalls a freshly built Setup on Windows whenever it changes.
  - README: installing is one step per system; the details moved below it.
  - A website with one download button that fits your computer: https://avivshochat.github.io/GromaCAD/ (site/).
    It opens on a 3D groma, made in GromaCAD, that you can turn, take apart and load.
    Its plumb lines are simulated pendulums, and the staff springs when the load changes.
    An Airflow view shows a real OpenFOAM result, with smoke lines at any height.
    The groma follows the finger or pointer when turned, and its weights sway in the wind.
    In Stress test you can pull a weight that hangs from the cross, or the groma itself; the bend and the colours follow.
    The slider's force can also act sideways or up, and your own pull has its own number.
    In Model you can pick up each weight and let it swing, or swing them all with a button. The page switches to a newer version of itself when it opens.
- **Tangent mate.** Two faces stay in touch and roll or slide on each other: a roller or ball on a flat face, a pin in
  a slot, a follower on a cam. It is with the other mates in the assembly toolbar; pick a face of each part.
  - Touching pairs: flat, round (outside or inside of a hole), ball, cone on flat, a sharp straight edge, and any
    extruded side face. **Follow the smooth outline** carries on from the picked face onto the ones it runs into
    smoothly, all the way round a cam or a slot. **Other side** switches between outside and inside.
  - Tangent mates work with dragging, typed values, Animate, Check design and AI agents (add_mate type "tangent").
  - Engine: engine/outline.py cuts and samples the outline (POST /api/outline). Tests: tests/outline_engine.py and
    tests/tangent_engine.py, both in CI.
- **Mates follow their part.** When a part changes size, its mates stay on the same face or edge: a part fastened on top
  of a plate goes up when the plate gets thicker, and mates on a hole follow the hole. They used to stay at the old
  spot. A mate picks up on this the first time the assembly is shown with the part unchanged.
- A mate on a round face now sits on the axis of the cylinder or hole. It used to point out of the side of it.
- **Closed-loop mechanisms.** Mates may now form loops: four-bar linkages, crank sliders, scissor lifts, clamps. The
  last mate closes the loop and every joint in it moves together, in the window and in the engine alike.
  - Drag any part and the point you grabbed follows the mouse; all joints on the way give. This is also how parts on
    single revolute, slider and screw mates, and parts fastened to a moving part, drag now.
  - Type a value in a mate, animate it, or run Check design: the rest of the loop follows in small steps, so it never
    jumps to its other way of closing. Where a mechanism can go no further it stops and says so.
  - A new mate that closes a loop turns its connector round by itself when only the other way fits.
  - Mates that cannot all hold are red in the Mates list, with how far they are off, and the mate dialog says it
    while you edit. The other mates stay in place.
  - Agents: get_assembly marks closes_loop, edit_assembly notes when a value is out of reach, check_design adds
    motion_blocked.
  - The solver is ui/js/matesolver.js with a Python twin, engine/matesolver.py; tests/mates_cases.json runs through
    both and compares the poses. Tests: tests/mates.test.mjs, mates_test.py and mechanism_smoke.py, all in CI.
- **One click adds Groma to ChatGPT and Codex.** Document menu > Connect an AI agent… now has **ChatGPT desktop app and
  Codex** with an Add button. One click covers the ChatGPT desktop app, the Codex CLI and the Codex IDE extension, which share
  one settings file. Your other settings and comments in it stay as they were, and a backup is kept.
  - Groma's tools now say what they do (only read, or make an ordinary edit you can undo), so Codex doesn't ask before
    every step. It still asks before tools that delete, restore, write files, download or start another program.
  - The steps for GromaCAD on another computer include Codex too. (engine/codexconfig.py, tests/codex_setup_test.py)
- **Groundwork for plugins as a feature later.** Nothing changes in use, and plugins from other people still do not
  run. Plugin API 1.1 (additive):
  - Plugins import from a small stable toolkit (engine/groma_sdk.py, ui/js/plugin-sdk.js) instead of the core's own
    modules, so the core can change without breaking them. The bundled plugins use it.
  - A third-party plugin's features, tabs and tools must start with its id, so names saved in documents never clash
    and a document always says which plugin it needs.
  - New for plugins: background jobs with progress and Cancel, toolbar actions, shortcuts and Help guides.
  - A plugin that fails to start leaves nothing behind in the window, and plugins start in a fixed order.
  - `python scripts/new_plugin.py <id> "<name>"` makes a working plugin to start from. docs/PLUGINS.md lists what is
    left before other people's plugins can be offered.
  - Tests: tests/plugin_contract_test.py, and third-party plugins in tests/plugins_ui_smoke.py.
- **Sketch points can be picked in the 3D view**, for hole positions and as the point of a plane. Points drawn with
  the sketch Point tool reach the engine as `{type: 'point'}` entities, and agents can draw them (`{type:'point', x, y}`).
- **Much faster rebuilds of parts with many features.** Every Add, Remove or Union on the same part used to take
  about twice as long as the one before it, because FreeCAD kept a hidden history name on each face and edge that
  doubled in length every time. Groma never uses those names, so the engine now drops them. A plate with 20 pegs and
  20 holes builds in 0.4 s instead of 13 s, and one with 40 of each, which ran out of memory, builds in about 2.5 s.
  Finding out which parts an Add or Remove touches is quicker too (engine/regen.py shares_point).
  The geometry is unchanged. (engine/elementnames.py, tests/long_feature_list_engine.py)
- **Generative Parts are a plugin.** The topology optimisation and smooth-surface code (generative.py, topopt.py), the
  Generative Part tab (panel, 3D view, picking, right-click menu, toolbar, the + menu entry) and its six agent tools
  now come from the bundled Generative plugin (plugins/generative). Nothing changes in use; the same setup grows the
  same part. The core still runs the study as a job and stores its result like a simulation (/api/gen/*).
  - Without the plugin, documents keep their Generative Parts and their parts; the tab says it needs the Generative
    plugin, and agents are told which plugin the tools need.
  - Plugin API (still 1.0, additive): tab kinds can create tabs they own, draw like a simulation (`simView`), pick,
    hover, offer a right-click menu and pick up a running job after a reload.
  - Tests: tests/generative_smoke.py (grows a part with the FreeCAD engine) and tests/generative_missing_smoke.py, both in CI.
- **Fewer false error reports.** The "Something went wrong" error report now opens only for real GromaCAD failures.
  Problems you can fix yourself show a plain message instead: OpenFOAM or another program not installed, a missing
  support or load, a face to pick again, a bad document name, a file that isn't there.
  - Cancelling a simulation or generative run no longer counts as an error, even when the stopped solver exits
    with a failure code.
  - The "OpenFOAM was not found" message now fits the computer: on Linux and macOS it no longer says to install
    OpenFOAM for Windows, and it points to the Set up OpenFOAM button where there is one.
  - **Report on GitHub works from other computers.** In a window connected to a GromaCAD server over the network
    the issue page now opens in that computer's browser, straight from the click so pop-up blockers allow it (it
    used to fail silently). The dialog says a GitHub sign-in is needed, and the report is on the clipboard in case
    GitHub's sign-in page drops it.
  - An AI agent's bad tool arguments and a sketch that needs the fallback region search are logged as warnings.
  - Engine: `UserError` / `BadInput` (engine/usererror.py) mark these problems; they answer HTTP 400, print no
    traceback and don't add to the window's error count. Test: tests/expected_errors_test.py (no FreeCAD needed).
- **Plugin updates.** Official plugins can now be updated, added and rolled back without a new GromaCAD release:
  engine menu › **Updates…** lists GromaCAD and each official plugin with what is new. Nothing installs until you
  click Update; the new version is downloaded, checked (sha256 and an Ed25519 signature from GromaCAD's release
  build, plugin API range) and swapped in when the engine restarts. The previous version is kept: **Back to …**
  and **Use bundled** go back. Development builds of plugins show only after ticking "Show development builds".
  - A GromaCAD update that would turn off an installed plugin says which in the same prompt.
  - Releases carry a signed plugin index (plugins.json) and one zip per plugin, made in CI
    (scripts/packaging/make_plugin_index.py); publish.ps1 uploads them.
  - Tests: tests/plugin_updates_test.py and tests/plugin_updates_ui_smoke.py, both in CI.
- **Sheet metal is a plugin.** Sheet metal and foam board parts now come from the bundled Sheet metal plugin
  (plugins/sheetmetal): the sheet model and unfolding (sheetmetal.py), the Base flange, Edge flange, Fold and Flat
  pattern features, their dialogs and toolbar group, the part menu's flat pattern preview and DXF / SVG export, and
  the five agent tools. Nothing changes in use: the toolbar group is where it was, and holes cut with Extrude remove
  still go into the sheet so they unfold.
  - Without the plugin GromaCAD starts, documents with sheet metal open and keep every feature, the sheet metal
    features say "Needs the Sheet metal plugin" (the features after them wait), the rest of the Part Design still
    builds, and agents are told which plugin the sheet metal tools need.
  - Plugin API (still 1.0, additive): `groma.addMenuItem('part', …)` adds entries to a part's right-click menu.
  - Tests: tests/sheetmetal_smoke.py and tests/sheetmetal_missing_smoke.py, both in CI; tests/sheetmetal_engine.py
    now loads the plugin.
- **Drawings is a plugin.** Drawing tabs now come from the bundled Drawings plugin (plugins/drawings): the view
  projection and PDF / DXF / SVG export (drawing.py), the sheet, its panel and toolbar, the Create Drawing entry in
  the + menu, the routes (`/api/p/drawings/render` and `/api/p/drawings/export` replace `/api/drawing` and
  `/api/drawing/export`) and the ten agent drawing tools. Nothing changes in use.
  - Without the plugin GromaCAD starts, documents with drawings open and keep every view, dimension and note, the
    Drawing tab says it needs the Drawings plugin, and agents calling a drawing tool are told which plugin it needs.
  - Plugin API (still 1.0, additive): tab kinds can draw their own view (`ownsView`, `hide`), see actions first
    (`handle`), mark active tools and run code after creation; `groma.addStyles`, `groma.refresh`, and on the engine
    side `groma.service` (the core offers `geometry`) and `groma.mock`.
  - Tests: tests/drawing_smoke.py (the Drawing tab end to end; views, dimensions and PDF with the FreeCAD engine) and
    tests/drawing_missing_smoke.py (an engine without the plugin); both run in CI.
- **Libraries is the first plugin.** Library tabs and standard parts now come from the bundled Libraries plugin
  (plugins/libraries): the catalogue and part builder (standards.py), the Standard part feature, the Library tab, its
  toolbar, the Standard part dialog and the catalogue route (`/api/p/libraries/catalog`; `/api/standards` still
  answers). Nothing changes in use: the + menu, the catalogue, sizes, Make default, Edit model, Insert into
  assembly, instance parameters and the agent tools work as before. The parts of the library model that
  assemblies use stay in the core (new ui/js/libitems.js).
  - Without the plugin (folder removed or turned off) GromaCAD starts, documents with standard parts open and keep
    everything, the Library tab says it needs the Libraries plugin, standard parts say "Needs the Libraries plugin",
    and agents get the same answer from create_library_item.
  - Tests: tests/library_smoke.py (the Library tab end to end; real parts with the FreeCAD engine) and
    tests/library_missing_smoke.py (an engine without the plugin); both run in CI.
- **Plugin host: the start of "every feature is a plugin".** Nothing changes for users yet; this is the groundwork
  for moving features such as Libraries, sheet metal, simulation and drawings out of the core so they can be updated
  or added on their own (docs/PLUGINS.md).
  - A plugin is a folder with a `plugin.json` manifest (id, name, version, plugin API range, requires, provides,
    permissions), an optional engine package with `register(groma)` and an optional `ui/main.js` with
    `activate(groma)`. The plugin API has its own version, 1.0.0, separate from the app's.
  - The engine (new engine/plugins.py) finds plugins in the app's `plugins/` folder (official) and in the user's plugin
    folder (listed, but not run until a later step adds the warning and your OK), refuses plugins written for another
    plugin API with the reason, and loads the rest in dependency order. Plugins add Part Design features, routes
    under `/api/p/<id>/`, AI agent tools, tab kinds and event hooks. `GET /api/plugins` lists what is installed.
  - Every core Part Design feature now goes through the same feature registry as plugin features.
  - A document whose feature or tab needs a plugin that is missing or off still opens and keeps that data untouched:
    the feature turns red with "Needs the … plugin", the features after it show "Not rebuilt" until the plugin is
    back, and the tab says which plugin it needs. The rebuild caches remember which plugin version built a feature.
  - The window (new ui/js/plugins.js) loads each plugin's UI before the document opens: toolbar buttons, feature
    dialogs, tab kinds and menu items. Engine menu › **Plugins…** lists the installed plugins with their versions.
  - Tests: tests/plugins_test.py, tests/plugins_ui_smoke.py and tests/plugins_engine.py with test plugins in
    tests/fixtures/plugins; all three run in CI.

## v0.29-dev.2 — 2026-12-18 (develop build)
- **Windows: GromaCAD Setup (.exe).** Download one file and run it. Setup installs for you only (no admin rights),
  asks whether to download the FreeCAD engine or use a FreeCAD 1.1 that is already installed, whether to add a desktop
  shortcut and open .groma files with GromaCAD, and can start GromaCAD at the end. It installs over a zip install and
  keeps its designs; uninstall from Windows Settings > Apps (designs stay). Built and tested by
  .github/workflows/windows-build.yml (silent install, engine checks on the installed copy, uninstall).
- **Windows: technical drawings work in the installed app.** The bundled FreeCAD runtime was trimmed from a file list
  made before drawings existed and had no TechDraw, so every drawing view failed ("No module named 'TechDraw'").
  The runtime is now rebuilt from a trace of the engine and its tests on the full FreeCAD (scripts/packaging/
  build_runtime.py --trace), and the CI checks now include a drawing, sheet metal, surfaces and Measure.

## v0.29-dev.1 — 2026-12-15 (develop build)
- **Measure what you select, in Part Designs and assemblies.** No tool to pick: click faces, edges and vertices and
  the panel in the bottom-right corner measures them.
  - Clicks in the 3D view of a Part Design or an assembly now **add to the selection** without Shift. Clicking a
    selected item again takes it out; clicking empty space or pressing Esc clears the selection.
  - Click an edge near one of its ends to pick that **vertex** (a dot marks it).
  - In an assembly a click picks the **face, edge or vertex of an instance** (Move, Delete and the instance menu
    still act on that instance).
  - One item: a line's length with its ΔX ΔY ΔZ; an arc's or circle's radius, diameter, arc length / circumference
    and centre; a round face's radius and diameter; a face's area (and normal when flat); a vertex's X Y Z; a part's
    volume, surface area and size.
  - Two items: **min distance** with ΔX ΔY ΔZ (drawn as an orange line), **max distance** with ΔX ΔY ΔZ, the
    **parallel distance** between parallel faces, lines, or a line and a face, the **axis distance** between holes and
    pins, the **angle** when they are not parallel, the **center distance** between circles, arcs, spheres and
    vertices, and the normal distance from a vertex to a face. Hover a distance row to see its line.
  - Several items: total length, total area or total volume, and the X Y Z span of the picked vertices / centres.
  - Values come from the display mesh at once; with the FreeCAD engine the min distance is then replaced by the
    exact one (new `POST /api/measure`; ≈ marks a value still measured on the mesh of a curved face). Click a row to
    copy its value.
  - The engine now sends the radius of cylindrical and spherical faces. The unused Measure button left the toolbar.
  - Tests: tests/measure.test.mjs (math), tests/measure_smoke.py (clicks, mock or FreeCAD), tests/measure_engine.py
    (exact distances on FreeCAD); all three run in CI.
- **Sketch points and automatic constraints.**
  - **Point** tool (P, first in the sketch toolbar): click to place a point of its own. On a line's middle it gets a
    midpoint constraint, on a line, circle or arc a point-on-curve constraint, at a crossing of two curves both.
    Points can be selected, dragged, constrained, dimensioned and deleted like any other.
  - Dragging a point onto another point, a line's middle or a curve snaps it there and adds the constraint when you
    let go (coincident, midpoint, point on curve). Hold **Shift** while dragging to place it freely.
  - Automatic horizontal / vertical: move the mouse over a point, then straight across or straight up / down from
    it, and the point you place (any drawing tool) or the point you drag gets a horizontal or vertical constraint to
    it (dashed guide and H / V shown). Away from the line-up nothing is added. The last two points passed over count.
    This works for every point a drawing tool places (line ends, rectangle corners, circle and arc centres, ...) and
    for any vertex you drag. Dragging a line's end level with or straight above its other end makes them H / V too.
    Clicks that only set a size (a circle's radius, an arc's bulge) are not lined up.
  - Points of their own are shown while editing the sketch; they are not sent to the engine.
  - Test: tests/sketch_points_smoke.py (also in CI).

## v0.28 — 2026-12-15
- **Updates ask first.** Installed copies no longer update themselves when they start: a button in the top bar
  offers a newer release, and nothing is installed until you confirm. A started update that needs a new FreeCAD
  runtime is still finished at the next start.
- **Develop builds.** Releases built from the `develop` branch are tagged `v<next>-dev.<n>` (for example
  `v0.29-dev.1`). They are installed from their package on the Releases page; updates and the one-line installers
  never pick them, and a release is offered only when it is newer than what is installed.
- **Windows: the first start opens GromaCAD, not the browser's welcome screen.** GromaCAD's window uses its own
  Chrome / Edge profile, and a new profile could show the browser's first-run screen instead of the app; Groma.vbs
  now skips it (`--no-first-run --no-default-browser-check`, as the Linux and macOS launcher already does).
- **Show or hide sketch constraints and dimensions.** Two new buttons at the end of the sketch toolbar,
  Show / hide constraints (Shift+K) and Show / hide dimensions (Shift+D). The choice is remembered across sketches
  and sessions and only changes what is drawn, never the sketch. Adding a dimension shows dimensions again, and
  hidden constraints or dimensions are dropped from the selection so they can't be deleted unseen.
  - Constraint markers are now drawn with the constraint icons from the toolbar instead of letters (the hints while
    drawing too).
  - Hovering a point or a curve shows its constraints, highlighted, even while constraints are hidden: a point brings
    the constraints of the curves through it, a curve those of its end points. Test: tests/sketch_visibility_smoke.py.
- **Error reports.** When something goes wrong (an error in the window, an engine error, or an engine that crashed
  the last time it ran) a "Something went wrong" dialog shows the logs and offers **Report on GitHub**: it copies the
  logs and opens a new, pre-filled issue on the GromaCAD GitHub page in your browser (logs too long for the link are
  on the clipboard to paste). User names, folders, computer names, network addresses, e-mail addresses and the
  server-mode access code are removed from the logs first. The dialog opens by itself at most once a minute and once
  per error; a red "Error" pill in the top bar reopens it, and the engine menu has "Report a problem…" any time.
- **Technical drawings** (new tab type: + › Create Drawing).
  - Sheets A4–A0, Letter, Tabloid, ANSI C/D, landscape or portrait, with border, zones and an ISO-style title block
    (title, number, revision, drawn/checked by, date, material, finish, weight, general tolerance, company, scale,
    size, projection symbol). First angle (default) or third angle projection.
  - Views of a Part Design, one of its parts, an assembly (placed by its mates) or a library item: a base view in any
    standard orientation, projected views that stay lined up with their parent, pictorial corner views, section views
    (cut line with arrows and letters, cut faces hatched per part) and detail views (enlarged circle). Hidden-line
    removal by OpenCASCADE (FreeCAD TechDraw's projection); hidden edges dashed, tangent edges thin, centre marks on holes.
    Automatic scale that fits the sheet; views without a position go to a free spot.
  - Dimensions: horizontal, vertical, aligned, diameter, radius and angle, with text overrides (`4x <> THRU`) and
    tolerances. They snap to the projected geometry on every rebuild, so they follow the model; a lost one turns red.
    Notes (with optional leader), balloons that number the part they point at, and a parts list (item, part, quantity).
  - Pan, zoom, drag views and annotations, double-click to edit, Delete to remove.
  - Export PDF (vector, Helvetica), DXF (R12, mm, layers and line types) and SVG.
  - AI agents: create_drawing, get_drawing, set_drawing_sheet, add_drawing_view, add_drawing_dimension,
    add_drawing_note, add_balloons, move_drawing_item, delete_drawing_item, export_drawing.
  - Guide: Help › Technical drawings, and the live demo "Make a technical drawing". Code: engine/drawing.py, ui/js/drawing.js.
- **Phone viewer for server mode** (view only). A phone that opens a GromaCAD server gets a touch viewer
  (ui/mobile.html) instead of the desktop window, after the same access code: the document list, then each Part
  Design or Assembly in 3D. One finger turns the model about the point under it, two fingers pan and pinch to zoom,
  double tap fits, tap a part to highlight it. Tree sheet with features (failed ones in red with the reason, rolled-back
  ones dimmed), parts and assembly instances with show/hide, mates; standard views; section view (Top / Front / Right,
  offset slider, flip); sheet metal flat patterns. Changes made on the computer show up within a few seconds.
  Nothing is edited or saved from the phone. "Desktop" opens the full window for that browser tab; tablets keep the
  desktop window.
- **Sheet metal and foam board in Part Design** (toolbar group next to Hole).
  - **Base flange**: a sketch region becomes a flat sheet, or a chain of sketch lines becomes a bent profile (U
    channels, brackets) with bends at the corners. Thickness (with material presets), inside bend radius, K-factor.
  - **Edge flange**: bend flanges up or down from straight edges: angle, length to the outside corner or from the
    bend, bend at the edge or outside flush with it, start/end offsets with rectangular or rounded bend reliefs.
  - **Fold**: bend the sheet along a sketch line drawn on it (the drawn outline stays the flat size).
  - Holes cut with Extrude › Remove go into the flat sheet too, also across bends.
  - **Flat pattern** feature shows sheet parts unfolded. Right-click a sheet part › **Flat pattern…** previews the
    cutting template with **Print** (1:1), **Export SVG** and **Export DXF** (layers per line type, mm).
  - **Foam board mode** for paper-faced foam board builds (RC planes): 5 mm default, sharp folds hinged on the
    outside paper, fold styles B-fold, A-fold, V-groove, C-fold and round (score lines). The template marks cuts
    through the foam only, strips to take out, bevel cuts and score lines; folds the other way are marked on the back face.
  - AI agents: new tools sheet_metal_base, edge_flange, fold, flat_pattern, export_flat_pattern (dxf, svg or json).
  - Guide: Help › Sheet metal and foam board; live demo "Fold a foam board tray". Our own unfolding code (engine/sheetmetal.py);
    engine test tests/sheetmetal_engine.py.
  - Cuts across a bend (a slanted wing tip trimmed through a rounded leading edge, a slot) now take the same piece out of
    the bent strip in 3D, not only out of the flat pattern; such cuts are also much faster. This now holds for the
    square foam folds (B-fold, A-fold, V-groove, C-fold) too, and the fold marks on the template run the whole length
    of a trimmed fold.
- **Helix, Thicken and surface modelling in Part Design.**
  - **Helix** (toolbar): a coil curve around a sketch circle, a cylindrical face, a straight or round edge, or a plane;
    sized by pitch and height, turns and height, or pitch and turns; left-handed, start angle, set radius. Sweep a
    profile along it for springs and threads (helical paths sweep with a frame that follows them exactly).
  - **Surface** tab on Extrude, Revolve, Sweep and Loft: makes a surface body (no volume, drawn in a warm colour)
    and also takes open sketch curves and part edges; surface extrudes take an optional direction.
  - **Thicken**: surfaces or faces of a part into a solid, one side or both, as a new part or add / remove / intersect.
  - **Offset surface**, **Fill** (a surface across a closed loop, optionally tangent to the neighbouring faces),
    **Knit** (joins surfaces; a closed set becomes a solid), **Trim surface** (keep one side of a plane, face or solid)
    and **Delete face** (heal the gap so the part stays solid, or leave it open as a surface).
  - Solid features never merge into surface bodies, booleans refuse them with a hint, patterns, mirror and transform
    copy them, and Check design lists them as information instead of a warning.
  - AI agents: new tools helix, thicken, offset_surface, fill_surface, knit, delete_face, trim_surface; extrude,
    revolve, sweep and loft take `body: "surface"` (and `curves`); sweep takes a helix as its path.
  - Guide: Help › Springs, threads and surfaces. Engine test: tests/surface_features_engine.py (run with freecadcmd).
- **Server mode: use GromaCAD from another computer.** Start GromaCAD as a server (`gromacad --server`, **GromaCAD
  Server** in the Linux app menu or Windows Start menu, `scripts\server.bat`, or `engine/server.py --remote`) and
  any browser on the same network opens it at the address it prints, while the engine and documents stay on that
  computer. Every request from another computer needs the access code it prints (sign in once; agents send
  `Authorization: Bearer <code>`); wrong codes are rate-limited; the local window needs no code. Off unless started
  this way: a normal start still listens on 127.0.0.1 only. `--host <address>`, `--new-code` and
  `--tls-cert/--tls-key` (HTTPS) are options. Guide: docs/REMOTE.md. Code in engine/remote.py.
  - Custom feature packages hash in plain JS when the browser has no `crypto.subtle` (plain-HTTP pages from another
    computer), so exporting them works there too.
- **Full screen button** in the top bar (next to Help): the page fills the screen, handy in a browser on another
  computer or a tablet. Click again or press Esc to leave. Where the browser allows it (Chrome / Edge, on this
  computer or over HTTPS) Esc stays with the app and holding Esc leaves full screen; elsewhere the Esc that leaves
  full screen also stops the sketch tool in use, and F11 (browser full screen) keeps Esc for the app.
- **Enter finishes a spline**, like Esc or a double-click.
- **Server mode uses HTTPS.** The server makes its own certificate (a small local CA that can only vouch for
  private addresses and local names, kept in the settings folder, plus a certificate for this computer's addresses,
  remade when they change). Other computers install it once from /groma-ca.crt (steps for Windows, macOS, Linux,
  Firefox and iPad in docs/REMOTE.md); plain HTTP from them is redirected to HTTPS, and the local window keeps
  http://127.0.0.1. With HTTPS, full screen keeps Esc for the app there too. `--http` serves plain HTTP as before.
  Needs openssl (Linux, macOS; Git for Windows); without it the server falls back to plain HTTP and says so.
- **AI agents on another computer** use a GromaCAD server: ☰ › Connect an AI agent… in a window on that computer
  shows the Claude Code command and a Claude Desktop config with the address and access code filled in (instead of
  the Add buttons, which change the AI apps of the computer running GromaCAD). The stdio bridge mcp/groma_mcp.py
  takes `GROMA_URL` and `GROMA_ACCESS_CODE` and then runs with plain Python 3, downloadable from /api/agent/bridge.
- **Live demos in Help.** Help (?) › Live demos: Groma shows how it's done in the real app. A cursor moves to the
  real buttons and clicks them, a spotlight marks each control, keys and typing show on screen, and a card explains
  each step (Space pauses, → skips, Esc stops, 0.5×–2× speed). Demos: Getting around, Make your first part (sketch,
  dimensions, extrude, fillet), Add a standard screw (Library → assembly) and Check your design. They run in their
  own "GromaCAD demo" document, and "Back to …" returns to yours. Guides with a demo have a **Show me in the app** button.
- **AI demo**, listed only when an AI app has Groma added (Connect an AI agent…): it sends the same tool calls an agent
  sends, so you watch a part being built live, then offers prompts to copy into your own agent.
  Code: ui/js/tour.js (the tour engine), ui/js/demos.js (the demo scripts).
- **GromaCAD is open source.** The code is public at github.com/AvivShochat/GromaCAD under GPL-3.0-or-later, and
  releases are published there.
- **Marked experimental.** Every release is a pre-release for now; the README and the About window say GromaCAD is
  experimental software. The updater and online install take the newest release, pre-releases included
  (`PRERELEASES` in engine/updater.py; scripts/update.ps1 reads the same line).
- **Automatic updates are on again**, from GromaCAD's public releases: no key needed. `UPDATES_ENABLED` in
  engine/updater.py is the one switch (scripts/update.ps1 reads the same line). New packages point at
  AvivShochat/GromaCAD; copies installed from v0.27 or earlier looked at the old private release repo, so install
  this version once by hand.
- **Online install works again** (`curl … | sh`, `iex (irm …)`), from the public releases. GROMA_ONLINE_INSTALL=0
  turns it off.
- Legal cleanup: SciPy added to the third-party notices; release source archives (FreeCAD, gmsh, CalculiX) are
  attached to each release.
- **macOS packages (Apple silicon and Intel).** A Mac package carries its own trimmed FreeCAD 1.1.4 (141 MB
  download and 438 MB installed on Apple silicon; 163 MB and 518 MB on Intel), built from FreeCAD's macOS app by
  `scripts/packaging/build_runtime_mac.py` from traced engine runs. On GitHub's macOS 15 machines the engine on the
  trimmed copy passed the same checks as on the full FreeCAD: Part Design features, STEP export and import, design
  checks, an assembly with mates and a motion check, a Library part, a strength simulation and a Generative Part.
  `install.sh` installs it into ~/Library/Application Support/GromaCAD with no admin rights, and adds **GromaCAD**
  to ~/Applications so it opens from Launchpad, Spotlight or the Dock. That is a small app wrapper with the GromaCAD
  icon that starts the installed launcher, and the installer clears the download quarantine mark. On a Mac the
  launcher (`scripts/gromacad`) finds Chrome, Chromium, Edge or Brave in /Applications or ~/Applications, and
  otherwise opens the default browser. The Mac icon (`ui/groma.icns`) is made from the 16–256 px images in
  `ui/groma.ico` by `scripts/packaging/make_icns.py`, which runs on any OS.
  Not yet tried on a real Mac by a person.

- **Project files (.groma): save anywhere, send to another computer.** A document can be saved as one `.groma`
  file anywhere on disk (Document menu › **Save as project file…**, Ctrl+Shift+S) and opened from anywhere
  (**Open project file…**, Ctrl+O), with the system's own file dialog on Windows, Linux and macOS. The file holds
  the whole document (Part Designs, assemblies, configurations, variables, custom features, Library, versions), the
  model files it imports, documents its Derived parts use and a thumbnail; no paths of this computer. An opened or
  saved project file stays linked: every change is written back to it a moment later (the top bar says where), and
  if the file was changed elsewhere meanwhile your version is saved beside it as a "(conflict …)" copy instead of
  overwriting, and the top bar says "Saved to conflict copy <file>". **Send a copy** / **Import a copy** do the same
  without linking. Recent project files are listed in the Document menu. Files from a newer GromaCAD are refused,
  or, when this version can still read them, opened as an unlinked copy with a warning (saving never writes them
  back in the older format). Format: docs/PROJECT_FORMAT.md.
  - **Simulation results are left out** of project files unless you tick **Include simulation results** (Save as /
    Send a copy ask when the document has results). They can travel on their own: Document menu › **Export
    simulation results…** writes a `.gromaresults` file, **Import simulation results…** loads one into the same
    document (or, after asking, another one with the same simulation tabs).
  - **Double-click a .groma file to open it** in GromaCAD: in the open window, or GromaCAD starts with it. Windows:
    registered for your user by the launcher (no admin rights). Linux: file type, icon and default app installed by
    install.sh / the first start of an installed copy. macOS: docs/MAC_FILE_ASSOCIATION.md lists what the app bundle
    needs.
  - **AI agents** can save, open and send project files and export / import simulation results (save_project_file,
    open_project_file, export_simulation_results, import_simulation_results, project_file_status). They only use a
    path you gave them; otherwise you choose the file in the system's file dialog.
  - Document names can't start with "_" any more (new documents and renames say why); GromaCAD keeps those names for
    its own files in the documents folder.
  - Menus taller than the window (the Document menu on a short window) scroll instead of running off the screen.

## v0.27 — 2026-12-12 (pre-release)
- **Runs on Linux.** The engine starts and works on Linux (tested on Ubuntu 24.04, GNOME on X11, with FreeCAD 1.1.4):
  sketches, extrude, revolve, fillet, chamfer, shell, patterns, mirror, boolean, loft, sweep, design checks,
  STL / STEP export and import, and strength simulations. Everything that differs between Windows, Linux and macOS
  (settings folders, opening a folder, stopping a process on a port, background processes, finding FreeCAD and the
  browser) is in one place, engine/hostos.py; Windows behaves as before.
  - **Install on Linux** with one line (`curl -fsSL <install.sh link> | sh`) or `sh install.sh` in an unpacked
    package: it installs into ~/.local/share/gromacad (no admin rights), adds a `gromacad` command and a GromaCAD
    entry with its icon in the app menu, and starts it. The `gromacad` launcher updates the install, starts the
    engine and opens the window in Chrome's app mode with its own profile (or the default browser).
  - **Its own FreeCAD**: a Linux package carries a trimmed FreeCAD 1.1.4 (172 MB download, 489 MB installed,
    built from the AppImage by scripts/packaging/build_runtime_posix.py), so no separate FreeCAD install is needed.
  - **Airflow simulations with OpenFOAM** installed on Linux (openfoam.com packages, /opt or ~/OpenFOAM). On Ubuntu
    and Debian, **Set up OpenFOAM** in the Simulation window adds the openfoam.com package source and installs it
    (it asks for your password).
  - Fixed: FreeCAD's Linux Python couldn't check HTTPS certificates (it looked for them where FreeCAD was built),
    which would have broken update checks and importing a model from a link.

- **Update notice in the window.** An installed copy also checks for a newer version while it runs (at start and
  every 6 hours). When one is out, an **Update … available** button appears in the top bar; **Install and restart**
  saves your document, installs the update and restarts the engine, and the window reloads. Updates work the same
  on Windows, Linux and macOS (engine/updater.py): only full releases count (never pre-releases), the FreeCAD part
  is downloaded only when it changed, and a failed update puts the previous version back. Releases are published
  to the public AvivShochat/GromaCAD-releases repo (installers only, no source code), so installs need no access key. Release packages are
  built per platform (`make_package.py --platform windows-x64|linux-x64|macos-arm64|macos-x64`); the program
  files are one download shared by every platform.

- **Set up OpenFOAM in one click.** When OpenFOAM is missing, the Flow settings of a Simulation tab show a
  **Set up OpenFOAM** button instead of only a warning. It installs OpenFOAM from openfoam.com inside WSL (about
  400 MB, 5 to 15 minutes) and shows its progress; you can keep working meanwhile. On a PC without WSL it first
  installs WSL with Ubuntu (Windows asks for permission, and may need one restart). Groma then remembers which
  WSL distribution holds OpenFOAM and runs it there, also when it isn't the default one.

- **Faster rebuilds after editing a feature in the middle of the list.** Features after the edited one that don't
  use anything it changed are no longer rebuilt: each feature remembers which parts, sketches and planes it read
  (and, for Add / Remove with "merge with all", which parts its tool touched), and is taken as it was when those
  are unchanged. Editing the battery tray in a 123-feature aircraft model now rebuilds 3 features instead of 38
  (2.9 s to 0.5 s until the model updates). Only the Part Design you edited is rebuilt and sent again; the other
  tabs keep their result (an edit used to rebuild and redraw every tab, 14 requests and 9 MB per change, now 2
  and 4 MB). Warnings on features before the edit no longer disappear after a rebuild.
  Set GROMA_FEATURE_CACHE=0 before starting the engine to rebuild everything after the edited feature (for comparison).

- **Install on another PC, with automatic updates.** A GromaCAD package is one folder with its own trimmed copy
  of FreeCAD's geometry engine (about 120 MB to download, 340 MB installed; no separate FreeCAD install needed).
  Unzip it and double-click **Install GromaCAD.cmd**: it installs into your user folder (no admin rights),
  adds the Desktop and Start menu shortcuts and starts GromaCAD. Every launch then checks for a newer version
  and updates the program files in a few seconds; your documents are never touched. The FreeCAD part is
  downloaded again only when it changes. Builds come from `scripts/packaging/publish.ps1`, which can run as a
  scheduled task and publishes only when something changed. (Airflow simulation still needs OpenFOAM in WSL.)
- **More mate types.** Next to Fastened, Revolute and Slider, the mate dialog (and a new toolbar menu beside them)
  offers **Cylindrical** (turns and slides on one axis, like a shaft in a plain bearing), **Pin slot** (slides along a
  slot and turns), **Planar** (slides anywhere on a face and turns), **Ball** (turns any way about a point),
  **Parallel** (the axes stay parallel, moves freely) and **Screw** (turning moves it along the axis by a lead per
  turn). Each free motion has its own value and optional minimum and maximum in the dialog. Drag a part to move
  it: plain drag slides it, Shift+drag turns it, a ball mate turns like a trackball. Animate lists every motion
  of every mate, and Check design moves each one through its range looking for collisions.
- **Gear and Rack and pinion relations.** Tie two mates together (toolbar menu next to the mates): a gear makes one
  revolute turn another at a ratio (Reverse for meshing gears), a rack and pinion makes a turn drive a slide by
  a travel per turn. Drag or animate either one and the other follows; the collision check follows them too.
  Relations are listed under Mates (right-click to edit, suppress or delete; nothing jumps when one is added or
  removed).
- **For AI agents:** add_mate takes the new types (pin slot is "pin_slot") with values / limits per motion and a
  screw lead; new add_mate_relation; get_assembly lists each mate's motions and the relations.

- **Chamfer types.** Chamfer now has **Two distances** (a different distance along each face) and **Distance and
  angle** (a distance along one face and the angle from it, correct on corners that aren't square too), next to
  Equal distance. The first distance runs along the face you selected, or along one face of each picked edge;
  **Swap sides** flips it. Max and the drag arrow work on the first distance. For AI agents: chamfer takes
  chamfer_type, distance2, angle and flip.

- **Transform.** A new Part Design feature (toolbar, next to Split) moves or turns whole parts. **Translate** moves
  them a distance along a straight edge, a planar face's normal or a plane's normal, with a drag arrow and a flip
  button; **Translate XYZ** moves them by X, Y and Z; **Rotate** turns them an angle about a straight edge, the
  axis of a round edge or of a cylindrical face, with a drag handle. **Copy** keeps the originals and adds the
  moved copies as new parts; without it the parts keep their identity, so later features on them still find
  their faces and edges. Every number takes formulas. For AI agents: new transform tool.

- **Smooth outlines on round edges.** Hole rims, arcs and other curved edges are drawn with about 64 segments per
  full circle instead of a polygon sized to the whole part, so a small hole on a big part no longer shows an
  8-sided outline around a smooth hole. Straight edges are unchanged; a document's display data grows a few
  percent.

- **Biggest fillet that builds.** Fillet and Chamfer dialogs find the largest radius (or distance) that still
  builds on the selected edges, a moment after you pick them: the dialog shows it under the size, the drag arrow
  stops there (a green ring marks the stop and the arrow turns green when it sits on it), and the new **Max**
  button next to the size sets it. Type something bigger and the error tells you the largest that works. The
  search runs the same fillet the rebuild does, on the real geometry, halving the gap between a size that builds
  and one that fails until they are within 0.005 mm, then rounds down to the 0.01 mm below. For AI agents:
  fillet/chamfer take radius / distance "max", and max_edge_size reports the limit for an existing one.

- **Check design finds collisions while parts move.** When something can move (joints in a Part Design, revolute
  or slider mates, whole Part Designs with joints in an assembly), Check design now also moves each of them
  through its range and lists the parts that collide on the way, with the range where they collide and the worst
  overlap. Only parts that move are tested, against everything else. Collisions between steps are found too: the
  check knows how far any point can travel between two poses and adds poses wherever parts could meet in
  between. Click a finding to see the mechanism in that pose. Animate has a **Check collisions** button for
  several joints moving together. For AI agents, check_design does the same (motion: false turns it off).
- **Fix:** Check design could miss an overlap on the seam of a revolved part (a turntable against a screw in a
  hole on its seam reported nothing). Faces that only touch no longer show up as a hair-thin overlap.

- **Configurations.** A Part Design can now come in several versions. Click the configuration button at the
  top of the Features list and add inputs: a **List** (named options, each with an optional table of numbers,
  for example Short / Long with a length L of 30 / 60 mm), a **Number** with a range, or a **Checkbox**. They
  appear in a Configuration panel above the features, and any field, Variable or expression can use them by name
  (=#L * 2). Right-click a feature > **Suppress when…** to switch it off by a condition such as `not holes` or
  `size == "Long"`. Expressions now also understand ==, <, >, and / or / not, `a if cond else b` and quoted text.
  In an assembly each instance keeps its own configuration (right-click > **Change configuration…**), and an
  assembly can have inputs of its own that pick instance configurations, suppress instances and mates
  (**Suppress when…**) and set revolute or slider mate values. Library parameters work the same way.
- **For AI agents:** set_configuration_inputs, set_configuration, get_configurations; add_instance and
  edit_assembly take a configuration, suppressed_when and mate value expressions.

- **Generative Part.** A new tab (add-tab menu > Create Generative Part) that grows the lightest stiff shape
  for a job. Make a block for the space the part may fill and the bits it must keep (a mounting plate, a bolt
  boss), or bring parts in from another tab; give each part a role (Design space, Keep, Avoid, Off); add Fixed
  supports and Force, Pressure or Gravity loads as in Simulation; pick the material and how much of the space
  to fill (or a target mass), and Generate. The shape grows live in the window and comes out as a smooth body;
  Keep parts stay exact and their bolt holes stay open, and faces of Keep parts that carry a support or a load
  stay clear (mark more with Clear face: a flat face stays flat where a motor sits, a round one stays round
  for a boss or shaft seat). Then see its stress and safety factor (a CalculiX check
  of the smooth shape), slide the threshold for a thicker or thinner version without solving again, export
  STL or 3MF, open it in your slicer, or add it to a Part Design to insert into an Assembly.
- **For AI agents:** create_generative_part, set_generative_part, add_generative_load, run_generative_part,
  get_generative_part, export_generative_part.

- **Moving parts and Animate.** A Part Design or Library model can now say how its parts move. Joint (toolbar):
  pick an axis (a circular edge or round face, or a straight edge for a slider), pick the parts that move, and
  give a range, for example a servo horn turning -90 to 90 degrees on its output shaft. Joints are listed under
  **Motion** with a slider to try them; they only move parts on screen, so features keep the modelled pose.
  In an assembly, Insert offers **Whole Part Design (keeps its motion)**: the parts come in as one instance,
  you can drag the horn to turn it (it stops at its limits), mate other parts to the horn so they follow, and
  set or lock each joint from the Instances list. **Animate** (assembly toolbar) plays every joint and every
  limited revolute/slider mate through its range together: play/pause (Space), scrub, time, back and forth,
  loop or once; closing puts everything back, the check mark keeps the pose. Revolute and slider mates now take
  an optional Minimum / Maximum. Every joint also has its own play button (in the Motion list, the Joint dialog
  and under a whole instance in an assembly) that moves it from start to end and back until you click it again.
- Deleting an assembly instance from its right-click menu now removes its mates too (they were left behind).
- **For AI agents:** add_joint, edit_joint, set_joint_value; add_instance whole:true; mate connectors take
  `part` on whole instances; add_mate / edit_assembly take min / max.

- **Smooth shading on curved parts.** Round bodies like a fuselage, nacelle or fillet no longer look blotchy
  or faceted. The engine now sends the true surface direction at every mesh point instead of the viewer guessing
  it from the triangles (long thin triangles on gently curved faces threw it off by up to 40 degrees), so curved
  faces shade evenly and smooth joins between faces disappear, while sharp edges stay crisp. Meshing a model
  takes about 20% longer the first time (cached after), and imported mesh files look the same as before.

- **Open-source license and notices.** GromaCAD is now GPL-3.0-or-later (`LICENSE`), with `THIRD_PARTY_NOTICES.md`,
  `SOURCES.md` and a `licenses/` folder for FreeCAD, Gmsh, CalculiX, OpenFOAM and three.js. Document menu > **About
  GromaCAD** shows the licenses and trademark notices.
- **"Part Studio" tabs are now called "Part Design".** Existing documents keep their tab names; new tabs are named
  Part Design 1, 2, ... The AI tool parameters (`part_studio`) are unchanged.
- **Strata is now Groma (GromaCAD).** The app is called Groma in its window and menus; GromaCAD is the full name
  for the download, docs and AI connector. Nothing to redo: old Desktop / Start menu shortcuts become Groma, the
  window keeps its size and last document, old documents open as before, and AI apps connected under the old name
  (Strata.vbs, mcp/strata_mcp.py, STRATA_* settings) keep working.

- **Section view.** Cut a Part Design or an assembly open to look inside: view cube menu >
  Section view, or right-click a plane or a flat face > Section view. Drag the arrow or type an offset, flip
  to cut away the other side, or pick Top/Front/Right. Cut faces are capped in the part's colour with
  outlines, and you can't pick through a cap. View only: nothing is saved in the document, and each tab
  keeps its own cut until you click Exit on the "Section view" chip.
- **For AI agents:** screenshot takes `section` ({plane: "Front", offset: 10, flip: true}, a plane
  feature's name, or {origin, normal}) to render a cut view without changing what the user sees.

- **See overlaps in the model.** Check design now opens a panel beside the model instead of a pop-up, and
  every place where two parts overlap is drawn as a red volume you can see through the parts. Overlaps are
  listed by part name with how much they share and how deep; hover one to light it up, click it to zoom
  there, select both parts and fade everything else (click again to see all). If you change the model the
  panel says so and offers "Check again". Esc or the X closes it. Agents still get the same check_design flags.
- **Faster, complete overlap check.** Check design no longer gives up on big assemblies: each pair of parts is
  tested only inside the box where they meet, several pairs run at once, and results are reused until a part
  changes. A 71-part airframe went from 44 s (and only 2 of its 37 overlaps found before the time limit) to about
  12 s for all 37, and about 2 s to check again. Agents get the same check_design flags, just sooner.
- **Parts no longer show through a fuselage they sit in.** Curved faces are drawn with flat triangles, and on
  some surfaces (a revolved fuselage skin) the mesher strayed up to 1.5 mm from the real surface although its
  tolerance was 0.38 mm. Parts fitted just inside, like a servo tray 0.3 mm or a wing bay sleeve 0.15 mm from the
  skin, poked through on screen although nothing overlaps. Such faces are now meshed again more finely, the inside
  of hollow curved faces is drawn on or just behind its real position (wall ends included, without cracks), and the
  quick first draw shown while loading and right after an edit is twice as fine. Drawing takes about 0.2 s longer.

- **Insert parts dialog is grouped.** In an assembly, Insert now lists each Part Design and Library
  as a collapsible group with its parts under it, and Part Designs that sit in a tab folder are grouped under that
  folder. Click a header to fold it; what you fold is remembered next time. Part icons now show in the list.

## v0.26.1 — 2026-11-27
Fixes found while testing the Library and Check design by hand.
- **Open in Library** from an assembly instance's menu did nothing until the Library tab had been opened once.
- **Library preview:** picking another size or length now zooms to fit it, and the default planes are hidden
  behind the previewed part (a small screw used to sit inside big beige planes).
- **Library panel** shows the model's real values again after Edit model → Done (it kept the old size and
  offered "Make default").
- **Instance sizes** in the assembly list read in the panel's order with units ("M8 · 16 mm", was "16 · M8").
- **Overlap messages** say "1000 mm³" instead of "1e+03 mm³".
- **For AI agents:** get_assembly lists every parameter of a Library instance (numbers as numbers, not only the
  ones that differ), list_library shows the item's current values as defaults, and add_instance numbers
  instances of every size of an item together (<3>, <4>…) like the window does.

## v0.26 — 2026-11-27
- **Library tabs.** A new tab type for standard parts: socket/button/countersunk screws, hex bolts, nuts,
  nylock nuts, washers, heat inserts, standoffs, bearings, dowel pins, pin headers, PCBs, LEDs and box
  components (ISO sizes M2–M12). Each item can have parameters (size, length…); pick values when inserting
  into an assembly, or change them later with "Change parameters…". Your own models and imports can be
  library items too, with their variables as parameters.
- **Check design.** A button in Part Designs and assemblies lists overlapping parts (with volume and depth),
  invalid or non-solid shapes, tiny edges, missing fixed parts, floating instances and unsatisfied mates.
  Clicking a flag selects the parts.
- **For AI agents:** edits and get_assembly now return overlap flags automatically; new tools check_design,
  measure, list_library, create_library_item, set_library_parameters, list_tools and call_tool. Strata
  tells Claude Desktop when its tool list changes.

## v0.25 — 2026-11-25
- **STEP imports keep their colours.** Strata reads the colours from the file itself (FreeCAD only keeps them
  with its own window open). Each solid and face gets its colour, e.g. gold pads and a silver shield on an
  ESP32 module. Setting a colour on the part in Strata still overrides them.
- **Big parts draw fast.** A part with more than 400 faces is now drawn as one coloured mesh plus one set of
  edges: 2 objects instead of ~18,000 for the ESP32, and about 35 MB of memory. Faces and edges can still
  be hovered, picked and used for mates as before.

## v0.24 — 2026-11-25
- **Big imported models open fast.** Component models such as an ESP32 module (738 bodies, 5700 faces) used
  to run the window out of memory. Each face shared nothing, so the window used gigabytes; now it uses
  about 300 MB.
- **Import → Bodies**: files with more than 12 bodies come in as one part by default (you want a circuit
  board as one thing to place and measure). Choose One part or Separate parts to override.

## v0.23 — 2026-11-25
- **The tab bar scrolls** when there are more tabs than fit: use the mouse wheel over the tabs, the ‹ › arrows
  at its ends, or the thin scrollbar. The open tab is always scrolled into view. Before, many tabs
  made the whole window wider than the screen.
- Fixed: names sent by AI apps through the MCP bridge on Windows lost their special characters ("·" became "Â·").

## v0.22 — 2026-11-25
- **Tab folders** in the bottom bar, to group Part Designs, Assemblies and Simulations.
  - Right-click a tab → Move to folder → New folder… (or an existing folder). Or drag a tab onto a folder.
  - Click a folder to open or close it. A closed folder shows which of its tabs you're on.
  - Drag tabs to reorder them; drop a tab on the empty bar to take it out of its folder.
  - Right-click a folder to rename or delete it (its tabs stay). The tab list button shows tabs by folder.
- AI agents can organise tabs into folders too (create_tab folder, edit_tab move_to_folder / rename_folder / delete_folder).

## v0.21 — 2026-11-25
- **Import 3D models.** Toolbar → Import (or drag a file onto the window) in a Part Design.
  - STEP, IGES and BREP keep exact faces and edges: sketch on them, fillet, shell, cut.
  - STL, OBJ, 3MF and PLY become solid parts made of triangles. Big meshes are reduced to
    "Max triangles" (60000 by default).
  - Choose the file's units, place it as in the file, centred, or standing on the Top plane, then move
    and rotate it. Each body in the file becomes its own part.
  - The file is kept with your documents, so the import still works if the original is deleted.
- **AI agents can import models too** (import_model tool: a file path, a URL, or the file's data).
- New guide: Help → Import a 3D model.

## v0.20 — 2026-11-24
- **Reorder features.** Drag a feature in the list, or right-click → Move up / Move down.
  - Strata won't let a feature go above something it uses (its sketch, a plane, a part or a
    variable), or below something that uses it. The drop line turns red and it tells you why.
  - The rollback bar stays with the same features.
- **A feature can no longer pick its own result.** While an Extrude (or any feature) is open, clicking
  the faces it is creating is refused with a message, instead of breaking the model.

## v0.19 — 2026-11-24
- **Sketch: Trim, Extend and Split** (toolbar next to Mirror, and the right-click menu).
  - Trim removes the piece of a curve you click, cut back to the curves that cross it. The piece
    turns red before you click.
  - Extend grows a line or arc to the next curve.
  - Split cuts a curve at a point or crossing.
  - New ends stay attached to the curve they were cut at.
- **Sketch regions are split by every curve**. A line through a circle gives two halves
  you can pick separately (Shift+click for several). Construction lines don't split regions.
- **Connect an AI agent → Add**: one click adds Strata to Claude Desktop, Claude Code, Cursor,
  Windsurf, VS Code, Gemini CLI or LM Studio. Other settings are kept, and a backup is made.
  Also available: a Claude Desktop extension (Strata.mcpb) to download, configs to copy, or the MCP
  address.

## v0.18 — 2026-11-24
- **A spinning part on a still model.** Spin a propeller on an aircraft, or a fan in a housing,
  while the rest stays still. Under Flow → More settings → **Something spins**:
  - choose the **Spinning part**;
  - pick a **mate connector** for the spin axis: a round hub face (its axis), a circular edge (its
    centre and axis), a flat face (its centre and normal) or a straight edge;
  - **Flip** reverses the axis.
  The spinning zone is fitted around that part only; its radius and length can be set by hand.
- Results split the propeller (thrust, torque, power, efficiency, Ct/Cp) from the still airframe
  (lift, drag), plus the net total.
- New guide: "Aircraft with a spinning propeller". AI agents: new set_spinning_part tool.

## v0.17 — 2026-11-24
- **Flow inside a part** (pipes, hoses, ducts, nozzles, manifolds). In a Flow simulation choose
  "Inside the part", pick the inlet and outlet end faces, and set a speed or flow rate.
  - For a hollow part, Strata closes the openings with lids and takes the fluid inside. A solid
    modelled as the fluid works too.
  - Results: pressure drop (Pa, mbar, psi), flow rate, inlet and outlet speed, Reynolds number and
    flow regime (laminar or turbulent is chosen automatically), loss coefficient K, pumping power
    and an in/out check.
  - You see the walls coloured by pressure, speed or shear, and slices and streamlines inside
    (streamlines start at the inlet). The part turns see-through.
  - Checked on a straight tube against the textbook pressure drop for laminar flow that is still
    developing: within about 10 %.
  - AI agents: new set_flow_openings tool.
- **Help guides**: the ? button opens step-by-step how-to guides beside the model: getting around,
  first part, bent tube (sweep), strength, airflow around, flow inside, reading flow results, expert
  flow settings and AI agents. Each simulation also has a "How to set this up" link.
- The "Airflow" simulation type is now called "Flow" (air or water, around or inside).

## v0.16 — 2026-11-23
- Airflow results look much better:
  - The part shows its results on its own smooth shape, not the jagged CFD mesh surface.
  - Thin parts (tubes, blades, sheets) get mesh cells several times smaller than their thickness.
  - The 3D flow is kept on a second, finer grid close to the part. Slices are drawn at twice the
    grid resolution and have no holes next to the part.
  - Streamlines start around the part by default (traced both ways), 250 of them, and up to 1200.
    The upstream rake now spans the part instead of the whole tunnel.
- Once Strata finds that the Windows OpenFOAM build can't load its force libraries, it uses
  OpenFOAM in WSL from then on, also after a restart.

## v0.15 — 2026-11-23
- Airflow results in 3D: the solved flow is kept around the part, so you can show
  - a slice along X, Y or Z at any position, coloured by speed, pressure, Cp, vorticity and more,
  - arrows on the slice (spacing, length),
  - streamlines from a rake or the slice, with moving particles,
  - wake shapes (iso-surfaces of speed, pressure, vorticity or Q).
  Each layer has simple on/off chips and an "Adjust" panel for ranges, density and opacity.
- On the part: pressure, Cp, wall shear and y+. Drag and lift over the iterations as a chart.
- Unsteady flow (pimpleFoam): flow time and Courant limit; reports mean drag and lift, lift swing,
  shedding frequency and Strouhal number.
- Experts can add raw OpenFOAM entries to each case file, and open the case folder (case.foam
  opens in ParaView).
- If the Windows OpenFOAM build cannot load its force and field libraries (Smart App Control),
  Strata finishes the results with OpenFOAM in WSL and uses WSL for later runs. Before, forces
  read as zero in that case.
- Splines: interior points can be dragged, double-click adds a point, Delete removes one.
- AI agents can probe the 3D flow at any point and take screenshots of each view.

## v0.14 — 2026-11-23
- Sweep "Follow path" no longer flips the profile where the path changes direction (S-curves came
  out as separate twisted pieces); "Keep orientation" keeps the profile as drawn. A swept tube now
  builds in about 0.15 s.
- The model shows a light mesh first and fills in full detail in the background.
- With a .strata-dev file in the Strata folder, the engine can be restarted over HTTP and open
  windows reload themselves when it comes back with new code.

## v0.13 — 2026-11-23
- Much faster rebuilds:
  - Parts are meshed for display with an angle limit as well as a size limit. A swept tube went
    from 204,000 triangles and 6 s to 20,000 triangles and 0.4 s.
  - Incremental rebuilds: Strata remembers the model after every feature, so editing a feature (or
    previewing it in its dialog) only rebuilds from that feature on. Unchanged parts keep their mesh.
  - Rebuilds that a newer edit replaced are skipped; saving never waits for a rebuild.
- A "Rebuilding…" indicator (with seconds) and a moving bar at the top of the view while the engine
  works, and features that take 0.3 s or more show their rebuild time in the feature list.
- Sweep refuses a path that bends tighter than the profile (the sweep would cut through itself).
- Developers: an engine can start a test engine on another port without any window, if the Strata
  folder has a .strata-dev file; test engines can restart themselves.

## v0.12 — 2026-11-23
- Sweep: sketch curves (lines, arcs, splines) can be picked in the 3D view, so sweep paths and
  other curve fields can be selected.
- Simulation of assemblies: pick an Assembly as the model; parts sit where their mates put them
  and are bonded where they touch, so one part can pull on another. Each part can have its own
  material, plus a custom material (modulus, Poisson ratio, density, strengths). Results list each
  part's safety factor and name the weakest one.
- Airflow keeps the simple setup and adds every setting under More settings / Expert: spinning
  parts (propellers, fans: rpm, axis, rotor radius; results give thrust, torque, power, efficiency,
  figure of merit), angle of attack, yaw, turbulence model, intensity, iterations, convergence,
  tunnel size, refinement levels, wake refinement, boundary layers, custom fluid, reference area.
- Strength: element size setting.
- Airflow no longer fails when Windows Smart App Control blocks some OpenFOAM programs: Strata
  switches to OpenFOAM in WSL.
- AI agents: assembly simulations, per-part and custom materials, all the new airflow settings.

## v0.11 — 2026-11-23
- Variables: the # toolbar button adds a variable (`L = 80`, or an expression of earlier ones).
  Any number field of a feature accepts `=expression` (e.g. `=L/2 + 3`); change the variable and
  every feature that uses it rebuilds. Works for agents, exports and simulations too.
- Math for AI agents:
  - compute: a sandboxed calculator/program runner (Python subset with math functions), so models
    never guess arithmetic.
  - set_variable, and expressions in sketch numbers.
  - Equation sketch curves: NACA 4-digit or custom-coordinate airfoils, parametric x(t)/y(t)
    curves and y = f(x).
  - design_propeller: maximum-efficiency (Adkins-Liebeck minimum induced loss) propeller design
    from diameter, rpm, speed and thrust or power. Predicts thrust, power, torque and efficiency.
  - build_propeller / build_blade: hub, airfoil sections, loft, circular pattern; all ordinary,
    editable features.
- AI agents can now do what a person can: assemblies (instances, mates, moving), tabs (create,
  rename, duplicate, delete), versions (create, restore), feature order and rollback bar, open
  in slicer, screenshots of any tab, and full simulation access (all settings, edit or delete
  loads, progress and residuals, cancel, detailed results with stats, hotspots and probes,
  stale-result detection, materials list).
- Simulation results are saved and come back after Strata restarts.
- Structural meshes use straight-sided quadratic elements: thin curved parts such as propeller
  blades no longer fail with "nonpositive jacobian".
- The engine no longer stops for being idle while an agent call or a simulation is still running.
- Simulation view hides construction planes; the results legend no longer stays on other tabs.

## v0.10 — 2026-11-23
- Sketch dimensions: the dimension appears right after the first click and follows the mouse; the
  next click places it. Clicking a second point (or circle centre / line) instead dimensions
  between the two, e.g. vertex to vertex (horizontal, vertical or aligned by where you move).
- Drag arrows in the viewport for fillet radius, chamfer distance, shell thickness, plane offset,
  linear pattern distance, and angle handles for revolve, circular pattern and line-angle planes.
- More ways to make a plane: offset, through a point, mid plane between two faces/planes, at an
  angle about a line, normal to an edge at a position along it, and through three points, plus
  flip normal. Available to AI agents through create_plane as well.

## v0.9 — 2026-11-23
- Simulation tab (+ menu > Create Simulation), set up in a few clicks:
  - Strength: static stress analysis with CalculiX + Gmsh (both come with FreeCAD). Made for 3D
    printing: the part is modelled as solid walls around a weaker infill core, layers are weaker
    across the print direction, and the safety factor says whether the material or the layer bond
    gives way first. Print presets (light/standard/strong/solid) and orientation, details on demand.
    Fixed supports, forces, pressure, gravity; stress / displacement / safety-factor contours on the
    deformed part, probe readout, live progress with mesh size and solver log.
  - Airflow: OpenFOAM wind tunnel (snappyHexMesh + simpleFoam, k-omega SST): drag, lift, Cd,
    surface pressure and a flow-speed slice, with live residual plot. Runs through WSL when the
    Windows build of OpenFOAM is blocked (e.g. by Smart App Control).
- AI agents can run simulations too: create_simulation, add_simulation_load, update_simulation,
  run_simulation (results appear in the open window).
- Open parts and assemblies straight in an installed slicer (Bambu Studio, OrcaSlicer, PrusaSlicer,
  Cura, Creality Print, ElegooSlicer, SuperSlicer): right-click a part or an assembly instance.
- Solver tools never pop up blocking error dialogs on Windows.

## v0.8 — 2026-11-23
- AI agents can build and edit models: MCP server (HTTP at /mcp, plus a stdio bridge in
  mcp/strata_mcp.py) and a plain HTTP tool API, for Claude, Cursor, Gemini, Grok or any agent.
- 25 tools: documents, sketches (rect, circle, line, polyline, arc, polygon, slot, ellipse, spline),
  extrude, revolve, fillet, chamfer, shell, planes, patterns, mirror, boolean, split, sweep, loft,
  edit/delete features, part names and colours, STEP/STL export, screenshots.
- What agents make is identical to hand-made work: fully defined sketches with real dimensions,
  normal features; changes appear live in the open window, one Ctrl+Z per step; the window
  follows an agent into a new document.
- Docs for LLMs at /llms.txt and /llms-full.txt; docs/AGENT_API.md; menu > "Connect an AI agent".
- Sketcher: tangent line+arc sharing an endpoint is now fully defined (slots no longer stay blue);
  ellipse minor-radius dimension.
- Engine server is threaded (geometry serialised), so screenshots and polling never block.

## v0.7 — 2026-11-23
- Sketch: offset (with distance dimension), mirror about a line, linear and circular patterns.
- Sketch shapes: slot, polygon (3–9 sides), ellipse, spline, tangent arc, centre-point arc.
- Constraints: symmetric, normal, pierce. Grouped sketch toolbar with flyouts.
- Features: sweep (along sketch curves or edges), loft, split (by plane or face),
  derived parts (linked parts from another document).
- Verified on real FreeCAD 1.1.4.

## v0.6 — 2026-11-23
- Sketch snaps to curve intersections and constrains the point to both curves.
- One-click dimensions (Shift+click for between two items). Esc no longer discards a sketch.
- Desktop app launcher (Strata.vbs): Desktop/Start menu shortcuts, hidden engine, idle shutdown.
- HANDOFF.md for continuing in Claude Code.

## v0.5 — 2026-11-22
- Every engine feature verified on real FreeCAD 1.1.4 (Windows).
- Fix: sketch regions sharing a centre (plate and hole) now also match on area.

## v0.4 — 2026-11-22
- Plane, shell, mirror, linear and circular pattern, boolean.
- Sketch Use tool (project part edges). Measurements of the selection.

## v0.3 — 2026-11-22
- Assemblies: mate connectors, fastened / revolute / slider mates, drag parts along free motion.

## v0.2 — 2026-11-22
- Constraint sketcher (solver, blue/black definition, inference, dimensions that drive geometry).
- Extrude drag arrow.

## v0.1 — 2026-11-22
- First build: interface, sketch, extrude, revolve, fillet, chamfer, assemblies (insert).
