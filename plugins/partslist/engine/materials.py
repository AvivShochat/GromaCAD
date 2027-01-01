"""Materials a part can be made of: the simulator's, plus common ones that only need a density. g/cm3."""

MORE = {
    "BRASS": ("Brass", 8.5), "COPPER": ("Copper", 8.96), "BRONZE": ("Bronze", 8.8), "TITANIUM": ("Titanium Ti-6Al-4V", 4.43),
    "AL7075": ("Aluminium 7075-T6", 2.81), "AL5052": ("Aluminium 5052", 2.68), "CASTIRON": ("Cast iron", 7.2), "ZINC": ("Zinc", 7.14),
    "PC": ("Polycarbonate", 1.2), "POM": ("Acetal (POM)", 1.41), "PTFE": ("PTFE", 2.2), "PMMA": ("Acrylic (PMMA)", 1.18),
    "PP": ("Polypropylene", 0.91), "HDPE": ("Polyethylene (HDPE)", 0.95), "PVC": ("PVC", 1.38), "RUBBER": ("Rubber (NBR)", 1.2),
    "SILICONE": ("Silicone", 1.15), "FR4": ("FR4 circuit board", 1.85), "CFRP": ("Carbon fibre composite", 1.55),
    "GFRP": ("Glass fibre composite", 1.9), "GLASS": ("Glass", 2.5), "MDF": ("MDF", 0.75), "PINE": ("Pine", 0.5), "OAK": ("Oak", 0.72),
    "BALSA": ("Balsa", 0.16), "EPP": ("EPP foam", 0.03), "XPS": ("XPS foam", 0.035), "DEPRON": ("Depron foam", 0.033),
}
_all = {}


def every():
    """{id: (name, density)}"""
    if not _all:
        from groma_sdk import MATERIALS
        _all.update({k: (m["name"], m["rho"]) for k, m in MATERIALS.items()})
        _all.update({k: v for k, v in MORE.items() if k not in _all})
    return _all


def find(text):
    """(id, name, density) of a material given by id or name; (None, the text, None) for one not in the list"""
    t = str(text or "").strip()
    if not t:
        return None, "", None
    low = t.casefold()
    for k, (name, rho) in every().items():
        if low in (k.casefold(), name.casefold()):
            return k, name, rho
    return None, t, None
