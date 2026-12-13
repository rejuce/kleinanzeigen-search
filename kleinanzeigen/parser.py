"""Parsing helpers for kleinanzeigen.de search-result pages and detail pages.

All parsing is regex-based on the server-rendered HTML (the site ships fully
rendered markup; no JS execution needed). Verified against the layout live as
of 2026-12-13. If the site redesigns, the anchors to check are:

  search page:  <article ... data-adid="<id>" data-href="/s-anzeige/<slug>/<id>-<cat>-<loc>">
                price:      <p class="my-xsmall text-title3 font-strong ...">400 €</p>
                meta line:  <span>75172 Pforzheim</span> and <span>Heute, 15:35</span> / "Gestern, ..."
                shipping:   text "Versand möglich" / "Nur Abholung" / "Direkt kaufen" badge
  detail page:  <script type="application/ld+json"> {...Product/Offer...}
                seller:     "Aktiv seit DD.MM.YYYY", userId=<num>, "Privater Nutzer"/"Gewerblicher Nutzer"
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

AD_HREF_RE = re.compile(
    r'data-adid="(\d+)"\s+data-href="/s-anzeige/([^/"]+)/(\d+)-(\d+)-(\d+)"'
)
PRICE_RE = re.compile(r"([\d.,]+)\s*€")
META_SPAN_RE = re.compile(r"<span>([^<]{2,60})</span>")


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
    # German format: 1.299 -> 1299 ; 449,99 -> 449.99
    num = num.replace(".", "").replace(",", ".")
    try:
        return float(num)
    except ValueError:
        return None


def is_negotiable(text: str) -> bool:
    return bool(text) and "VB" in text.upper()


def is_bare_card_url_category(cat: str) -> bool:
    """Category id embedded in the ad URL. 225 = PC-Zubehör & Software."""
    return cat == "225"


def parse_search_page(html: str) -> list[dict]:
    """Extract listing items from a search-result page."""
    items: list[dict] = []
    # split on article boundaries; data-adid may be followed by data-href
    parts = re.split(r'(?=<article[^>]*data-adid="\d+")', html)
    for part in parts:
        m = AD_HREF_RE.search(part)
        if not m:
            continue
        adid, slug, aid, cat, loc = m.groups()
        if aid != adid:  # mismatch -> not an article header
            continue
        body = part

        # title: first h3 anchor text
        title = ""
        tm = re.search(r"<h3[^>]*>.*?<a[^>]*>([^<]+)</a>", body, re.S)
        if tm:
            title = tm.group(1).strip()

        # description teaser: <p class="... text-onSurfaceSubdued">...</p>
        desc = ""
        dm = re.search(r'<p class="[^"]*text-onSurfaceSubdued[^"]*">([^<]*)</p>', body)
        if dm:
            desc = dm.group(1).strip()

        # price
        price = None
        price_raw = ""
        pm = re.search(r'<p class="[^"]*text-title3[^"]*">([^<]*€[^<]*)</p>', body)
        if pm:
            price_raw = pm.group(1).strip()
            price = parse_price(price_raw)

        # location + date spans (order: plz city, then time)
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
    # variants seen: '142 Ergebnisse' (plain) or '1.234 Ergebnisse'
    m = re.search(r">?\s*([\d.]+)\s+Ergebnisse?\b", html)
    if not m:
        m = re.search(r"([\d.]+)\s+Ergebnisse?\b", html)
    if not m:
        return None
    return int(m.group(1).replace(".", ""))


def parse_detail_page(html: str) -> dict:
    """Extract seller + description info from an ad detail page."""
    out: dict = {
        "seller_name": None,
        "seller_type": None,  # 'Privater Nutzer' | 'Gewerblicher Nutzer' | None
        "active_since": None,  # 'DD.MM.YYYY'
        "user_id": None,
        "full_description": None,
        "zip_city": None,
        "attributes": {},
    }

    # JSON-LD description
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            j = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(j, dict) and j.get("description") and len(j.get("description", "")) > len(out["full_description"] or ""):
            out["full_description"] = j["description"]

    seller_m = re.search(r"(Privater Nutzer|Gewerblicher Nutzer)", html)
    if seller_m:
        out["seller_type"] = seller_m.group(1)
    act_m = re.search(r"Aktiv seit\s+(\d{2}\.\d{2}\.\d{4})", html)
    if act_m:
        out["active_since"] = act_m.group(1)
    uid_m = re.search(r"userId=(\d+)", html)
    if uid_m:
        out["user_id"] = uid_m.group(1)

    # seller display name: heuristics from usercard / contact form area
    nm = re.search(r'viewad-contact-contactName[^>]*value="([^"]+)"', html)
    if not nm:
        nm = re.search(r'aria-label="[^"]*Seller[^"]*"[^>]*>([^<]+)<', html)
    if nm:
        out["seller_name"] = nm.group(1).strip()

    zm = re.search(r'<meta name="description" content="[^"]*,([^"]+)"', html)
    if zm:
        # meta description ends with '<title> in <location>'
        tail = zm.group(1)
        out["zip_city"] = tail.split(" - ")[-1] if " - " in tail else tail

    return out
