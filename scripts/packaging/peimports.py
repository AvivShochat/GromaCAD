import struct, os
def imports(path):
    d = open(path, "rb").read()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec = struct.unpack_from("<H", d, pe + 6)[0]; optsz = struct.unpack_from("<H", d, pe + 20)[0]
    opt = pe + 24; magic = struct.unpack_from("<H", d, opt)[0]
    ddir = opt + (112 if magic == 0x20B else 96)
    secs = [struct.unpack_from("<IIII", d, opt + optsz + i * 40 + 8) for i in range(nsec)]  # vsize, va, rawsize, rawptr
    def off(rva):
        for vs, va, rs, rp in secs:
            if va <= rva < va + max(vs, rs): return rva - va + rp
    out = []
    for idx in (1, 13):  # import table, delay import
        rva, size = struct.unpack_from("<II", d, ddir + idx * 8)
        if not rva: continue
        o = off(rva)
        while o is not None:
            if idx == 1:
                name_rva = struct.unpack_from("<I", d, o + 12)[0]; step = 20
            else:
                name_rva = struct.unpack_from("<I", d, o + 4)[0]; step = 32
            if not name_rva: break
            no = off(name_rva); out.append(d[no:d.index(b"\0", no)].decode()); o += step
    return out
def closure(roots, dirs):
    seen, todo, missing = {}, list(roots), set()
    while todo:
        p = todo.pop()
        for n in imports(p):
            k = n.lower()
            if k in seen or k.startswith(("api-ms-", "ext-ms-")): continue
            f = next((os.path.join(dd, n) for dd in dirs if os.path.exists(os.path.join(dd, n))), None)
            if f: seen[k] = f; todo.append(f)
            else: missing.add(k)
    return seen, missing
