"""The guide for AI agents, one topic at a time (the get_guide tool). The text is docs/llms-guide.md, the same that
/llms-full.txt is made of: an agent that can't open a page on this computer gets it here. A new tool needs its name in a topic
below, and a new section of the guide too (tests/guide_test.py checks both)."""
import os
import re

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "llms-guide.md")

# topic: (when to read it, headings in llms-guide.md, tools)
TOPICS = {
    "basics": ("start here for modelling: habits, planes, how to name faces, edges, regions and parts",
               ["Coordinates and units", "Selecting things (no clicking needed)", "Good habits", "What the tools answer", "Changing a design", "Tools missing from your list"],
               ["list_documents", "create_document", "rename_document", "get_document", "get_feature", "get_part_geometry", "update_feature",
                "delete_feature", "move_feature", "set_rollback", "set_part_properties", "versions", "list_tools", "call_tool", "get_guide"]),
    "sketches": ("drawing shapes, text, curves and airfoils; DXF files and pictures to trace",
                 ["Sketch shapes (create_sketch / update_sketch `entities`)", "DXF drawings and pictures in a sketch"],
                 ["create_sketch", "update_sketch", "create_plane", "import_dxf", "trace_picture"]),
    "parts": ("solid parts: extrude, revolve, screw holes, fillets, shells, ribs, draft",
              ["Parts from sketches", "Patterns and copies"],
              ["extrude", "revolve", "hole", "fillet", "chamfer", "max_edge_size", "shell", "rib", "draft", "linear_pattern", "circular_pattern",
               "curve_pattern", "sketch_pattern", "fill_pattern", "mirror", "transform", "boolean", "split", "derive_parts"]),
    "variables": ("sizes the user can change later, calculations, one design in several versions",
                  ["Math, variables and expressions", "Configurations (one design, several versions)"],
                  ["set_variable", "compute", "set_configuration_inputs", "set_configuration", "get_configurations"]),
    "curves_and_surfaces": ("sweeps, lofts, springs, 3D curves, surface bodies",
                            ["Sweeps, lofts and 3D curves", "Springs and threads", "Surfaces"],
                            ["sweep", "loft", "helix", "thread", "curve_through_points", "project_curve", "intersection_curve", "thicken",
                             "offset_surface", "fill_surface", "knit", "trim_surface", "delete_face"]),
    "imported_models": ("STEP, STL and other files, and changing parts that have no history",
                        ["Importing a 3D model", "Moving faces, engraving, threads, removing fillets"],
                        ["import_model", "move_face", "reverse_fillet", "delete_face", "wrap", "thread"]),
    "photos": ("a picture, logo or lithophane on a part", ["Photos and logos"], ["add_photo", "wrap"]),
    "assemblies": ("putting parts together, mates, moving mechanisms, fitting a part to its neighbours",
                   ["Assemblies, tabs, versions, order", "Part motion (joints)", "A part that fits its neighbours (edit in place)"],
                   ["get_assembly", "add_instance", "transform_instance", "add_mate", "add_mate_relation", "edit_assembly", "pattern_instance",
                    "add_joint", "edit_joint", "set_joint_value", "edit_in_place", "play_motion", "create_tab", "edit_tab"]),
    "standard_parts": ("screws, nuts, bearings, electronics, and your own reusable models", ["Libraries of standard parts"],
                       ["list_library", "create_library_item", "set_library_parameters", "edit_library_item", "add_instance"]),
    "parts_lists": ("bill of materials, masses, part numbers", ["Parts lists (bill of materials)"],
                    ["get_parts_list", "set_parts_list", "set_part_details", "export_parts_list"]),
    "drawings": ("technical drawings with views, dimensions and a title block, as PDF or DXF", ["Technical drawings"],
                 ["create_drawing", "get_drawing", "set_drawing_sheet", "add_drawing_view", "add_drawing_dimension", "add_drawing_note",
                  "add_balloons", "move_drawing_item", "delete_drawing_item", "export_drawing"]),
    "sheet_metal": ("bent sheet and foam board, cutting templates", ["Sheet metal and foam board"],
                    ["sheet_metal_base", "edge_flange", "fold", "flat_pattern", "export_flat_pattern"]),
    "frames": ("frames from tubes, profiles and timber, with a cut list", ["Frames from standard beams"],
               ["add_frame", "list_beam_profiles", "get_cut_list"]),
    "simulation": ("strength, airflow, flow in pipes, spinning propellers", ["Simulation"],
                   ["create_simulation", "get_simulation", "update_simulation", "add_simulation_load", "edit_simulation_load", "run_simulation",
                    "simulation_status", "cancel_simulation", "get_simulation_results", "list_materials", "set_flow_openings",
                    "set_spinning_part", "export_simulation_results", "import_simulation_results"]),
    "generative": ("the lightest shape that holds a load (topology optimisation)", ["Generative Part (topology optimisation)"],
                   ["create_generative_part", "set_generative_part", "add_generative_load", "run_generative_part", "get_generative_part",
                    "export_generative_part"]),
    "propellers_and_wings": ("propellers, fans, blades and wings", ["Propellers, fans, wings and blades"],
                             ["design_propeller", "build_propeller", "build_blade"]),
    "custom_features": ("something GromaCAD has no tool for: gears, lattices, knurls", ["Features Groma doesn't have (custom features)"],
                        ["get_feature_language", "list_custom_features", "create_custom_feature", "add_custom_feature", "get_custom_feature",
                         "remove_saved_feature"]),
    "checking": ("mistakes, clearances, thin walls, looking inside, when something is stuck", ["Checking your work"],
                 ["check_design", "measure", "check_surfaces", "screenshot", "read_log"]),
    "window_and_comments": ("what the user has selected, showing them something, comments they pinned",
                            ["What the user is pointing at, and their comments", "Showing things in the user's window"],
                            ["get_view", "set_view", "select", "set_visibility", "play_motion", "run_window_command", "list_window_commands",
                             "list_comments", "get_comment_picture", "answer_comment", "add_comment", "edit_comment", "delete_comment",
                             "show_comment"]),
    "files": ("saving and opening project files, exporting for printing or other CAD apps", ["Files and export"],
              ["save_project_file", "open_project_file", "project_file_status", "stop_project_file", "export_part", "open_in_slicer",
               "export_flat_pattern", "export_drawing", "export_parts_list"]),
}
BRIEF = ("GromaCAD's tools by topic. Before you begin a kind of work, call get_guide with its topic (or a list of topics) for instructions "
         "and examples; skip the others. Use the tool made for the job (hole, rib, patterns, library screws) instead of a cut that looks the "
         "same. Put sizes the user may change in variables. Change features instead of rebuilding them.")
ELSEWHERE = ["Connecting", "Tools", "Recipes"]      # how to connect, and headings that only hold others


def sections():
    """heading -> text, for every ## and ### of the guide"""
    with open(PATH, encoding="utf-8") as f:
        parts = re.split(r"^##(?:#)? (.+)$", f.read(), flags=re.M)
    return {h.strip(): t.strip() for h, t in zip(parts[1::2], parts[2::2])}


def text(headings):
    have = sections()
    return "\n\n".join("## %s\n\n%s" % (h, have[h]) for h in headings)


def topic(name, tools):
    """tools: names of the tools there are (a plugin that is off takes its tools along)"""
    about, headings, names = TOPICS[name]
    return {"topic": name, "about": about, "tools": [t for t in names if t in tools], "guide": text(headings)}


def start(tools):
    """What an agent reads first: the tools by kind of work, one line each, and only the habits that matter most. It is short on
    purpose (tests/guide_test.py), the rest is in the topics."""
    lines = ["%s (%s): %s" % (k, about, ", ".join(t for t in names if t in tools)) for k, (about, _, names) in TOPICS.items()
             if any(t in tools for t in names)]
    return {"guide": BRIEF + "\n\n" + "\n".join(lines)}
