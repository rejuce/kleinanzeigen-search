#!/usr/bin/env python3
"""kleinanzeigen-search CLI — generic kleinanzeigen.de search + analysis.

Product-agnostic: the tool crawls ANY query and analyzes ANY saved crawl JSON.
What a specific search is looking for (e.g. "only 16GB GPU cards") is
application logic that belongs in the prompt/caller — see
``scripts/gpu_analysis.py`` for an example extension.

Examples
--------
# crawl any query across all categories:
python -m kleinanzeigen search "thermomix" --out thermomix.json

# crawl a query, also fetch detail pages (seller age, full description):
python -m kleinanzeigen search "ibanez grg121" --details both --out ibanez.json

# generic analysis of a saved JSON (price stats + top-N cheapest, optional chart):
python -m kleinanzeigen analyze ibanez.json --top 5 --chart chart.png
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analysis import enrich, price_stats
from .crawler import crawl_search, fetch_details
from .fetcher import Fetcher


def cmd_search(args: argparse.Namespace) -> int:
    fetcher = Fetcher(min_delay=args.delay_min, max_delay=args.delay_max, verbose=True)
    try:
        items, total = crawl_search(
            args.query,
            category=args.category,
            subcategory_facet=args.facet,
            max_pages=args.max_pages,
            fetcher=fetcher,
        )
        fields = set()
        if args.details in ("seller", "both"):
            fields.add("seller")
        if args.details in ("description", "both"):
            fields.add("description")
        if fields:
            print(f"[details] fetching {len(items)} detail pages ...", flush=True)
            fetch_details(items, fetcher, fields=fields)
    finally:
        fetcher.close()

    out = {
        "query": args.query,
        "category": args.category,
        "facet": args.facet,
        "total_results": total,
        "crawled": len(items),
        "items": items,
    }
    path = Path(args.out)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] wrote {len(items)} items -> {path}", flush=True)
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.json).read_text(encoding="utf-8"))
    listings = enrich(data["items"])
    query = data.get("query", args.json)

    offers = [l for l in listings if not l.is_buy_request]
    print(f"items: {len(listings)} total, {len(listings) - len(offers)} want-to-buy ads dropped")

    prices = [l.price for l in offers if l.price]
    st = price_stats(prices)
    if st:
        print(f"\n== price stats (offers, n={st['n']}) ==")
        print(f"min {st['min']:.0f} | q1 {st['q1']:.0f} | median {st['median']:.0f} | q3 {st['q3']:.0f} | max {st['max']:.0f} | mean {st['mean']:.0f}")
        if st["outliers"]:
            print(f"outliers (IQR fence): {st['outliers']}")
    else:
        print("\n(no priced offers found)")

    print(f"\n== top {args.top} cheapest offers ==")
    cands = [l for l in offers if l.price]
    for i, l in enumerate(sorted(cands, key=lambda x: x.price)[: args.top], 1):
        print(f"  {i}. {l.price:>7.0f} EUR{' VB' if l.negotiable else '   '} | {l.title[:60]} | {l.location} | posted {l.posted} | {l.url}")

    if args.chart:
        try:
            from .chart import render_chart
            render_chart(offers, Path(args.chart), title=query, top=args.top)
            print(f"\n[chart] wrote {args.chart}")
        except ImportError as exc:
            print(f"[chart] matplotlib not available: {exc}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kleinanzeigen")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="crawl a search and save JSON")
    s.add_argument("query")
    s.add_argument("--category", default=None, help="e.g. c225 (see SKILL.md URL patterns)")
    s.add_argument("--facet", default=None, help="subcategory facet, e.g. pc_zubehoer_software.art_s:grafikkarten")
    s.add_argument("--max-pages", type=int, default=10)
    s.add_argument("--details", choices=["none", "seller", "description", "both"], default="none")
    s.add_argument("--delay-min", type=float, default=3.0)
    s.add_argument("--delay-max", type=float, default=5.0)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_search)

    a = sub.add_parser("analyze", help="analyze a saved search JSON")
    a.add_argument("json")
    a.add_argument("--top", type=int, default=5)
    a.add_argument("--chart", default=None, help="output PNG path for price distribution chart")
    a.set_defaults(func=cmd_analyze)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
