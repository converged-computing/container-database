"""Shared normalization: accelerator names -> compute capability.

One table serves both sides of the match: cloud-topology instance
accelerators (supply) and jobscript gpu_types/constraint tokens (demand).
Superset of the table in cloud-topology/topology/expand.py — same values
where they overlap. Unknown models map to None, never a guess.
"""

import re

# substring (lowercase, checked in order) -> NVIDIA SASS capability
NVIDIA_SM = [
    ("gb300", "10.3"), ("b300", "10.3"), ("gb200", "10.0"), ("b200", "10.0"),
    ("rtx pro 6000", "12.0"), ("rtx-pro-6000", "12.0"), ("rtx_pro_6000", "12.0"),
    ("rtx pro", "12.0"), ("rtx-pro", "12.0"),
    ("h200", "9.0"), ("h100", "9.0"), ("gh200", "9.0"),
    ("l40s", "8.9"), ("l40", "8.9"), ("l4", "8.9"),
    ("rtx 4090", "8.9"), ("rtx_4090", "8.9"), ("rtx4090", "8.9"),
    ("ada", "8.9"),
    # a100 before a10/a10g: substring matching needs most-specific first
    ("a100", "8.0"), ("a30", "8.0"),
    ("a10g", "8.6"), ("a10", "8.6"), ("a40", "8.6"),
    ("a6000", "8.6"), ("a5000", "8.6"), ("a4000", "8.6"),
    ("rtx 3090", "8.6"), ("rtx_3090", "8.6"), ("rtx3090", "8.6"),
    ("ampere", "8.0"),
    ("t4g", "7.5"), ("t4", "7.5"),
    ("rtx8000", "7.5"), ("rtx 8000", "7.5"), ("quadro rtx", "7.5"),
    ("rtx2080", "7.5"), ("rtx 2080", "7.5"), ("turing", "7.5"),
    ("titan v", "7.0"), ("v100", "7.0"), ("volta", "7.0"),
    ("p100", "6.0"), ("p40", "6.1"), ("p4", "6.1"), ("pascal", "6.0"),
    ("m60", "5.2"), ("maxwell", "5.2"),
    ("k80", "3.7"), ("k40", "3.5"), ("k20", "3.5"), ("kepler", "3.5"),
]

# substring -> AMD gfx arch
AMD_GFX = [
    ("mi300", "gfx942"), ("mi250", "gfx90a"), ("mi210", "gfx90a"),
    ("mi100", "gfx908"), ("mi60", "gfx906"), ("mi50", "gfx906"),
    ("radeon pro v520", "gfx1011"),
]

_SEP = re.compile(r"[|,&+]")


def gpu_capability(token):
    """(vendor, capability) for one accelerator name token, or (None, None).

    capability is an sm string ("8.0") for NVIDIA, a gfx string ("gfx90a")
    for AMD. Vendor may be known while capability is not.
    """
    t = token.lower().replace("_", " ").replace("-", " ")
    for frag, sm in NVIDIA_SM:
        if frag.replace("_", " ").replace("-", " ") in t:
            return "nvidia", sm
    for frag, gfx in AMD_GFX:
        if frag in t:
            return "amd", gfx
    if any(w in t for w in ("nvidia", "tesla", "geforce", "quadro", "cuda")):
        return "nvidia", None
    if any(w in t for w in ("amd", "radeon", "instinct")):
        return "amd", None
    return None, None


def gpu_floor(*fields):
    """Weakest acceptable capability over '|'-alternative tokens.

    Each field may hold several tokens; tokens joined by '|' (or commas)
    are alternatives — the request is satisfied by the weakest, so the
    floor is the MIN capability named. Returns (vendor, floor, named):
    named is the sorted set of recognized model capabilities, vendor is
    the single vendor named or "mixed".
    """
    caps, vendors = [], set()
    for field in fields:
        if not field:
            continue
        for token in _SEP.split(field):
            token = token.strip()
            if not token:
                continue
            vendor, cap = gpu_capability(token)
            if vendor:
                vendors.add(vendor)
            if cap:
                caps.append(cap)
    if not caps and not vendors:
        return None, None, []
    vendor = vendors.pop() if len(vendors) == 1 else ("mixed" if vendors else None)

    def key(c):
        return (0, c) if c.startswith("gfx") else (1, float(c))
    return vendor, (min(caps, key=key) if caps else None), sorted(set(caps))
