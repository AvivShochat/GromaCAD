"""Write a macOS .icns icon from PNG files, with the standard library only (no iconutil, no Pillow), so it can be
built on any OS.

    python scripts/packaging/make_icns.py <out.icns> <icon.png|icon.ico> [...]

Each PNG is stored as-is in the entry for its pixel size (icp4 16, icp5 32, icp6 64, ic07 128, ic08 256,
ic09 512, ic10 1024 = 512@2x). A PNG whose size has no entry goes into the closest one, unless an image of
exactly that size is given too; macOS scales it. A Windows .ico contributes its PNG-compressed images.
The repo's ui/groma.icns is made with:  python scripts/packaging/make_icns.py ui/groma.icns ui/groma.ico
"""
import struct
import sys

TYPES = {16: b"icp4", 32: b"icp5", 64: b"icp6", 128: b"ic07", 256: b"ic08", 512: b"ic09", 1024: b"ic10"}


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG file")
    return struct.unpack(">II", data[16:24])


def ico_pngs(data):
    """The PNG-compressed images of a .ico file (BMP entries are skipped)."""
    out = []
    for i in range(struct.unpack("<HHH", data[:6])[2]):
        size, off = struct.unpack("<II", data[14 + 16 * i:22 + 16 * i])
        img = data[off:off + size]
        if img[:8] == b"\x89PNG\r\n\x1a\n":
            out.append(img)
    return out


def icns(pngs):
    entries = {}                               # type -> (distance from the entry's size, png)
    for data in pngs:
        px = max(png_size(data))
        size = min(TYPES, key=lambda s: abs(s - px))
        if TYPES[size] not in entries or abs(size - px) <= entries[TYPES[size]][0]:
            entries[TYPES[size]] = (abs(size - px), data)   # the closest size wins; a later equal one too
    body = b"".join(t + struct.pack(">I", 8 + len(d)) + d for t, (_, d) in sorted(entries.items()))
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    pngs = []
    for p in sys.argv[2:]:
        data = open(p, "rb").read()
        pngs += ico_pngs(data) if p.lower().endswith(".ico") else [data]
    with open(sys.argv[1], "wb") as f:
        f.write(icns(pngs))


if __name__ == "__main__":
    main()
