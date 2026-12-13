#!/usr/bin/env python3
"""kleinanzeigen-search CLI.

Examples
--------
# bare GPU cards only, all pages:
python -m kleinanzeigen search "rtx 4060 ti" --category c225 --facet pc_zubehoer_software.art_s:grafikkarten --out 4060ti.json

# full-text search across all categories:
python -m kleinanzeigen search "rtx 5060 ti 16gb" --out 5060ti.json

# also fetch detail pages (seller age, full description):
python -m kleinanzeigen search "rtx 4060 ti 16gb" --details seller --out x.json

# analyze a saved JSON (price histogram + top listings):
python -m kleinanzeigen analyze x.json --chart chart.png --top 5
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .analysis import enrich, histogram, price_stats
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
    cards = enrich(data["items"])

    keep = [c for c in cards if not c.is_buy_request]
    bare = [c for c in keep if not c.is_pc_listing]
    print(f"items: {len(cards)} total, {len(keep)} non-buy-request, {len(bare)} non-PC (likely bare cards)")

    for label, subset in (("bare-card ads", bare), ("all non-WTB", keep)):
        prices = [c.price for c in subset if c.price]
        st = price_stats(prices)
        if st:
            print(f"\n== price stats ({label}, n={st['n']}) ==")
            print(f"min {st['min']:.0f} | q1 {st['q1']:.0f} | median {st['median']:.0f} | q3 {st['q3']:.0f} | max {st['max']:.0f} | mean {st['mean']:.0f}")
            if st["outliers"]:
                print(f"outliers (IQR fence): {st['outliers']}")

    # 16GB verification table
    print("\n== 16GB status ==")
    for c in sorted(bare, key=lambda x: (x.price is None, x.price or 0)):
        flag = {True: "16GB?", False: "8GB", None: "??"}[c.vrmb_16gb]
        compact = "COMPACT-2SLOT" if c.compact_2slot else ""
        print(f"  {flag:>9} | {c.price or 0:>7.0f} EUR{' VB' if c.negotiable else '   '} | {c.title[:58]:58} | {c.location[:18]:18} | {compact} {c.form_factor_evidence[:40]}")

    # top-N cheapest verified-ish
    print(f"\n== top {args.top} cheapest (16GB or unknown, bare cards) ==")
    cands = [c for c in bare if c.vrmb_16gb is not False and c.price]
    for i, c in enumerate(sorted(cands, key=lambda x: x.price)[: args.top], 1):
        print(f"  {i}. {c.price:>6.0f} EUR | {c.title[:60]} | {c.location} | posted {c.posted} | {c.url}")

    if args.chart:
        try:
            from .chart import render_charts
            render_charts(data, cards, Path(args.chart))
            print(f"\n[chart] wrote {args.chart}")
        except ImportError as exc:
            print(f"[chart] matplotlib not available: {exc}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kleinanzeigen")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="crawl a search and save JSON")
    s.add_argument("query")
    s.add_argument("--category", default=None, help="e.g. c225")
    s.add_argument("--facet", default=None, help="e.g. pc_zubehoer_software.art_s:grafikkarten")
    s.add_argument("--max-pages", type=int, default=10)
    s.add_argument("--details", choices=["none", "seller", "description", "both"], default="none")
    s.add_argument("--delay-min", type=float, default=3.0)
    s.add_argument("--delay-max", type=float, default=5.0)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_search)

    a = sub.add_parser("analyze", help="analyze a saved search JSON")
    a.add_argument("json")
    a.add_argument("--top", type=int, default=5)
    a.add_argument("--chart", default=None, help="output PNG path for price distribution charts")
    a.set_defaults(func=cmd_analyze)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
