"""Parsing helpers for kleinanzeigen.de search-result pages and detail pages.

Two page variants exist (verified 2026-12-13):

1. Full SSR page (~215KB, desktop UA, first request of a session):
   - seller block: <span class="userprofile-vip-details-text">Aktiv seit DD.MM.YYYY</span>
   - full description in <script type="application/ld+json"> (Product/Offer)
   - userId in href="/s-bestandsliste.html?userId=<n>"

2. React variant (~1.5MB, desktop UA, later requests) and mobile variant (~90KB):
   - seller "Aktiv seit" rendered as: <span>Aktiv seit <!-- -->DD.MM.YYYY</span>
   - React variant: no JSON-LD description; data embedded in HTML-escaped
     JSON inside a <script> (seoContents). Mobile variant: clean JSON-LD
     Product block with description (HTML entities + <br> inside).

Parsing strategy: tolerant regexes that allow `<!-- -->` comment nodes between
text, plus JSON-LD Product extraction, plus a last-resort unescape of embedded
JSON payloads.

Seller account age is best fetched per unique seller from:
    /s-bestandsliste.html?userId=<id>   ("Aktiv seit DD.MM.YYYY", mobile-served)
"""

from __future__ import annotations

import html as html_lib
import json
import re
from typing import Optional

AD_HREF_RE = re.compile(
    r'data-adid="(\d+)"\s+data-href="/s-anzeige/([^/"]+)/(\d+)-(\d+)-(\d+)"'
)
PRICE_RE = re.compile(r"([\d.,]+)\s*€")
META_SPAN_RE = re.compile(r"<span>([^<]{2,60})</span>")

# 'Aktiv seit' with optional comment nodes / whitespace between label and date
ACTIVE_SINCE_RE = re.compile(
    r"Aktiv seit\s*(?:<!--\s*-->\s*)?(\d{2})\.(\d{2})\.(\d{4})"
)
USER_ID_RE = re.compile(r"userId=(\d+)")


def parse_price(text: str) -> Optional[float]:
    """Parse '1.299 € VB' style price strings."""
    if not text:
        return None
    t = text.strip()
    if "€" not in t:
        return None
    m = PRICE_RE.search(t)
    if not m:
        return None
    num = m.group(1)
    num = num.replace(".", "").replace(",", ".")
    try:
        return float(num)
    except ValueError:
        return None


def is_negotiable(text: str) -> bool:
    return bool(text) and "VB" in text.upper()


def parse_search_page(html: str) -> list[dict]:
    """Extract listing items from a search-result page."""
    items: list[dict] = []
    parts = re.split(r'(?=<article[^>]*data-adid="\d+")', html)
    for part in parts:
        m = AD_HREF_RE.search(part)
        if not m:
            continue
        adid, slug, aid, cat, loc = m.groups()
        if aid != adid:
            continue
        body = part

        title = ""
        tm = re.search(r"<h3[^>]*>.*?<a[^>]*>([^<]+)</a>", body, re.S)
        if tm:
            title = tm.group(1).strip()

        desc = ""
        dm = re.search(r'<p class="[^"]*text-onSurfaceSubdued[^"]*">([^<]*)</p>', body)
        if dm:
            desc = dm.group(1).strip()

        price = None
        price_raw = ""
        pm = re.search(r'<p class="[^"]*text-title3[^"]*">([^<]*€[^<]*)</p>', body)
        if pm:
            price_raw = pm.group(1).strip()
            price = parse_price(price_raw)

        spans = [s.strip() for s in META_SPAN_RE.findall(body)]
        location = ""
        posted = ""
        for s in spans:
            if re.search(r"Heute|Gestern|,\s*\d{2}:\d{2}|Vor\s+\d+|\d{2}\.\d{2}\.\d{4}", s):
                posted = s
            elif re.match(r"^\d{4,5}\s", s) and not location:
                location = s
            elif not location and not re.search(r"[A-Za-zäöüÄÖÜß]{3,}", s.split()[0] if s else ""):
                location = s

        shipping = "Versand möglich" if "Versand möglich" in body else ""
        if "Nur Abholung" in body:
            shipping = "Nur Abholung"
        buy_now = "Direkt kaufen" in body
        images = len(re.findall(r'prod-ads/images/', body))

        items.append(
            {
                "adid": adid,
                "slug": slug,
                "category_id": cat,
                "location_id": loc,
                "title": title,
                "description_snippet": desc,
                "price": price,
                "price_raw": price_raw,
                "negotiable": is_negotiable(price_raw),
                "location": location,
                "posted": posted,
                "shipping": shipping,
                "buy_now": buy_now,
                "n_images": images,
                "url": f"https://www.kleinanzeigen.de/s-anzeige/{slug}/{adid}-{cat}-{loc}",
            }
        )
    return items


def parse_result_count(html: str) -> Optional[int]:
    m = re.search(r">\s*([\d.]+)\s+Ergebnisse?\b", html)
    if not m:
        m = re.search(r"([\d.]+)\s+Ergebnisse?\b", html)
    if not m:
        return None
    return int(m.group(1).replace(".", ""))


def _clean_description(text: str) -> str:
    """Decode HTML entities, turn <br> into newlines, collapse whitespace."""
    t = html_lib.unescape(text)
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _jsonld_description(html: str) -> Optional[str]:
    best = ""
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            j = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(j, dict):
            d = j.get("description")
            if isinstance(d, str) and len(d) > len(best):
                best = d
    return _clean_description(best) if best else None


def _embedded_json_description(html: str) -> Optional[str]:
    """React variant: description lives in HTML-escaped JSON (seoContents)."""
    best = ""
    # unescape repeatedly until no &quot; left in the region of interest
    probe = html
    for _ in range(3):
        if "&quot;" not in probe:
            break
        probe = html_lib.unescape(probe)
    for m in re.finditer(r'\\?"description\\?"\s*:\s*\\?"((?:[^"\\]|\\.){80,})\\?"', probe):
        raw = m.group(1)
        try:
            raw = raw.encode().decode("unicode_escape")
        except Exception:
            pass
        raw = _clean_description(raw)
        if len(raw) > len(best):
            best = raw
    return best or None


def parse_detail_page(html: str) -> dict:
    """Extract seller + description info from an ad detail page (any variant)."""
    out: dict = {
        "seller_name": None,
        "seller_type": None,
        "active_since": None,
        "user_id": None,
        "full_description": None,
        "zip_city": None,
    }

    out["full_description"] = _jsonld_description(html) or _embedded_json_description(html)

    seller_m = re.search(r"(Privater Nutzer|Gewerblicher Nutzer)", html)
    if seller_m:
        out["seller_type"] = seller_m.group(1)

    act_m = ACTIVE_SINCE_RE.search(html)
    if act_m:
        out["active_since"] = f"{act_m.group(1)}.{act_m.group(2)}.{act_m.group(3)}"

    uid_m = USER_ID_RE.search(html)
    if uid_m:
        out["user_id"] = uid_m.group(1)

    nm = re.search(r'viewad-contact-contactName[^>]*value="([^"]+)"', html)
    if not nm:
        nm = re.search(r'aria-label="[^"]*Seller[^"]*"[^>]*>([^<]+)<', html)
    if nm:
        out["seller_name"] = nm.group(1).strip()

    zm = re.search(r'<meta name="description" content="[^"]*,([^"]+)"', html)
    if zm:
        tail = zm.group(1)
        out["zip_city"] = tail.split(" - ")[-1] if " - " in tail else tail

    return out


def parse_seller_profile(html: str) -> dict:
    """Parse /s-bestandsliste.html?userId=<id> (seller profile page)."""
    out: dict = {"active_since": None, "seller_type": None, "n_ads": None}
    act_m = ACTIVE_SINCE_RE.search(html)
    if act_m:
        out["active_since"] = f"{act_m.group(1)}.{act_m.group(2)}.{act_m.group(3)}"
    seller_m = re.search(r"(Privater Nutzer|Gewerblicher Nutzer)", html)
    if seller_m:
        out["seller_type"] = seller_m.group(1)
    return out
