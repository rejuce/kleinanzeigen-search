"""Generic listing analysis for kleinanzeigen.de crawl JSONs.

Product-agnostic on purpose: this module only knows about LISTINGS
(title, price, location, seller info, ...), not about any specific product
category. There are no GPU/VRAM/form-factor heuristics here — what a
specific search is looking for (e.g. "16GB graphics cards only") is
application logic that belongs in the prompt/caller layer. See
``scripts/gpu_analysis.py`` for an example of such an extension.

Provides:
- ``Listing``        typed view of a crawled item (incl. seller fields)
- ``enrich``         raw crawled items -> [Listing]
- ``price_stats``    min/q1/median/q3/max + IQR outliers
- ``histogram``      simple fixed-width histogram
- ``is_buy_request`` heuristics to drop "Suche/Ankauf" (want-to-buy) ads
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from typing import Optional

# Titles like "✨SUCHE: ...", "Suche Grafikkarte", "ICH SUCHE ...", "Ankauf ..."
# are want-to-buy ads, not offers. Domain-independent.
BUY_REQUEST_RE = re.compile(
    r"^\s*(?:ich\s+)?(?:suche|✨|★|ankauf|kf[oa]ufe|buy|kaufe)\b", re.I
)
# Body texts that mark a want-to-buy ad even when the title is generic
# (e.g. a "4060ti 16gb" title whose description starts "Suche eine 4060ti ...").
# Deliberately narrow and explicit: only unambiguous want-to-buy phrasings, so
# ordinary sentences (e.g. "ich sehe keine Kratzer") are never misclassified.
BUY_REQUEST_BODY_RE = re.compile(
    r"^\s*(?:ich\s+)?suche\b"          # description opens with a search request
    r"|\bich\s+(?:suche|such|scuhe|sueche)\b"
    r"|\bsuche\s+hier\b"
    r"|\bgesucht\s*$",
    re.I,
)


@dataclass
class Listing:
    """A crawled listing, optionally enriched with detail/seller fields."""

    adid: str
    title: str
    slug: str = ""
    category_id: str = ""
    location_id: str = ""
    url: str = ""
    price: Optional[float] = None
    price_raw: str = ""
    negotiable: bool = False
    location: str = ""
    posted: str = ""
    shipping: str = ""
    buy_now: bool = False
    n_images: int = 0
    description_snippet: str = ""
    # present when crawled with --details
    seller_name: Optional[str] = None
    seller_type: Optional[str] = None
    active_since: Optional[str] = None
    user_id: Optional[str] = None
    full_description: Optional[str] = None

    @property
    def is_buy_request(self) -> bool:
        """True if this listing is a want-to-buy ad rather than an offer."""
        if BUY_REQUEST_RE.search(self.title):
            return True
        desc = ((self.full_description or "") + " " + (self.description_snippet or "")).strip()
        return bool(BUY_REQUEST_BODY_RE.search(desc[:400]))


def enrich(items: list[dict]) -> list[Listing]:
    """Turn raw crawled items into typed ``Listing`` objects (generic pass)."""
    return [
        Listing(
            adid=str(it["adid"]),
            title=html_lib.unescape(it.get("title", "")),
            slug=it.get("slug", ""),
            category_id=str(it.get("category_id", "")),
            location_id=str(it.get("location_id", "")),
            url=it.get("url", ""),
            price=it.get("price"),
            price_raw=it.get("price_raw", ""),
            negotiable=it.get("negotiable", False),
            location=it.get("location", ""),
            posted=it.get("posted", ""),
            shipping=it.get("shipping", ""),
            buy_now=bool(it.get("buy_now")),
            n_images=it.get("n_images", 0),
            description_snippet=it.get("description_snippet", "") or "",
            seller_name=it.get("seller_name"),
            seller_type=it.get("seller_type"),
            active_since=it.get("active_since"),
            user_id=it.get("user_id"),
            full_description=it.get("full_description"),
        )
        for it in items
    ]


def price_stats(prices: list[float]) -> dict:
    """Min/Q1/median/Q3/max + mean + IQR outlier fences for a price list."""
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
    """Simple fixed-width histogram: {'bins': [{'lo', 'hi', 'count'}, ...]}."""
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
