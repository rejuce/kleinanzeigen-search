# kleinanzeigen-search

Polite scraper + generic analysis toolkit for [kleinanzeigen.de](https://www.kleinanzeigen.de)
(German classifieds, formerly eBay-Kleinanzeigen), plus a reusable agent skill
(`SKILL.md`).

The toolkit is **product-agnostic**: it crawls any query and analyzes any
saved crawl JSON (price stats, top-N cheapest, chart, seller account age).
What a specific search is looking for — e.g. "only genuine 16GB graphics
cards" — is domain logic that lives in the prompt/caller layer;
`scripts/gpu_analysis.py` is a worked example of that pattern.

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
| category filter | append `,c<id>` (e.g. `c225` = PC-Zubehör & Software) |
| subcategory facet | `,c<id>+<facet-path>` (e.g. `c225+pc_zubehoer_software.art_s:grafikkarten`) |
| detail page | `/s-anzeige/<slug>/<adid>-<catId>-<locId>` |
| seller profile | `/s-bestandsliste.html?userId=<id>` (other ads by seller) |

Detail pages embed `Aktiv seit DD.MM.YYYY` (account age),
`Privater Nutzer`/`Gewerblicher Nutzer`, `userId=<n>`, and the full
description in JSON-LD.

## Install

```bash
pip install -r requirements.txt   # requests required; matplotlib optional
```

## Usage

```bash
# crawl any query (optionally restricted to a category/facet), incl. seller info
python3 -m kleinanzeigen search "rtx 4060 ti 16gb" \
  --category c225 --facet pc_zubehoer_software.art_s:grafikkarten \
  --max-pages 6 --details both --out data/4060ti.json

# generic analysis: stats, top-5 cheapest, chart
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
listings = enrich(items)          # typed Listing objects (generic)
offers = [l for l in listings if not l.is_buy_request]
st = price_stats([l.price for l in offers if l.price])
```

## Domain-specific analysis (scripts/gpu_analysis.py)

`scripts/gpu_analysis.py` shows how to add a domain layer without touching the
package: it merges crawl JSONs, classifies GPUs from titles, verifies 16GB
VRAM, applies AIB form-factor heuristics (model-name table + keywords),
filters swap/box-only/accessory ads, flags seller age, and writes
`report/report.md` + charts:

```bash
python3 scripts/gpu_analysis.py data/rtx4060ti_16gb.json data/rtx5060ti_16gb.json \
  --out-dir report --top 5            # add --report-only to skip charts
```

GPU heuristic limits: VRAM detection relies on explicit `16GB`/`8GB` markers
("16GB RAM" in a PC title is system RAM and is ignored); unknown → flagged for
manual check. The 2-slot/compact verdict comes from public reference specs of
common AIB models, not a measurement of the specific card — confirm with the
seller before buying.

## Etiquette

Personal price research only. Keep the default delays, don't parallelize, and
respect kleinanzeigen.de's terms of service.
