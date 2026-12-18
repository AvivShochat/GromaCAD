"""Motion plugin, engine side: the collision check through motion (motion.py). It moves each joint of a Part Design and
each limited revolute / slider mate and whole-instance joint of an assembly through its range, or the Animate set-up,
and finds where parts run into each other on the way. The core's Check design (server.py check_motion,
/api/check/motion, the check_design agent tool) asks for it as the "motion" service; joints, mates and Animate
themselves are core."""
from types import SimpleNamespace


def register(groma):
    def module():
        from . import motion
        return motion

    groma.provide("motion", SimpleNamespace(module=module))
