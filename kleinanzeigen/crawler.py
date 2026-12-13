"""Search + crawl orchestration for kleinanzeigen.de."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from .fetcher import Fetcher
from .parser import (
    parse_detail_page,
    parse_result_count,
    parse_search_page,
    parse_seller_profile,
)

BASE = "https://www.kleinanzeigen.de"


def build_search_url(query: str, page: int = 1, category: str | None = None,
                     subcategory_facet: str | None = None) -> str:
    """Build a search URL.

    query        free text, e.g. 'rtx 4060 ti 16gb'
    page         1-based result page (URL segment s-seite:N)
    category     e.g. 'c225' (PC-Zubehör & Software) or None for all categories
    subcategory_facet  e.g. 'pc_zubehoer_software.art_s:grafikkarten' to restrict
                   to the 'Grafikkarten' subcategory (bare cards only).
                   Only valid together with category='c225'.
    """
    q = quote_plus(query)
    if subcategory_facet:
        if category != "c225":
            raise ValueError("subcategory_facet only supported with category='c225'")
        seg = f"{q}/k0,{category}+{subcategory_facet}"
    else:
        seg = f"{q}/k0" + (f",{category}" if category else "")
    if page > 1:
        return f"{BASE}/s-seite:{page}/{seg}"
    return f"{BASE}/s-{seg}"


def crawl_search(query: str, category: str | None = None,
                 subcategory_facet: str | None = None,
                 max_pages: int = 10,
                 fetcher: Fetcher | None = None,
                 verbose: bool = True) -> tuple[list[dict], int]:
    """Crawl all result pages of a search. Returns (items, total_count)."""
    own = fetcher is None
    fetcher = fetcher or Fetcher(verbose=verbose)
    try:
        first_html = fetcher.get(build_search_url(query, 1, category, subcategory_facet))
        total = parse_result_count(first_html)
        items = parse_search_page(first_html)
        # facet-filtered pages don't always render a result count; in that case
        # crawl up to max_pages and stop early on an empty/short page.
        pages = max_pages
        if total:
            pages = min((total + 24) // 25, max_pages)
        if verbose:
            cnt = f"{total} results, " if total else ""
            print(f"[search] '{query}': {cnt}up to {pages} pages", flush=True)
        for p in range(2, pages + 1):
            html = fetcher.get(build_search_url(query, p, category, subcategory_facet))
            page_items = parse_search_page(html)
            if not page_items:
                break
            items.extend(page_items)
        # de-dup by adid (site occasionally repeats featured ads)
        seen, uniq = set(), []
        for it in items:
            if it["adid"] not in seen:
                seen.add(it["adid"])
                uniq.append(it)
        return uniq, total
    finally:
        if own:
            fetcher.close()


def fetch_details(items: list[dict], fetcher: Fetcher, fields: set[str] | None = None) -> list[dict]:
    """Fetch detail pages for items and merge seller/description info.

    fields: subset of {'seller', 'description'} — only fetch pages when needed.
    Seller account age ('Aktiv seit') is additionally resolved per UNIQUE
    userId via the seller profile page, which is cheap and reliable.
    """
    fields = fields or {"seller", "description"}
    for it in items:
        try:
            html = fetcher.get(it["url"])
        except Exception as exc:
            it["detail_error"] = str(exc)
            continue
        d = parse_detail_page(html)
        if "seller" in fields:
            it["seller_name"] = d["seller_name"]
            it["seller_type"] = d["seller_type"] or it.get("seller_type")
            it["active_since"] = d["active_since"] or it.get("active_since")
            it["user_id"] = d["user_id"] or it.get("user_id")
        if "description" in fields:
            it["full_description"] = d["full_description"] or it.get("full_description")

    if "seller" in fields:
        # per-unique-seller profile fetch for account age
        cache: dict[str, dict] = {}
        for it in items:
            uid = it.get("user_id")
            if not uid:
                continue
            if uid in cache:
                prof = cache[uid]
            else:
                try:
                    ph = fetcher.get(f"https://www.kleinanzeigen.de/s-bestandsliste.html?userId={uid}")
                    prof = parse_seller_profile(ph)
                except Exception:
                    prof = {}
                cache[uid] = prof
            if prof.get("active_since") and not it.get("active_since"):
                it["active_since"] = prof["active_since"]
            if prof.get("seller_type") and not it.get("seller_type"):
                it["seller_type"] = prof["seller_type"]
    return items
