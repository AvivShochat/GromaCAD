"""A Studio's state (regen.Studio.snapshot) as a file, to hand it from one process to another and to keep it while a
long feature is being built. All shapes go into one compound in OpenCASCADE's binary format (a megabyte takes about a
hundredth of a second), so shapes that share faces still do; the rest is a pickle that names shapes by their number."""
import io
import os
import pickle

import FreeCAD as App
import Part


def _vec(*a):
    return App.Vector(*a)


def _mat(a):
    return App.Matrix(*a)


def _rot(q):
    return App.Rotation(*q)


def _place(b, q):
    return App.Placement(App.Vector(*b), App.Rotation(*q))


class _Out(pickle.Pickler):
    def __init__(self, fh, shapes):
        super().__init__(fh, 4)
        self.shapes, self.at = shapes, {}

    def persistent_id(self, o):
        if isinstance(o, Part.Shape):
            if o.isNull():
                return "null"
            if id(o) not in self.at:
                self.at[id(o)] = len(self.shapes)
                self.shapes.append(o)
            return self.at[id(o)]
        return None

    def reducer_override(self, o):
        if isinstance(o, App.Vector):
            return _vec, (o.x, o.y, o.z)
        if isinstance(o, App.Matrix):
            return _mat, (tuple(o.A),)
        if isinstance(o, App.Rotation):
            return _rot, (tuple(o.Q),)
        if isinstance(o, App.Placement):
            return _place, (tuple(o.Base), tuple(o.Rotation.Q))
        return NotImplemented


class _In(pickle.Unpickler):
    def __init__(self, fh, shapes):
        super().__init__(fh)
        self.shapes = shapes

    def persistent_load(self, k):
        return Part.Shape() if k == "null" else self.shapes[k]


def save(path, obj):
    """Raises when something in obj can't be written: the caller goes on without the file."""
    shapes, body = [], io.BytesIO()
    _Out(body, shapes).dump(obj)
    if shapes:
        # each in a compound of its own: childShapes() leaves out a shape that equals an earlier one
        Part.makeCompound([Part.makeCompound([x]) for x in shapes]).exportBinary(path + ".shapes")
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        pickle.dump(len(shapes), fh)
        fh.write(body.getvalue())
    os.replace(tmp, path)            # the last step: a file with this name is complete


def load(path):
    with open(path, "rb") as fh:
        n = pickle.load(fh)
        shapes = []
        if n:
            s = Part.Shape()
            s.importBinary(path + ".shapes")
            shapes = [c.childShapes(False, False)[0] for c in s.childShapes(False, False)]
            if len(shapes) != n:
                raise ValueError("%d shapes instead of %d" % (len(shapes), n))
        return _In(fh, shapes).load()


def remove(path):
    for p in (path, path + ".shapes", path + ".part"):
        try:
            os.remove(p)
        except OSError:
            pass
