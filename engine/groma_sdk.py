"""What a plugin's engine code may import from GromaCAD: `from groma_sdk import AgentError, Session`.

The names below are part of the plugin API (docs/PLUGINS.md): they keep working while PLUGIN_API_VERSION has the same
major number. The core's own modules (regen.py, agent.py ...) can be moved around freely as long as this table still
finds the names. A plugin that imports those modules directly may stop working with any update.

Names are looked up when they are first used, so importing this module never pulls in FreeCAD. The geometry names need
FreeCAD: import them inside the functions that build geometry, or in a module that only those functions import.
"""
import importlib

NAMES = {
    # problems the user should see
    "FeatureError": "plugins",          # in a feature build: the feature turns red with the message
    "UserError": "usererror",           # anywhere else: a plain message, no error report
    "report_progress": "progress",      # report_progress(done, total, "view"): real progress of the present work; also where Stop ends it
    # geometry (FreeCAD only)
    "V": "regen", "vec": "regen", "is_planar": "regen", "part_size": "regen", "part_volume": "regen", "plane_frame_from_face": "regen", "set_face_colours": "regen", "files_dir": "regen",
    # custom features (Groma Script): check code without running it
    "describe_script": "featlang",
    # agent tools: fn(host, args)
    "AgentError": "agent", "Session": "agent", "uid": "agent", "next_name": "agent", "find_tab": "agent", "active_tab": "agent", "tab_folder": "agent",
    "studio_by_id": "agent", "studio_parts": "agent", "find_asm": "agent", "library_items": "agent", "curve_refs": "agent", "describe_load": "agent",
    # configurations: the inputs of a Part Design or Library item, their values for a studio id, and those values as text (1.3)
    "config_inputs": "agent", "config_values": "agent", "config_id": "agent",
    # {id: {name, rho (g/cm3), E ...}}, what the simulator knows (1.3)
    "MATERIALS": "sim",
    # agent tool parameter descriptions
    "NUM": "agent", "num": "live",      # a number field that also takes "=expression", and float() for its value (1.4)
    "PART": "agent", "PARTS": "agent", "FACES": "agent", "EDGES": "agent", "REGIONS": "agent",
}
__all__ = sorted(NAMES)


def __getattr__(name):
    if name not in NAMES:
        raise AttributeError("groma_sdk has no %r (docs/PLUGINS.md lists what plugins can use)" % name)
    return getattr(importlib.import_module(NAMES[name]), {"report_progress": "report"}.get(name, name))
