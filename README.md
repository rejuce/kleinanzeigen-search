# kleinanzeigen-search

Polite scraper + analysis toolkit for [kleinanzeigen.de](https://www.kleinanzeigen.de)
(German classifieds, formerly eBay-Kleinanzeigen). Includes a reusable agent
skill (`SKILL.md`) for generic searches.

## Why plain HTTP works (Akamai notes)

kleinanzeigen.de is protected by Akamai Bot Manager / WAF, but as of
2026-12-13 plain GET requests succeed from a residential IP **without any JS
challenge**, provided you:

- send a realistic browser `User-Agent` (no python/curl markers),
- send German `Accept-Language` and normal browser `Accept*` headers,
- accept gzip/br encoding,
- stay slow and sequential (~0.2-0.4 req/s, jittered 2.5-5s delays).

No cookies, no TLS fingerprint rotation, no headless browser needed for
read-only searches. The fetcher detects Akamai block pages (markers:
"Access Denied", "Reference #", "captcha") and backs off instead of hammering.

### Page variants (important)

Detail pages are served in two variants depending on UA and session state:

| variant | size | seller block | description |
|---|---|---|---|
| full SSR (desktop UA, 1st request) | ~215KB | `userprofile-vip-details-text` span, clean | JSON-LD Product |
| React (desktop UA, later requests) | ~1.5MB | `Aktiv seit <!-- -->DD.MM.YYYY` (comment nodes!) | only in HTML-escaped JSON (`seoContents`) |
| mobile (iPhone UA) | ~90KB | none | clean JSON-LD Product |

Consequences baked into the code:

- **Crawl with the mobile UA** (`Fetcher(mobile=True)`, default): stable,
  lightweight, clean JSON-LD descriptions.
- **Seller account age** is fetched per unique `userId` from
  `/s-bestandsliste.html?userId=<id>` (~57KB, mobile-served, reliable).
- The `ACTIVE_SINCE_RE` regex tolerates `<!-- -->` comment nodes so the
  React variant parses too.

What triggers Akamai (avoid): parallel requests, sub-second delays,
python-requests default UA, many detail-page fetches back-to-back, datacenter
IPs. If blocked: wait, or use a real browser session.

## URL patterns (verified)

| purpose | pattern |
|---|---|
| search | `/s-<query-with-dashes>/k0` |
| page N | `/s-seite:<N>/<query>/k0` |
| category filter | append `,c225` (PC-Zubehör & Software) |
| bare GPUs only | `/s-<query>/k0,c225+pc_zubehoer_software.art_s:grafikkarten` |
| detail page | `/s-anzeige/<slug>/<adid>-<catId>-<locId>` |
| seller profile | `/s-bestandsliste.html?userId=<id>` (other ads by seller) |

Category ids seen in ad URLs: `225` = PC-Zubehör & Software, `228` = Computers
& Zubehör (whole PCs usually). Detail pages embed `Aktiv seit DD.MM.YYYY`
(account age), `Privater Nutzer`/`Gewerblicher Nutzer`, `userId=<n>`, and the
full description in JSON-LD.

## Install

```bash
pip install -r requirements.txt   # requests required; matplotlib optional
```

## Usage

```bash
# crawl bare-GPU listings for a query, incl. seller info + full descriptions
python3 -m kleinanzeigen search "rtx 4060 ti 16gb" \
  --category c225 --facet pc_zubehoer_software.art_s:grafikkarten \
  --max-pages 6 --details both --out data/4060ti.json

# analyze: stats, 16GB table, top-5 cheapest, chart
python3 -m kleinanzeigen analyze data/4060ti.json --top 5 --chart chart.png
```

Library use:

```python
from kleinanzeigen.fetcher import Fetcher
from kleinanzeigen.crawler import crawl_search, fetch_details
from kleinanzeigen.analysis import enrich, price_stats

items, total = crawl_search("rtx 5060 ti 16gb", category="c225",
                            subcategory_facet="pc_zubehoer_software.art_s:grafikkarten")
with Fetcher() as f: ...
fetch_details(items, f, fields={"seller", "description"})
cards = enrich(items)   # VRAM detection + 2-slot form-factor heuristics
```

## GPU heuristics (limits)

- VRAM: explicit `16GB`/`8GB` markers in title/description; "16GB RAM" in PC
  titles is system RAM and ignored. Unknown → flagged for manual check.
- 2-slot/compact: model-name table (Ventus 2X, ASUS Dual, Zotac Twin Edge,
  Gigabyte Windforce/Eagle, …) + text keywords. Public reference specs, not a
  measurement of the specific card — confirm with the seller before buying.

## Etiquette

Personal price research only. Keep the default delays, don't parallelize, and
respect kleinanzeigen.de's terms of service.
