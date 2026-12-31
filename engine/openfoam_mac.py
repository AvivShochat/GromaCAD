"""OpenFOAM on macOS: finding, installing and starting OpenFOAM.app (https://github.com/gerlero/openfoam-app).

openfoam.com has no Mac download. OpenFOAM.app is a free, separately developed build of it: an app whose disk image
holds OpenFOAM, and a launcher (Contents/Resources/etc/openfoam) that mounts the image and runs one program from it.
The Set up OpenFOAM button (sim.py) downloads it from its GitHub releases into ~/Applications. No Homebrew, no password.

The versions are fixed here with their SHA-256, so what gets installed is exactly what was tested
(tests/openfoam_mac_real.py, .github/workflows/mac-openfoam.yml). To move to a newer one, change the table and rerun that.
"""
import glob
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

import hostos
from usererror import UserError

LAUNCHER = os.path.join("Contents", "Resources", "etc", "openfoam")
RELEASES = "https://github.com/gerlero/openfoam-app/releases/download/"
# (processor, oldest macOS), newest first
BUILDS = [
    dict(arch="arm64", macos=15, version="v2612", bytes=264650953, url=RELEASES + "v2.3.1/openfoam2612-app.zip",
         sha256="1beed9c45049f9c2850ece57dee32a36f9cb575c110a3cee5f26128472b24808"),
    dict(arch="arm64", macos=14, version="v2606", bytes=268436684, url=RELEASES + "v2.2.3/openfoam2606-app-arm64.zip",
         sha256="22456639168cff9fab89335224e5dfe2627e7942e93e99bd0540f60d89679e49"),
    dict(arch="x86_64", macos=13, version="v2506", bytes=263731666, url=RELEASES + "v2.1.2/openfoam2506-app-x86_64.zip",
         sha256="7cbee661ad4cf09e4cf9e45cbdd69a9b21c1415c01c86c81207c28b70d31bcdc"),
]
OLDEST = {"arm64": 14, "x86_64": 13}
DISK_NEEDED = 2 * 10 ** 9        # the download (about 270 MB) and the unpacked app (1.2 GB) side by side


def _out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def machine():
    """(processor, macOS version text). Asked from the system: Python itself can run translated by Rosetta, and an
    older Python calls every new macOS 10.16."""
    arch = "arm64" if _out("/usr/sbin/sysctl", "-n", "hw.optional.arm64") == "1" else "x86_64"
    return arch, _out("/usr/bin/sw_vers", "-productVersion")


def pick(arch=None, version=None):
    """The build for this Mac, or None when there is none."""
    if arch is None:
        arch, version = machine()
    m = re.match(r"\d+", version or "")
    major = int(m.group()) if m else 0
    return next((b for b in BUILDS if b["arch"] == arch and major >= b["macos"]), None)


def unsupported_message(arch=None, version=None):
    if arch is None:
        arch, version = machine()
    return ("Airflow simulation needs macOS %d or later on %s, and this Mac has macOS %s. "
            "Update macOS, then set up OpenFOAM here. Everything else in Groma works without it."
            % (OLDEST[arch], "a Mac with an Apple chip" if arch == "arm64" else "an Intel Mac", version or "of an unknown version"))


def app_folders():
    return [os.path.expanduser("~/Applications"), "/Applications"]


def _version_key(app):
    return [int(x) for x in re.findall(r"\d+", os.path.basename(app))]


def _complete(app):
    return os.path.isfile(os.path.join(app, LAUNCHER)) and bool(glob.glob(os.path.join(app, "Contents", "Resources", "*.dmg")))


def find():
    """{'kind': 'macapp', 'app', 'launcher', 'version'} for the newest OpenFOAM.app installed by the button, by hand or
    by Homebrew; None if there is none."""
    apps = [a for d in app_folders() for a in glob.glob(os.path.join(d, "OpenFOAM*.app")) if _complete(a)]
    if not apps:
        return None
    app = max(apps, key=_version_key)
    return {"kind": "macapp", "app": app, "launcher": os.path.join(app, LAUNCHER),
            "version": os.path.basename(app)[:-len(".app")]}


def run(job, inst, case, app, args=(), on_line=None):
    """Run one OpenFOAM program in a case folder. The launcher mounts the disk image when it isn't mounted yet."""
    try:
        return job.run_proc([inst["launcher"], app] + [str(a) for a in args], case, on_line)
    except RuntimeError as e:
        text = str(e)
        if "different volume is" in text:      # another copy of the same version is mounted
            raise UserError("Another copy of %s is open. Eject its disk in the Finder sidebar, then run again." % inst["version"])
        raise RuntimeError(text.replace("openfoam failed", "%s failed" % app, 1))


# --------------------------------------------------------------------------- setup
def _download(job, build, path):
    total, got, shown, h = build["bytes"], 0, 0.0, hashlib.sha256()
    req = urllib.request.Request(build["url"], headers={"User-Agent": "GromaCAD"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
            while True:
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if time.time() - shown > 0.5 or job.cancelled:
                    shown = time.time()
                    # step() also stops here when the user pressed Cancel
                    job.step("Downloading OpenFOAM %s: %d of %d MB" % (build["version"], got // 10 ** 6, total // 10 ** 6),
                             0.02 + 0.73 * min(1.0, got / total))
    except (urllib.error.URLError, OSError) as e:       # OSError: a dropped connection, or a full disk
        raise UserError("Downloading OpenFOAM stopped (%s). Check the internet connection and press Set up OpenFOAM again."
                        % (getattr(e, "reason", None) or e))
    if got < total:
        raise UserError("The OpenFOAM download was cut short. Press Set up OpenFOAM again.")
    if h.hexdigest() != build["sha256"]:
        raise RuntimeError("The OpenFOAM download isn't the file Groma expects, so it was not installed (%s)" % build["url"])


def _unpack(job, archive, folder):
    job.run_proc(["/usr/bin/ditto", "-x", "-k", archive, folder], folder)      # keeps the app's permissions and signature


def install(job):
    """Download, check, unpack into ~/Applications, and prove that it starts. Nothing is left behind on failure."""
    arch, macos = machine()
    build = pick(arch, macos)
    if not build:
        raise UserError(unsupported_message(arch, macos))
    dest = app_folders()[0]
    name = "OpenFOAM-%s.app" % build["version"]
    final = os.path.join(dest, name)
    os.makedirs(dest, exist_ok=True)
    if os.path.exists(final) and not _complete(final):
        raise UserError("%s in your Applications folder (%s) is incomplete. Move it to the Trash, then press Set up OpenFOAM again."
                        % (name, dest))
    if not os.path.exists(final):
        if shutil.disk_usage(dest).free < DISK_NEEDED:
            raise UserError("OpenFOAM needs 2 GB of free disk space during setup. Free some space, then press Set up OpenFOAM again.")
        tmp = tempfile.mkdtemp(prefix=".groma-openfoam-", dir=dest)    # same disk as the app, so the last step is a rename
        try:
            archive = os.path.join(tmp, "openfoam.zip")
            _download(job, build, archive)
            job.step("Unpacking OpenFOAM (1.2 GB)", 0.78)
            _unpack(job, archive, tmp)
            if not _complete(os.path.join(tmp, name)):
                raise RuntimeError("The OpenFOAM download has no working %s in it" % name)
            os.rename(os.path.join(tmp, name), final)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    job.step("Starting OpenFOAM for the first time", 0.9)
    inst = {"kind": "macapp", "app": final, "launcher": os.path.join(final, LAUNCHER), "version": name[:-len(".app")]}
    run(job, inst, tempfile.gettempdir(), "simpleFoam", ["-help"])
    return inst
