"""Write a macOS .icns icon from PNG files, with the standard library only (no iconutil, no Pillow), so it can be
built on any OS.

    python scripts/packaging/make_icns.py <out.icns> <icon.png> [<icon.png> ...]

Each PNG is stored as-is in the entry for its pixel size (icp4 16, icp5 32, icp6 64, ic07 128, ic08 256,
ic09 512, ic10 1024 = 512@2x). A PNG whose size has no entry goes into the closest one; macOS scales it.
The repo's ui/groma.icns is made from ui/groma.png this way.
"""
import struct
import sys

TYPES = {16: b"icp4", 32: b"icp5", 64: b"icp6", 128: b"ic07", 256: b"ic08", 512: b"ic09", 1024: b"ic10"}


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG file")
    return struct.unpack(">II", data[16:24])


def icns(pngs):
    entries = {}
    for data in pngs:
        w, h = png_size(data)
        size = min(TYPES, key=lambda s: abs(s - max(w, h)))
        entries[TYPES[size]] = data            # a later file of the same size wins
    body = b"".join(t + struct.pack(">I", 8 + len(d)) + d for t, d in sorted(entries.items()))
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    pngs = [open(p, "rb").read() for p in sys.argv[2:]]
    with open(sys.argv[1], "wb") as f:
        f.write(icns(pngs))


if __name__ == "__main__":
    main()
