"""GromaCAD project files (.groma): one document packed into a zip that can be saved anywhere on disk, sent
to another computer and opened there.

Layout of a .groma file (a plain zip; see docs/PROJECT_FORMAT.md):

    manifest.json        format name + version, app version, document id/name, times, list of entries
    document.json        the document exactly as the app keeps it (tabs, features, versions, folders ...)
    assets/<file>        imported model files (STEP, STL ...) and pictures that Import and Photo features and sketches refer to, by file name
    refs/<name>.json     other documents that Derived features take parts from (one level of copies)
    results/<tab>.json   stored simulation / generative results of this document's tabs (optional)
    results/fields/<f>   generative density fields the results point at
    thumbnail.png        a picture of the model (optional)

Nothing inside holds an absolute path: imported files are referred to by their content-named file name, which
is all the document ever stored. Geometry caches are not included; the engine rebuilds on open.

This module only reads and writes files; server.py owns where the app keeps documents and what is linked.
"""
import datetime
import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile

import comments

FORMAT = "groma-project"
FORMAT_VERSION = 1          # bump when the layout or the document schema changes in a way old readers misread
MIN_READER_VERSION = 1      # oldest reader that can still open what this version writes
EXT = ".groma"
MIME = "application/vnd.gromacad.project+zip"

MAX_ENTRY = 600 * 1024 * 1024      # one entry, uncompressed
MAX_TOTAL = 2 * 1024 * 1024 * 1024  # whole archive, uncompressed (zip-bomb guard)
SAFE_ENTRY = re.compile(r"^(manifest\.json|document\.json|thumbnail\.png|assets/[\w.\- ]{1,120}|refs/[\w\- ]{1,80}\.json|"
                        r"results/[\w\-]{1,80}\.json|results/fields/[\w.\-]{1,160})$")


class ProjectError(Exception):
    """A user-facing problem with a project file."""


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def safe_key(s):
    """How sim results and fields are keyed on disk (same rule as server.sim_file / _docKey)."""
    return re.sub(r"[^\w\-]", "_", s or "")


# --------------------------------------------------------------------------- migrations
# Each entry upgrades (manifest, doc) written as format N to N+1. Add one whenever FORMAT_VERSION goes up.
MIGRATIONS = {
    # 1: lambda manifest, doc: (manifest, doc),
}


def migrate(manifest, doc):
    v = int(manifest.get("format_version") or 1)
    while v < FORMAT_VERSION:
        fn = MIGRATIONS.get(v)
        if fn:
            manifest, doc = fn(manifest, doc)
        v += 1
        manifest["format_version"] = v
    return manifest, doc


# --------------------------------------------------------------------------- what a document refers to
def _all_features(doc):
    for t in doc.get("tabs") or []:
        for f in t.get("features") or []:
            yield f
        for it in t.get("items") or []:          # Library items are small Part Designs
            for f in it.get("features") or []:
                yield f
    for v in doc.get("versions") or []:          # versions are full snapshots and may import other files
        snap = v.get("snapshot") or {}
        if snap is not doc:
            for f in _all_features(snap):
                yield f


def traced_pictures(doc):
    """Pictures placed behind sketches to trace (sketch.pictures)"""
    return {os.path.basename(p["file"]) for f in _all_features(doc) if f.get("type") == "sketch"
            for p in (f.get("sketch") or {}).get("pictures") or [] if isinstance(p, dict) and isinstance(p.get("file"), str) and p["file"]}


def imported_files(doc):
    """files in documents/_files the document needs: imported models, pictures behind sketches, and the pictures kept with its comments"""
    return sorted(comments.pictures(doc) | traced_pictures(doc) | {os.path.basename(f["file"]) for f in _all_features(doc)
                   if f.get("type") in ("import", "photo") and isinstance(f.get("file"), str) and f["file"]})


def derived_docs(doc):
    return sorted({f["doc"] for f in _all_features(doc)
                   if f.get("type") == "derived" and isinstance(f.get("doc"), str) and f["doc"]})


# --------------------------------------------------------------------------- write
def stored_results(doc, name, sim_file, field_dir):
    """The stored simulation / generative results of the document's tabs: [(arc path, bytes, kind, extra)].
    Shared by project files (when results are included) and standalone results files."""
    out = []
    for t in doc.get("tabs") or []:
        p = sim_file(name, t.get("id") or "") if sim_file else None
        if not p or not os.path.isfile(p):
            continue
        with open(p, "rb") as fh:
            data = fh.read()
        extra = {"tab": t["id"], "tab_name": t.get("name"), "tab_type": t.get("type")}
        out.append(("results/%s.json" % safe_key(t["id"]), data, "result", extra))
        try:
            fld = (json.loads(data).get("result") or {}).get("field")
        except Exception:
            fld = None
        if fld and field_dir and os.path.isfile(os.path.join(field_dir, os.path.basename(fld))):
            with open(os.path.join(field_dir, os.path.basename(fld)), "rb") as fh:
                out.append(("results/fields/" + os.path.basename(fld), fh.read(), "field", {"tab": t["id"]}))
    return out


def pack(doc, name, files_dir, read_doc=None, sim_file=None, field_dir=None, thumbnail=None,
         include_results=False, app_version="", created=None):
    """The bytes of a .groma file for document `doc` called `name`.

    files_dir: where imported model files live (documents/_files). read_doc(name) -> other document or None, for
    Derived parts. sim_file(doc, tab) -> path of a stored result. thumbnail: PNG bytes. Returns (bytes, manifest)."""
    doc = json.loads(json.dumps(doc))
    doc.pop("_rev", None)
    doc["name"] = name
    if not doc.get("id"):
        doc["id"] = uuid.uuid4().hex
    entries, missing = [], []

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        def put(arc, data, kind, **extra):
            z.writestr(arc, data)
            entries.append(dict({"path": arc, "kind": kind, "size": len(data),
                                 "sha1": hashlib.sha1(data).hexdigest()}, **extra))

        put("document.json", json.dumps(doc, indent=1).encode("utf-8"), "document")

        # documents that Derived features read (one level: their own references are not followed)
        refs = {}
        for other in derived_docs(doc):
            if other == name or not read_doc:
                continue
            od = read_doc(other)
            if od is None:
                missing.append({"kind": "document", "name": other})
                continue
            od.pop("_rev", None)
            od.pop("comments", None)          # notes about that document are not part of what this one uses
            refs[other] = od
            put("refs/%s.json" % other, json.dumps(od).encode("utf-8"), "ref", name=other)

        # imported model files of this document and of the referenced ones
        files = set(imported_files(doc))
        for od in refs.values():
            files.update(imported_files(od))
        for fn in sorted(files):
            p = os.path.join(files_dir, fn) if files_dir else None
            if not p or not os.path.isfile(p):
                missing.append({"kind": "asset", "name": fn})
                continue
            with open(p, "rb") as fh:
                put("assets/" + fn, fh.read(), "asset")

        # simulation / generative results of this document's tabs: only when asked for (they can be large and
        # are often not meant for the recipient; they can also be sent on their own as a .gromaresults file)
        if include_results:
            for arc, data, kind, extra in stored_results(doc, name, sim_file, field_dir):
                put(arc, data, kind, **extra)

        if thumbnail:
            put("thumbnail.png", thumbnail, "thumbnail")

        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "min_reader_version": MIN_READER_VERSION,
            "mime": MIME,
            "app": "GromaCAD",
            "app_version": app_version,
            "doc_id": doc["id"],
            "name": name,
            "created": created or _now_iso(),
            "modified": _now_iso(),
            "document": "document.json",
            "entries": entries,
            "missing": missing,
        }
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
    return buf.getvalue(), manifest


def write_atomic(path, data):
    """Write next to the target and swap it in, so a crash never leaves half a project file."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    for k in range(40):          # Windows: a virus scanner or sync client may hold the old file for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if k == 39:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            time.sleep(0.05)


# --------------------------------------------------------------------------- read
def read(path_or_bytes):
    """Open a .groma file. Returns {"manifest", "doc", "assets": {file: bytes}, "refs": {name: doc},
    "results": {tab: bytes}, "fields": {file: bytes}, "thumbnail": bytes|None, "warnings": [..]}.
    Raises ProjectError for files that are not projects, are damaged, or need a newer app."""
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    try:
        z = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as e:
        raise ProjectError("This isn't a GromaCAD project file (%s)" % e)
    with z:
        infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
        if "manifest.json" not in infos:
            raise ProjectError("This isn't a GromaCAD project file (no manifest.json)")
        total = 0
        for n, i in infos.items():
            if not SAFE_ENTRY.match(n) or ".." in n:
                raise ProjectError("The project file holds an unexpected entry: %r" % n)
            if i.file_size > MAX_ENTRY:
                raise ProjectError("An entry of the project file is too large: %s" % n)
            total += i.file_size
        if total > MAX_TOTAL:
            raise ProjectError("The project file is too large to open")

        def get(n, limit=MAX_ENTRY):
            with z.open(infos[n]) as fh:      # read at most what the header claims (+1 to catch liars)
                data = fh.read(min(infos[n].file_size, limit) + 1)
            if len(data) > infos[n].file_size:
                raise ProjectError("The project file is damaged (%s)" % n)
            return data

        try:
            manifest = json.loads(get("manifest.json", 4 * 1024 * 1024))
        except ValueError:
            raise ProjectError("The project file's manifest is damaged")
        if manifest.get("format") != FORMAT:
            raise ProjectError("This isn't a GromaCAD project file (format %r)" % manifest.get("format"))
        warnings = []
        fv = int(manifest.get("format_version") or 1)
        need = int(manifest.get("min_reader_version") or fv)
        if need > FORMAT_VERSION:
            raise ProjectError("This project was saved by a newer GromaCAD (%s, project format %d). "
                               "Update GromaCAD to open it." % (manifest.get("app_version") or "unknown version", fv))
        if fv > FORMAT_VERSION:
            warnings.append("This project was saved by a newer GromaCAD (%s). It opens, but parts that need the newer "
                            "version may be missing or ignored." % (manifest.get("app_version") or "unknown version"))
        dname = manifest.get("document") or "document.json"
        if dname not in infos:
            raise ProjectError("The project file has no document in it")
        try:
            doc = json.loads(get(dname).decode("utf-8"))
        except ValueError:
            raise ProjectError("The project's document is damaged")
        if not isinstance(doc, dict) or not isinstance(doc.get("tabs"), list):
            raise ProjectError("The project's document is damaged (no tabs)")

        sums = {e.get("path"): e.get("sha1") for e in manifest.get("entries") or []}
        out = {"assets": {}, "refs": {}, "results": {}, "fields": {}, "thumbnail": None}
        for n in infos:
            if n in ("manifest.json", dname):
                continue
            data = get(n)
            if sums.get(n) and hashlib.sha1(data).hexdigest() != sums[n]:
                warnings.append("%s is damaged and was skipped" % n)
                continue
            if n.startswith("assets/"):
                out["assets"][n[7:]] = data
            elif n.startswith("refs/"):
                try:
                    out["refs"][n[5:-5]] = json.loads(data.decode("utf-8"))
                except ValueError:
                    warnings.append("%s is damaged and was skipped" % n)
            elif n.startswith("results/fields/"):
                out["fields"][n[15:]] = data
            elif n.startswith("results/"):
                tab = next((e.get("tab") for e in manifest.get("entries") or [] if e.get("path") == n), None)
                out["results"][tab or n[8:-5]] = data
            elif n == "thumbnail.png":
                out["thumbnail"] = data
        for m in manifest.get("missing") or []:
            warnings.append("The sender's copy had no %s “%s”, so it isn't in the project" %
                            ("imported file" if m.get("kind") == "asset" else "document", m.get("name")))
        manifest, doc = migrate(manifest, doc)
        # newer = written by a newer format this reader can still open: saving it back would write it in the older
        # format and drop what the newer version added, so the app opens such a file only as an unlinked copy
        out.update(manifest=manifest, doc=doc, warnings=warnings, newer=fv > FORMAT_VERSION)
        return out


# --------------------------------------------------------------------------- standalone results files
# Simulation / generative results are not in a project file unless asked for. They can be sent on their own as a
# .gromaresults zip: manifest.json (format "groma-results", the document id + name they belong to, and per entry
# the tab id, name and type) + results/<tab>.json + results/fields/<file>. Importing matches the document by id
# and the results by tab id.
RESULTS_FORMAT = "groma-results"
RESULTS_FORMAT_VERSION = 1
RESULTS_EXT = ".gromaresults"
RESULTS_MIME = "application/vnd.gromacad.results+zip"
SAFE_RESULTS_ENTRY = re.compile(r"^(manifest\.json|results/[\w\-]{1,80}\.json|results/fields/[\w.\-]{1,160})$")


def pack_results(doc, name, sim_file, field_dir, app_version="", tabs=None):
    """The bytes of a .gromaresults file with the stored results of document `doc` (only tabs in `tabs` when given).
    Returns (bytes, manifest); manifest["entries"] is empty when the document has no stored results."""
    items = stored_results(doc, name, sim_file, field_dir)
    if tabs:
        items = [i for i in items if i[3].get("tab") in set(tabs)]
    entries = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for arc, data, kind, extra in items:
            z.writestr(arc, data)
            entries.append(dict({"path": arc, "kind": kind, "size": len(data), "sha1": hashlib.sha1(data).hexdigest()}, **extra))
        manifest = {"format": RESULTS_FORMAT, "format_version": RESULTS_FORMAT_VERSION, "min_reader_version": 1,
                    "mime": RESULTS_MIME, "app": "GromaCAD", "app_version": app_version,
                    "doc_id": doc.get("id"), "name": name, "created": _now_iso(), "entries": entries}
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
    return buf.getvalue(), manifest


def read_results(path_or_bytes):
    """Open a .gromaresults file: {"manifest", "results": {tab: bytes}, "fields": {file: bytes}, "warnings"}."""
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    try:
        z = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as e:
        raise ProjectError("This isn't a GromaCAD results file (%s)" % e)
    with z:
        infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
        if "manifest.json" not in infos:
            raise ProjectError("This isn't a GromaCAD results file (no manifest.json)")
        try:
            fmt = json.loads(z.read("manifest.json") if infos["manifest.json"].file_size < 4 * 1024 * 1024 else b"{}").get("format")
        except ValueError:
            fmt = None
        if fmt == FORMAT:
            raise ProjectError("This is a project file (.groma), not a results file: open it with Open project file")
        total = 0
        for n, i in infos.items():
            if not SAFE_RESULTS_ENTRY.match(n) or ".." in n:
                raise ProjectError("The results file holds an unexpected entry: %r" % n)
            if i.file_size > MAX_ENTRY:
                raise ProjectError("An entry of the results file is too large: %s" % n)
            total += i.file_size
        if total > MAX_TOTAL:
            raise ProjectError("The results file is too large to open")

        def get(n):
            with z.open(infos[n]) as fh:
                data = fh.read(infos[n].file_size + 1)
            if len(data) > infos[n].file_size:
                raise ProjectError("The results file is damaged (%s)" % n)
            return data

        try:
            manifest = json.loads(get("manifest.json"))
        except ValueError:
            raise ProjectError("The results file's manifest is damaged")
        if manifest.get("format") == FORMAT:
            raise ProjectError("This is a project file (.groma), not a results file: open it with Open project file")
        if manifest.get("format") != RESULTS_FORMAT:
            raise ProjectError("This isn't a GromaCAD results file (format %r)" % manifest.get("format"))
        if int(manifest.get("min_reader_version") or 1) > RESULTS_FORMAT_VERSION:
            raise ProjectError("These results were saved by a newer GromaCAD (%s). Update GromaCAD to import them."
                               % (manifest.get("app_version") or "unknown version"))
        by_path = {e.get("path"): e for e in manifest.get("entries") or []}
        out = {"manifest": manifest, "results": {}, "fields": {}, "warnings": []}
        for n in infos:
            if n == "manifest.json":
                continue
            data = get(n)
            e = by_path.get(n) or {}
            if e.get("sha1") and hashlib.sha1(data).hexdigest() != e["sha1"]:
                out["warnings"].append("%s is damaged and was skipped" % n)
                continue
            if n.startswith("results/fields/"):
                out["fields"][n[15:]] = data
            else:
                out["results"][e.get("tab") or n[8:-5]] = data
        return out


def peek(path):
    """Just the manifest (for the recent-files list), or None."""
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read("manifest.json"))
    except Exception:
        return None


def read_thumbnail(path):
    try:
        with zipfile.ZipFile(path) as z:
            return z.read("thumbnail.png")
    except Exception:
        return None
