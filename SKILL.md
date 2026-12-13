---
name: Kleinanzeigen Search
description: Search kleinanzeigen.de (German classifieds) listings with a polite scraper CLI. Use when asked to find/search items on kleinanzeigen.de, analyze price distributions of listings, check seller accounts/VRAM/form-factor of GPU ads, or build watchlists of cheap offerings for resale.
---

# Kleinanzeigen Search (kleinanzeigen.de)

Search and analyze listings on **kleinanzeigen.de** (formerly eBay-Kleinanzeigen)
with a small, polite Python CLI. Use this skill when the user wants to find
listings, compare prices, detect suspicious/very cheap offers, or analyze
GPU listings (VRAM, card model, 2-slot form factor).

## When to Use

- "Find X on kleinanzeigen", "was gibt's für Y auf Kleinanzeigen"
- Price-distribution / "cheap offer" analysis of listings
- GPU listing analysis (16GB verification, compact 2-slot cards)
- Checking seller account age before buying/reselling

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
- Category filter: append `,c225` (c225 = PC-Zubehör & Software)
- Subcategory facet (bare graphics cards only):
  `https://www.kleinanzeigen.de/s-<query>/k0,c225+pc_zubehoer_software.art_s:grafikkarten`
- Detail page slug: `/s-anzeige/<slug>/<adid>-<categoryId>-<locationId>`
  - categoryId in URL: `225` = PC-Zubehör & Software, `228` = Computers & Zubehör
    (whole PCs etc. often land here)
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
| `--category c225` | restrict to PC-Zubehör & Software |
| `--facet pc_zubehoer_software.art_s:grafikkarten` | bare graphics cards only (needs `--category c225`) |
| `--max-pages N` | cap result pages (default 10, ~25 items/page) |
| `--details seller` | also fetch detail pages for account age / seller type |
| `--details description` | also fetch full descriptions |
| `--details both` | both of the above |
| `--delay-min/--delay-max` | jittered delay between requests (default 3/5s — keep it) |
| `--out FILE` | output JSON path |

### analyze

- prints counts, filters out "Suche/Ankauf" (want-to-buy) ads and whole-PC
  listings, price stats (min/q1/median/q3/max, IQR outliers), a per-listing
  16GB-status + compact-2-slot table, and the top-N cheapest candidates
- `--chart out.png` renders histogram + box plot of prices (needs matplotlib)

## Output JSON schema

`items[]`: `adid, slug, category_id, location_id, title, description_snippet,
price, price_raw, negotiable, location, posted, shipping, buy_now, n_images,
url` — plus `seller_name, seller_type, active_since, user_id, full_description`
when `--details` was used.

## GPU analysis notes (analysis.py)

- **VRAM detection**: looks for `16GB`/`8GB` in title first, then description
  context (`VRAM`, `Grafik`, `Speicher`). Beware: "16GB RAM" in a PC title is
  system RAM, not VRAM — the code skips those. Ambiguous → `None` (unknown),
  which must be verified manually via the ad text/photos.
- **Form factor (2-slot / compact)**: model-name knowledge table
  (Ventus 2X, Dual, Twin Edge, Windforce, TUF, Gaming X Trio, …) plus keyword
  hints ("dual fan", "2. Slot", "ITX"). This is a heuristic from public
  reference specs — for a real purchase decision, confirm dimensions with the
  seller. `compact_2slot=True` means: ≤2 slots, not tall, ≤ standard length.
- **Buy requests**: titles starting with "Suche"/"Ankauf"/"✨" are excluded
  from price analysis automatically.

## Etiquette / safety rules

- Keep default delays. One crawl of a typical search ≈ 1-3 minutes.
- Never run multiple crawls in parallel against the site.
- The data is for personal price research; respect kleinanzeigen.de's ToS.
- If a detail page 404s, the ad was removed — normal, not a block.
