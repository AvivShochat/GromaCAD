"""The features a user keeps for every document: one .groma-feature file each (the same file Export makes) in the
plugin's data folder, plus the examples that come with the plugin. Nothing in them runs here: code is only parsed."""
import glob
import hashlib
import json
import os
import re
import threading

from groma_sdk import UserError, describe_script

FORMAT = "groma-feature/1"
EXT = ".groma-feature"
EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")
LOCK = threading.Lock()


def _comment(code):
    """the comment at the top of a script: what it says about itself"""
    out = []
    for line in code.splitlines():
        if not line.startswith("#"):
            break
        out.append(line.lstrip("# ").strip())
    return " ".join(out)


class Collection:
    def __init__(self, groma):
        self.groma = groma

    def _path(self, fid):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", fid):
            raise UserError("No saved feature %r" % fid)
        return os.path.join(self.groma.data_dir, fid + EXT)

    def entries(self):
        """[{id, name, description, author, code, features: [{label, icon, params}], example, error}]"""
        out = []
        for p in sorted(glob.glob(os.path.join(self.groma.data_dir, "*" + EXT))):
            try:
                with open(p, encoding="utf-8") as fh:
                    d = json.load(fh)
                out.append(self._entry(os.path.basename(p)[:-len(EXT)], d["name"], d["code"], d.get("description") or "", d.get("author") or ""))
            except (OSError, ValueError, KeyError, TypeError) as e:
                self.groma.log("cannot read %s: %s", p, e, level="warn")
        for p in sorted(glob.glob(os.path.join(EXAMPLES, "*.groma-script"))):
            with open(p, encoding="utf-8") as fh:
                code = fh.read()
            e = self._entry(os.path.basename(p).split(".")[0], "", code, _comment(code), "GromaCAD")
            e["example"], e["name"] = True, e["features"][0]["label"] if e["features"] else e["id"]
            out.append(e)
        return out

    @staticmethod
    def _entry(fid, name, code, description, author):
        d = describe_script(code)
        return {"id": fid, "name": name, "description": description, "author": author, "code": code, "features": d["features"],
                "error": None if d["ok"] else d["errors"][0]["message"], "example": False}

    def find(self, label):
        """(entry, feature spec) of a feature by its label: the user's own first, then the examples"""
        want = str(label).strip().lower()
        for e in self.entries():
            for f in e["features"]:
                if f["label"].lower() == want:
                    return e, f
        return None, None

    def save(self, code, name=None, description="", author="", replace=False):
        code = str(code or "")
        d = describe_script(code)
        if not d["ok"]:
            e = d["errors"][0]
            raise UserError("The code has an error: %s%s" % ("line %d: " % e["line"] if e["line"] else "", e["message"]))
        if not d["features"]:
            raise UserError("The code has no feature to save")
        name = (str(name or "").strip() or d["features"][0]["label"])[:80]
        fid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "feature-" + hashlib.sha256(name.encode()).hexdigest()[:8]
        pkg = {"format": FORMAT, "name": name, "version": "1.0", "author": str(author)[:80], "description": str(description)[:2000],
               "features": [{"fn": f["label"], "label": f["label"], "icon": f["icon"]} for f in d["features"]], "code": code,
               "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest()}
        with LOCK:
            p = self._path(fid)
            if os.path.exists(p) and not replace:
                with open(p, encoding="utf-8") as fh:
                    if json.load(fh).get("code") != code:
                        return {"exists": True, "id": fid, "name": name}
            with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as fh:
                json.dump(pkg, fh, indent=1, ensure_ascii=False)
            os.replace(p + ".tmp", p)
        return {"saved": True, "id": fid, "name": name}

    def remove(self, fid):
        with LOCK:
            p = self._path(fid)
            if not os.path.exists(p):
                raise UserError("No saved feature %r" % fid)
            os.remove(p)
        return fid
