"""Pictures as arrays, without an imaging library: PNG files read and written with zlib and numpy, other formats turned into
PNG by FreeImage (it comes with FreeCAD), and the outlines of a picture's shapes."""
import ctypes
import glob
import os
import struct
import sys
import tempfile
import zlib

import numpy as np
from groma_sdk import UserError

MAX_SIDE = 1600             # pixels: what a kept picture is made smaller to
MAX_PIXELS = 60_000_000     # larger files are refused before they are unpacked


# ------------------------------------------------------------------ PNG
def read_png(data):
    """PNG bytes -> array [rows, columns, 4] of 0..255 (red, green, blue, opacity); the first row is the top one."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise UserError("The picture can't be read: it is not a PNG file")
    at, head, idat, plte, trns = 8, None, [], None, None
    while at + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + n]
        at += 12 + n
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            plte = np.frombuffer(body, np.uint8).reshape(-1, 3)
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if not head or not idat:
        raise UserError("The picture file is damaged")
    w, h, depth, colour, _, _, interlaced = head
    if w * h > MAX_PIXELS:
        raise UserError("The picture is too large (%d x %d pixels)" % (w, h))
    if interlaced:
        raise UserError("Interlaced PNG files can't be read. Save the picture again without interlacing")
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour]
    bpp = max(1, ch * depth // 8)
    stride = (w * ch * depth + 7) // 8
    try:
        d = zlib.decompressobj()
        raw = np.frombuffer(d.decompress(b"".join(idat), (stride + 1) * h), np.uint8).reshape(h, stride + 1)
    except (zlib.error, ValueError):
        raise UserError("The picture file is damaged")
    px = _unfilter(raw[:, 0], raw[:, 1:], bpp)
    if depth == 16:
        px = px[:, ::2]
    elif depth < 8:
        bits = np.unpackbits(px, axis=1).reshape(h, -1, depth)
        px = (bits * (1 << np.arange(depth - 1, -1, -1))).sum(2).astype(np.uint8)[:, :w * ch]
        if colour == 0:
            px = (px.astype(np.uint16) * 255 // ((1 << depth) - 1)).astype(np.uint8)
    px = px.reshape(h, w, ch)
    out = np.full((h, w, 4), 255, np.uint8)
    if colour == 3:
        pal = np.zeros((256, 4), np.uint8)
        pal[:, 3] = 255
        pal[:len(plte), :3] = plte
        if trns:
            pal[:len(trns), 3] = np.frombuffer(trns, np.uint8)
        return pal[px[:, :, 0]]
    if colour in (0, 4):
        out[:, :, :3] = px[:, :, :1]
    else:
        out[:, :, :3] = px[:, :, :3]
    if colour in (4, 6):
        out[:, :, 3] = px[:, :, -1]
    return out


def _unfilter(kinds, raw, bpp):
    """Undo the PNG row filters. Left and Paeth depend on the pixel before, so they go pixel by pixel in plain Python."""
    h, stride = raw.shape
    out = np.zeros((h, stride), np.uint8)
    up = np.zeros(stride, np.uint8)
    for y in range(h):
        k, row = kinds[y], raw[y]
        if k == 0:
            out[y] = row
        elif k == 2:
            out[y] = row + up
        elif k == 1:
            pad = np.zeros(-(-stride // bpp) * bpp, np.uint8)
            pad[:stride] = row
            out[y] = np.cumsum(pad.reshape(-1, bpp), axis=0, dtype=np.uint8).ravel()[:stride]
        else:
            r, b, a = row.tolist(), up.tolist(), [0] * (stride + bpp)
            if k == 3:
                for i in range(stride):
                    a[i + bpp] = (r[i] + ((a[i] + b[i]) >> 1)) & 255
            else:
                b = [0] * bpp + b
                for i in range(stride):
                    p, q, c = a[i], b[i + bpp], b[i]
                    pa, pb, pc = abs(q - c), abs(p - c), abs(p + q - 2 * c)
                    a[i + bpp] = (r[i] + (p if pa <= pb and pa <= pc else q if pb <= pc else c)) & 255
            out[y] = a[bpp:]
        up = out[y]
    return out


def write_png(px):
    """array [rows, columns, 3 or 4] of 0..255 -> PNG bytes (rows filtered with Up: small, and quick to read back)"""
    h, w, ch = px.shape
    rows = px.reshape(h, -1).astype(np.uint8)
    raw = np.empty((h, rows.shape[1] + 1), np.uint8)
    raw[:, 0] = 2
    raw[0, 1:], raw[1:, 1:] = rows[0], rows[1:] - rows[:-1]
    part = lambda k, b: struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if ch == 4 else 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(raw.tobytes(), 6)) + part(b"IEND", b""))


def shrink(px, most=MAX_SIDE):
    """The same picture with no side above `most` pixels (each new pixel is the mean of the ones it covers)."""
    big = max(px.shape[:2])
    if big <= most:
        return px
    for ax, m in enumerate(max(1, int(round(n * most / big))) for n in px.shape[:2]):
        n = px.shape[ax]
        cum = np.cumsum(np.concatenate((np.zeros_like(px.take([0], ax), float), px.astype(float)), ax), axis=ax)
        x = np.linspace(0, n, m + 1)
        i = np.minimum(x.astype(int), n - 1)
        fr = (x - i).reshape([-1 if k == ax else 1 for k in range(3)])
        px = np.diff(cum.take(i, ax) * (1 - fr) + cum.take(i + 1, ax) * fr, axis=ax) * m / n
    return np.clip(np.rint(px), 0, 255).astype(np.uint8)


# ------------------------------------------------------------------ other formats
def _freeimage():
    base = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
    names = [os.path.join(base, sub, pat) for sub in ("lib", "bin", "") for pat in ("libfreeimage*.so*", "libfreeimage*.dylib", "FreeImage.dll")]
    for p in [x for n in names for x in sorted(glob.glob(n))] + ["libfreeimage.so.3"]:
        try:
            return ctypes.CDLL(p)
        except OSError:
            pass
    return None


def to_png(data, name="picture"):
    """Any picture file's bytes -> PNG bytes of at most MAX_SIDE pixels. JPEG, WebP, BMP, GIF and TIFF need FreeImage."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        fi = _freeimage()
        if fi is None:
            raise UserError("Only PNG pictures can be read here. Save %s as PNG" % name)
        P = ctypes.c_void_p
        for fn, res, args in (("GetFileType", ctypes.c_int, [ctypes.c_char_p, ctypes.c_int]), ("Load", P, [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]),
                              ("ConvertTo32Bits", P, [P]), ("Save", ctypes.c_int, [ctypes.c_int, P, ctypes.c_char_p, ctypes.c_int]), ("Unload", None, [P]),
                              ("GetWidth", ctypes.c_uint, [P]), ("GetHeight", ctypes.c_uint, [P])):
            f = getattr(fi, "FreeImage_" + fn)
            f.restype, f.argtypes = res, args
        with tempfile.TemporaryDirectory(prefix="groma-photo-") as d:
            src, dst = os.path.join(d, "in"), os.path.join(d, "out.png")
            with open(src, "wb") as fh:
                fh.write(data)
            kind = fi.FreeImage_GetFileType(os.fsencode(src), 0)
            bmp = fi.FreeImage_Load(kind, os.fsencode(src), 8 if kind == 2 else 0) if kind >= 0 else None      # 8: turn a JPEG the way the camera was held
            if not bmp:
                raise UserError("%s can't be read as a picture. Use PNG or JPG" % name)
            if fi.FreeImage_GetWidth(bmp) * fi.FreeImage_GetHeight(bmp) > MAX_PIXELS:
                fi.FreeImage_Unload(bmp)
                raise UserError("The picture is too large")
            b32 = fi.FreeImage_ConvertTo32Bits(bmp)
            fi.FreeImage_Save(13, b32, os.fsencode(dst), 1)
            fi.FreeImage_Unload(b32)
            fi.FreeImage_Unload(bmp)
            with open(dst, "rb") as fh:
                data = fh.read()
    px = read_png(data)
    return write_png(shrink(px if (px[:, :, 3] < 255).any() else px[:, :, :3]))


# ------------------------------------------------------------------ shades
def blur(a, sigma):
    """Gaussian blur of a 2D array, in pixels; the border goes on outside."""
    if sigma < 0.3:
        return a
    r = int(np.ceil(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    for ax in (0, 1):
        p = np.pad(a, [(r, r) if x == ax else (0, 0) for x in (0, 1)], mode="edge")
        n = p.shape[ax] + len(k) - 1
        m = 1 << int(np.ceil(np.log2(n)))
        shape = (-1, 1) if ax == 0 else (1, -1)
        full = np.fft.irfft(np.fft.rfft(p, m, axis=ax) * np.fft.rfft(k, m).reshape(shape), m, axis=ax)
        a = full.take(range(2 * r, 2 * r + a.shape[ax]), ax)
    return a


def sample(a, x, y):
    """Values of the picture between its pixels. x, y: 0..1 from the lower left corner, arrays of one shape."""
    h, w = a.shape
    fx, fy = np.clip(np.asarray(x) * w - 0.5, 0, w - 1), np.clip((1 - np.asarray(y)) * h - 0.5, 0, h - 1)
    i, j = np.minimum(fx.astype(int), max(w - 2, 0)), np.minimum(fy.astype(int), max(h - 2, 0))
    i1, j1 = np.minimum(i + 1, w - 1), np.minimum(j + 1, h - 1)
    u, v = fx - i, fy - j
    return (a[j, i] * (1 - u) + a[j, i1] * u) * (1 - v) + (a[j1, i] * (1 - u) + a[j1, i1] * u) * v


def shades(px, contrast=True):
    """(brightness 0..1, opacity 0..1) of a picture. contrast: stretch from the darkest to the brightest visible part."""
    a = px[:, :, 3] / 255.0
    g = (px[:, :, :3] @ np.array([0.299, 0.587, 0.114])) / 255.0
    if contrast and (a > 0.5).any():
        lo, hi = np.percentile(g[a > 0.5], (0.5, 99.5))
        if hi - lo > 0.02:
            g = np.clip((g - lo) / (hi - lo), 0, 1)
    return g, a


# ------------------------------------------------------------------ outlines
def outlines(F):
    """Closed curves where the field F[i, j] crosses zero, as arrays of (i, j) points with the positive side on the left.
    Everything outside the array counts as negative."""
    F = np.where(np.abs(F) < 1e-9, -1e-9, F)
    F = np.pad(F, 1, constant_values=-1e-3)
    S = F > 0
    code = S[:-1, :-1] + 2 * S[1:, :-1] + 4 * S[1:, 1:] + 8 * S[:-1, 1:]
    # edges of a cell: 0 low j, 1 high i, 2 high j, 3 low i; each pair goes from -> to with the inside on the left
    pairs = {1: [(0, 3)], 2: [(1, 0)], 3: [(1, 3)], 4: [(2, 1)], 6: [(2, 0)], 7: [(2, 3)], 8: [(3, 2)], 9: [(0, 2)], 11: [(1, 2)],
             12: [(3, 1)], 13: [(0, 1)], 14: [(3, 0)]}
    I, J = np.nonzero((code > 0) & (code < 15))
    nxt = {}
    for i, j, c in zip(I.tolist(), J.tolist(), code[I, J].tolist()):
        if c in (5, 10):          # two corners across from each other: joined when the middle is inside
            mid = F[i, j] + F[i + 1, j] + F[i, j + 1] + F[i + 1, j + 1] > 0
            ps = ([(0, 1), (2, 3)] if mid else [(0, 3), (2, 1)]) if c == 5 else ([(1, 2), (3, 0)] if mid else [(1, 0), (3, 2)])
        else:
            ps = pairs[c]
        name = {0: (0, i, j), 1: (1, i + 1, j), 2: (0, i, j + 1), 3: (1, i, j)}       # (direction of the grid line, its start)
        for a, b in ps:
            nxt[name[a]] = name[b]
    out = []
    while nxt:
        first = k = next(iter(nxt))
        loop = []
        while k in nxt:
            loop.append(k)
            k = nxt.pop(k)
        if k != first or len(loop) < 3:
            continue
        d, i, j = np.array(loop).T
        a, b = F[i, j], F[i + (d == 0), j + (d == 1)]
        t = np.clip(a / (a - b), 0.001, 0.999)
        out.append(np.stack((i + t * (d == 0), j + t * (d == 1)), 1) - 1)
    return out


def area(P):
    """Signed area of a closed outline (positive: runs counterclockwise)."""
    x, y = P[:, 0], P[:, 1]
    return 0.5 * float((x * np.roll(y, -1) - y * np.roll(x, -1)).sum())


def corners(P, span=3, turn=0.7):
    """Indices of the points of a closed outline where it turns sharply (over `span` points each way)."""
    n = len(P)
    if n < 4 * span:
        return []
    a, b = P - np.roll(P, span, 0), np.roll(P, -span, 0) - P
    ang = np.abs(np.arctan2(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], (a * b).sum(1)))
    # strongest first, and no second corner right beside one
    got = []
    for k in np.argsort(-ang, kind="stable"):
        if ang[k] < turn:
            break
        if all(min(abs(k - g), n - abs(k - g)) > span for g in got):
            got.append(int(k))
    return sorted(got)
