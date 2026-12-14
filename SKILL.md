---
name: Kleinanzeigen Search
description: Search kleinanzeigen.de (German classifieds) listings with a polite scraper CLI. Use when asked to find/search items on kleinanzeigen.de, analyze price distributions of listings, check seller accounts, or build watchlists of cheap offerings. Product-agnostic: any query works; domain-specific filtering (e.g. GPUs) is done in the analysis layer.
---

# Kleinanzeigen Search (kleinanzeigen.de)

Search listings on **kleinanzeigen.de** (formerly eBay-Kleinanzeigen) with a
small, polite Python CLI. The skill is **product-agnostic**: it crawls ANY
query and analyzes ANY saved crawl JSON (price stats, top-N cheapest,
optional chart, seller account age).

What a specific search is *looking for* — e.g. "only genuine 16GB graphics
cards", "only items with OVP", "exclude swaps" — is **application logic that
belongs in the prompt/caller layer**, not in this skill. See
"Domain-specific analysis" below; `scripts/gpu_analysis.py` is a worked
example of that pattern.

## When to Use

- "Find X on kleinanzeigen", "was gibt's für Y auf Kleinanzeigen"
- Price-distribution / "cheap offer" analysis of any listing set
- Checking seller account age / type before buying or reselling
- Building watchlists or resale analyses (with caller-side filtering)

## How the site is accessed (important)

kleinanzeigen.de sits behind **Akamai Bot Manager / WAF**. Empirically
(2026-12-13) plain HTTPS GET requests with a browser User-Agent and German
Accept-Language headers succeed **without any JS challenge** from a residential
IP. The CLI therefore uses `requests` + browser-like headers, 2.5-5s jittered
delays, retries with backoff, and block detection. Do NOT reduce delays or
parallelize — that is what triggers Akamai. If you ever get 403s with Akamai
markers, stop and wait; optionally fall back to the browser tool.

Known-good URL patterns (verified 2026-12-13):

- Search: `https://www.kleinanzeigen.de/s-<query>/k0` (query words joined by `-`)
- Pagination: `https://www.kleinanzeigen.de/s-seite:<N>/<query>/k0` (NOT `?seite=N`)
- Category filter: append `,c<id>` (e.g. `c225` = PC-Zubehör & Software)
- Subcategory facet: `,c<id>+<facet-path>` (example:
  `c225+pc_zubehoer_software.art_s:grafikkarten` restricts to bare graphics
  cards; facets are category-specific — check the site's filter URLs)
- Detail page slug: `/s-anzeige/<slug>/<adid>-<categoryId>-<locationId>`
- Seller info: detail pages come in 3 variants (full SSR ~215KB desktop-UA,
  React ~1.5MB with `<!-- -->` comment nodes inside `Aktiv seit`, mobile ~90KB).
  The CLI defaults to the **mobile UA** (stable, clean JSON-LD Product
  description). Account age (`Aktiv seit DD.MM.YYYY`) is resolved per unique
  `userId` via `https://www.kleinanzeigen.de/s-bestandsliste.html?userId=<id>`
  (~57KB, reliable). Seller type: `Privater Nutzer` / `Gewerblicher Nutzer`.
- Result count: `N Ergebnisse` (present on unfiltered searches, sometimes
  missing on facet-filtered pages).
- `scripts/re_enrich.py FILE.json ...` re-fetches missing details/seller ages
  for a saved crawl JSON (mobile variant + per-seller profile cache).

## Prerequisites

- Python 3 with `requests` (stdlib-only fallbacks otherwise). Optional:
  `matplotlib` for the `analyze --chart` PNG output.

## How to Run

The skill is **self-contained**: this `SKILL.md` and the `kleinanzeigen/`
package live in the same folder. Locate the folder at runtime, then run the
module from inside it:

```bash
# find the skill folder
find /workspace -maxdepth 4 -type d -name kleinanzeigen 2>/dev/null | head -n1

cd <that folder's parent>
python3 -m kleinanzeigen search "<query>" [options] --out data.json
python3 -m kleinanzeigen analyze data.json [--top 5] [--chart chart.png]
```

### search options

| flag | meaning |
|---|---|
| `--category c225` | restrict to a category (id, e.g. c225 = PC-Zubehör & Software) |
| `--facet <facet-path>` | subcategory facet (needs `--category`; see URL patterns above) |
| `--max-pages N` | cap result pages (default 10, ~25 items/page) |
| `--details seller` | also fetch detail pages for account age / seller type |
| `--details description` | also fetch full descriptions |
| `--details both` | both of the above |
| `--delay-min/--delay-max` | jittered delay between requests (default 3/5s — keep it) |
| `--out FILE` | output JSON path |

### analyze

Generic, product-agnostic post-processing of a saved crawl JSON:

- drops want-to-buy ("Suche/Ankauf") ads, then prints price stats
  (min/q1/median/q3/max, mean, IQR outliers) and the top-N cheapest offers
- `--chart out.png` renders histogram + box plot of prices (needs matplotlib)

Any further filtering or classification (e.g. "only 16GB GPUs") is done by
the caller — see below.

## Output JSON schema

`items[]`: `adid, slug, category_id, location_id, title, description_snippet,
price, price_raw, negotiable, location, posted, shipping, buy_now, n_images,
url` — plus `seller_name, seller_type, active_since, user_id, full_description`
when `--details` was used.

## Domain-specific analysis (prompt layer)

The CLI stays generic on purpose. When the task has a domain angle (a product
category, a spec to verify, a form factor, a condition), encode that logic in
the **prompt** that drives the skill, typically as a small post-processing
script over the saved crawl JSON that:

1. loads `items[]` via `kleinanzeigen.analysis.enrich()` (typed `Listing`s),
2. classifies/filters listings according to the task's criteria,
3. computes stats (`price_stats`) and renders tables/charts.

`scripts/gpu_analysis.py` is the reference implementation for one such domain
("genuine 16GB bare graphics cards, compact form factor preferred"): GPU model
detection from titles, VRAM verification, AIB form-factor heuristics,
swap/box-only/accessory filtering, seller-age flags, and a markdown report.
Adapt that pattern (or write a fresh small script) for other domains instead
of adding domain knowledge to the package.

## Etiquette / safety rules

- Keep default delays. One crawl of a typical search ≈ 1-3 minutes.
- Never run multiple crawls in parallel against the site.
- The data is for personal price research; respect kleinanzeigen.de's ToS.
- If a detail page 404s, the ad was removed — normal, not a block.
