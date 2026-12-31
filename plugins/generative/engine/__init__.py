"""Generative plugin, engine side: topology optimisation and the smooth printable body of a Generative Part
(generative.py, topopt.py; numpy and scipy, imported on first use), offered to the core as the "generative" service
(the core runs it as a job and stores the result like a simulation: server.py start_gen, /api/gen/*), and the
Generative Part agent tools (agent_tools.py)."""
from types import SimpleNamespace


def register(groma):
    def module():
        """generative.py, imported on first use (it needs numpy + scipy). Raises ImportError when they are missing."""
        from . import generative
        return generative

    groma.provide("generative", SimpleNamespace(module=module))

    from .agent_tools import TOOLS
    for name, description, props, required, fn in TOOLS:
        groma.agent_tool(name, description, props, required, fn=fn)

    groma.tab_kind("generative", "Generative Part")
