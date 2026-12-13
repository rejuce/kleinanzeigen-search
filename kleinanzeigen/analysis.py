"""GPU-focused analysis: VRAM verification, form-factor heuristics, price stats.

Form-factor logic
-----------------
'2-slot / not overheight' is inferred from the card MODEL NAME when the ad
names a concrete retail model, using a small knowledge table of common
NVIDIA AIB models (slot count + length class). When no model name is present,
we fall back to keywords in the ad text ('dual fan', '2. slot', 'itx', ...).

The table encodes publicly known reference specs (manufacturer product pages,
e.g. MSI Ventus 2X = 2 slot / ~20cm; ASUS TUF = 2.5-3 slot / ~30cm). It is a
heuristic aid, NOT a measurement of the physical card in the ad photos —
always confirm with the seller for high-value buys.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

# model -> (slots, length_mm_class, height_class)
# slots: number of expansion slots (2 = compact dual-slot)
# length_class: 'compact' (~<=250mm), 'standard' (~250-310mm), 'large' (>310mm)
# height_class: 'standard' (<=~130mm, fits most cases), 'tall' (>~130mm, 3-slot-height cards)
MODEL_SPECS = {
    # --- MSI ---
    "ventus 2x": (2, "compact", "standard"),
    "ventus 2x oc": (2, "compact", "standard"),
    "ventus 3x": (2, "standard", "standard"),
    "gaming x slim": (2, "compact", "standard"),
    "gaming x trio": (3, "large", "standard"),
    "gaming z trio": (3, "large", "standard"),
    # --- Gigabyte ---
    "windforce": (2, "standard", "standard"),
    "windforce oc": (2, "standard", "standard"),
    "eagle": (2, "standard", "standard"),
    "eagle oc": (2, "standard", "standard"),
    "gaming oc": (3, "large", "standard"),
    "aorus master": (3, "large", "tall"),
    "aorus elite": (3, "large", "standard"),
    # --- ASUS ---
    "dual": (2, "compact", "standard"),
    "dual oc": (2, "compact", "standard"),
    "tuf": (2, "standard", "tall"),       # TUF = 2.5 slot but ~2-slot height on 4060Ti/5060Ti
    "tuf gaming": (2, "standard", "tall"),
    "proart": (3, "large", "standard"),
    # --- Zotac ---
    "twin edge": (2, "compact", "standard"),
    "amp": (2, "standard", "standard"),
    # --- PNY ---
    "dual fan": (2, "compact", "standard"),
    "occ": (2, "standard", "standard"),
    # --- Palit ---
    "dual": (2, "compact", "standard"),
    "infinity": (2, "standard", "standard"),
    "infinity 2": (2, "standard", "standard"),
    "infinity 3": (3, "large", "standard"),
    "gamerock": (2, "standard", "standard"),
    # --- Inno3D ---
    "twin x2": (2, "compact", "standard"),
    "twin x3": (2, "standard", "standard"),
    # --- KFA2 ---
    "screenshot": (3, "large", "tall"),
    "ex-core": (2, "standard", "standard"),
    # --- Sapphire (AMD, included for completeness) ---
    "pulse": (2, "standard", "standard"),
    "nitro+": (3, "large", "tall"),
}

VRAM_PATTERNS = [
    re.compile(r"\b16\s*gb\b", re.I),
    re.compile(r"\b16gb\b", re.I),
    re.compile(r"\b16\s*g\s*b\b", re.I),
]
VRAM_8GB = re.compile(r"\b8\s*gb\b|\b8gb\b", re.I)

BUY_REQUEST_RE = re.compile(r"^\s*(suche|✨|✨?\s*suche|ankauf|kf[oa]ufe|buy|kaufe)\b", re.I)
PC_KEYWORDS = re.compile(r"\b(gaming\s*-?\s*pc|gaming\s*setup|desktop\s*-?\s*pc|pc\s*\||ryzen \d|intel i[3579]|core i[3579])\b", re.I)


@dataclass
class CardInfo:
    adid: str
    title: str
    slug: str = ""
    price: Optional[float] = None
    negotiable: bool = False
    location: str = ""
    posted: str = ""
    url: str = ""
    vrmb_16gb: Optional[bool] = None       # True/False/None (unknown)
    vrmb_evidence: str = ""
    model: Optional[str] = None
    slots: Optional[int] = None
    length_class: Optional[str] = None
    height_class: Optional[str] = None
    compact_2slot: Optional[bool] = None   # user preference flag
    form_factor_evidence: str = ""
    is_buy_request: bool = False
    is_pc_listing: bool = False
    seller_type: Optional[str] = None
    active_since: Optional[str] = None
    user_id: Optional[str] = None
    description_snippet: str = ""
    full_description: Optional[str] = None


def detect_vram(title: str, description: str = "") -> tuple[Optional[bool], str]:
    text = f"{title} \n {description}"
    # look in title first — most reliable
    for pat in VRAM_PATTERNS:
        m = pat.search(title)
        if m:
            # careful: '16GB RAM' in a PC title refers to system RAM, not VRAM
            ctx = title[max(0, m.start() - 40): m.end() + 20].lower()
            if "ram" in ctx and "gb ram" in ctx.replace("16gb ram", "gb ram"):
                pass  # fall through to description check
            else:
                return True, f"title: '{m.group(0)}'"
    m8 = VRAM_8GB.search(title)
    if m8:
        return False, f"title: '{m8.group(0)}'"
    if description:
        for pat in VRAM_PATTERNS:
            m = pat.search(description)
            if m:
                ctx = description[max(0, m.start() - 60): m.end() + 30].lower()
                if "vram" in ctx or "grafik" in ctx or "speicher" in ctx:
                    return True, f"desc: '...{description[max(0,m.start()-20):m.end()+20]}...'"
        m8 = VRAM_8GB.search(description)
        if m8 and re.search(r"grafik|vram|karte", description[max(0, m8.start() - 80): m8.end() + 40], re.I):
            return False, f"desc: '{m8.group(0)}'"
    return None, "no explicit 8/16GB marker found"


def detect_model(title: str, description: str = "") -> tuple[Optional[str], Optional[str]]:
    """Return (model_name, evidence) for known AIB models."""
    text = f"{title} {description[:500]}"
    low = text.lower()
    best = None
    for name, spec in MODEL_SPECS.items():
        if name in low:
            if best is None or len(name) > len(best[0]):
                best = (name, spec)
    if best:
        return best[0], f"model keyword '{best[0]}' in title/description"
    return None, ""


def classify_form_factor(title: str, description: str = "") -> dict:
    """Heuristic 2-slot / compact / low-height classification."""
    text = f"{title} \n {description}"
    model, model_ev = detect_model(title, description)
    slots = length_class = height_class = None
    evidence = model_ev

    if model:
        slots, length_class, height_class = MODEL_SPECS[model]

    # keyword overrides / hints
    low = text.lower()
    kw_hints = []
    if re.search(r"\bitx\b|\bsff\b|low profile|low-profile", low):
        kw_hints.append("itx/sff/low-profile keyword")
    if re.search(r"\b2\s*[.-]?\s*slot|zwei\s*slot|dual[- ]?slot", low):
        kw_hints.append("explicit 2-slot mention")
    if re.search(r"\b3\s*[.-]?\s*slot|drei\s*slot|triple[- ]?fan|3[- ]?lüfter|3 fans", low):
        kw_hints.append("explicit 3-slot/triple-fan mention")
    if re.search(r"\bdual[- ]?fan|2[- ]?lüfter|2 fans|zwei lüfter", low):
        kw_hints.append("dual-fan mention")

    if kw_hints:
        evidence = (evidence + "; " if evidence else "") + ", ".join(kw_hints)
        if any("3-slot" in h or "triple" in h for h in kw_hints):
            slots = slots or 3
        elif any("2-slot" in h or "dual" in h for h in kw_hints):
            slots = slots or 2

    compact = None
    if slots is not None:
        compact = slots <= 2 and height_class != "tall" and length_class in ("compact", "standard")
    return {
        "model": model,
        "slots": slots,
        "length_class": length_class,
        "height_class": height_class,
        "compact_2slot": compact,
        "evidence": evidence,
    }


def enrich(items: list[dict]) -> list[CardInfo]:
    """Turn raw crawled items into CardInfo with VRAM + form-factor analysis."""
    cards = []
    for it in items:
        title = it.get("title", "")
        desc = it.get("description_snippet", "") or ""
        full = it.get("full_description") or ""
        ci = CardInfo(
            adid=it["adid"],
            title=title,
            slug=it.get("slug", ""),
            price=it.get("price"),
            negotiable=it.get("negotiable", False),
            location=it.get("location", ""),
            posted=it.get("posted", ""),
            url=it.get("url", ""),
            description_snippet=desc,
            full_description=full,
            seller_type=it.get("seller_type"),
            active_since=it.get("active_since"),
            user_id=it.get("user_id"),
        )
        combined = desc + "\n" + (full or "")
        ci.is_buy_request = bool(BUY_REQUEST_RE.search(title))
        ci.is_pc_listing = bool(PC_KEYWORDS.search(title)) or (
            it.get("category_id") != "225" and not ci.is_buy_request
        )
        ci.vrmb_16gb, ci.vrmb_evidence = detect_vram(title, combined)
        ff = classify_form_factor(title, combined)
        ci.model = ff["model"]
        ci.slots = ff["slots"]
        ci.length_class = ff["length_class"]
        ci.height_class = ff["height_class"]
        ci.compact_2slot = ff["compact_2slot"]
        ci.form_factor_evidence = ff["evidence"]
        cards.append(ci)
    return cards


def price_stats(prices: list[float]) -> dict:
    if not prices:
        return {}
    ps = sorted(prices)
    n = len(ps)
    mean = sum(ps) / n
    median = ps[n // 2] if n % 2 else (ps[n // 2 - 1] + ps[n // 2]) / 2

    def pct(p):
        k = (n - 1) * p
        f, c = int(k), min(int(k) + 1, n - 1)
        return ps[f] + (ps[c] - ps[f]) * (k - f)

    q1, q3 = pct(0.25), pct(0.75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    outliers = [p for p in ps if p < lo or p > hi]
    inliers = [p for p in ps if lo <= p <= hi]
    return {
        "n": n,
        "min": ps[0],
        "max": ps[-1],
        "mean": round(mean, 1),
        "median": round(median, 1),
        "q1": round(q1, 1),
        "q3": round(q3, 1),
        "iqr": round(iqr, 1),
        "outliers": [round(o, 1) for o in outliers],
        "inlier_mean": round(sum(inliers) / len(inliers), 1) if inliers else None,
    }


def histogram(prices: list[float], bin_width: float = 50.0) -> dict:
    """Simple histogram: {'bins': [lo, hi, count], ...}."""
    if not prices:
        return {"bins": []}
    lo = int(min(prices) // bin_width * bin_width)
    hi = int(max(prices) // bin_width * bin_width + bin_width)
    bins = []
    edges = list(range(lo, hi + 1, int(bin_width)))
    counts = [0] * (len(edges) - 1)
    for p in prices:
        idx = min(int((p - lo) // bin_width), len(counts) - 1)
        counts[idx] += 1
    for i, c in enumerate(counts):
        if c:
            bins.append({"lo": edges[i], "hi": edges[i + 1], "count": c})
    return {"bins": bins, "bin_width": bin_width}
