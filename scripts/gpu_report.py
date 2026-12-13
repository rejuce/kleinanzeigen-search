#!/usr/bin/env python3
"""GPU buy/resale analysis report from kleinanzeigen crawl JSONs.

Usage:
  python3 scripts/gpu_report.py data/rtx4060ti_16gb.json data/rtx5060ti_16gb.json \
      --out-dir report --top 5

Produces:
  report/gpu_prices.png        side-by-side price distributions (both GPUs)
  report/top5_<name>.png       top-N cheapest listings per GPU (table image)
  report/report.md             stats, 16GB verification, seller-age table
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kleinanzeigen.analysis import enrich, price_stats  # noqa: E402

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def parse_active_since(s):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%d.%m.%Y")
    except ValueError:
        return None


def seller_flag(active_since, seller_type):
    """Rough legitimacy flag from account age + type."""
    dt = parse_active_since(active_since)
    if dt is None:
        return "?", "unknown"
    age_days = (datetime.now() - dt).days
    if seller_type == "Gewerblicher Nutzer":
        return "commercial", f"{age_days/365:.1f}y, gewerblich"
    if age_days < 90:
        return "NEW", f"{age_days}d"
    if age_days < 365:
        return "young", f"{age_days/365:.1f}y"
    return "ok", f"{age_days/365:.1f}y"


def filter_relevant(cards):
    """Bare-card ads only, drop buy requests and whole PCs."""
    out = []
    for c in cards:
        if c.is_buy_request:
            continue
        low = c.title.lower()
        if c.is_pc_listing and "grafikkarte" not in low:
            continue
        out.append(c)
    return out


def make_distribution_chart(datasets, out_path):
    fig, axes = plt.subplots(2, 1, figsize=(11.5, 9), height_ratios=[3.2, 1],
                             gridspec_kw={"hspace": 0.15})
    colors = {"4060 Ti 16GB": "#4C78A8", "5060 Ti 16GB": "#E45756"}

    # top panel: overlaid histograms (normalized)
    ax = axes[0]
    all_prices = [p for _, cards in datasets.items() for p in (c.price for c in cards if c.price)]
    lo = int(min(all_prices) // 50 * 50)
    hi = int(max(all_prices) // 50 * 50 + 50)
    bins = list(range(lo, hi + 50, 50))
    for name, cards in datasets.items():
        prices = [c.price for c in cards if c.price]
        st = price_stats(prices)
        ax.hist(prices, bins=bins, color=colors.get(name), alpha=0.55,
                edgecolor="white", label=f"{name} (n={st['n']}, median {st['median']:.0f}€)")
        ax.axvline(st["median"], color=colors.get(name), linestyle="--", alpha=0.9)
    ax.set_title("Price distribution — bare 16GB GPU listings, kleinanzeigen.de\n"
                 f"(crawled {datetime.now():%Y-%m-%d %H:%M})", fontweight="bold")
    ax.set_xlabel("Price (€)")
    ax.set_ylabel("Listings")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)

    # bottom panel: box plots + top5 markers
    ax2 = axes[1]
    data = [[c.price for c in cards if c.price] for _, cards in datasets.items()]
    bp = ax2.boxplot(data, vert=False, widths=0.55, patch_artist=True,
                     medianprops=dict(color="black"),
                     flierprops=dict(marker="o", markersize=4, alpha=0.5))
    for patch, (name, _) in zip(bp["boxes"], datasets.items()):
        patch.set_facecolor(colors.get(name, "gray"))
        patch.set_alpha(0.6)
    for (name, cards), y in zip(datasets.items(), range(1, len(datasets) + 1)):
        top = sorted([(c.price, c) for c in cards if c.price])[:5]
        for price, c in top:
            ax2.plot(price, y, "v", color="black", ms=6)
            ax2.annotate(f"{price:.0f}", (price, y + 0.16), ha="center", fontsize=7.5)
    ax2.set_yticks(range(1, len(datasets) + 1))
    ax2.set_yticklabels(list(datasets.keys()), fontsize=9)
    ax2.set_xlabel("Price (€)")
    ax2.set_title("Box plots — ▼ = 5 cheapest listings each", fontsize=9)
    ax2.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


def make_top5_table_png(cards, out_path, title):
    rows = []
    for c in sorted([c for c in cards if c.price], key=lambda x: x.price)[:5]:
        flag, age = seller_flag(c.active_since, c.seller_type)
        vrmb = {True: "16GB✓", False: "8GB✗", None: "?VRAM"}[c.vrmb_16gb]
        ff = "2-slot✓" if c.compact_2slot else ("?" if c.slots is None else f"{c.slots}-slot")
        rows.append([f"{c.price:.0f}€{'VB' if c.negotiable else ''}", c.title[:52],
                     c.location[:20], c.posted[:14], vrmb, ff, age, flag])
    fig, ax = plt.subplots(figsize=(13, 0.55 * (len(rows) + 1.6)))
    ax.axis("off")
    ax.set_title(title, fontweight="bold", loc="left")
    tbl = ax.table(cellText=rows,
                   colLabels=["Price", "Title", "Location", "Posted", "VRAM", "Form", "Age", "Seller"],
                   loc="center", cellLoc="center")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(8.5)
    tbl.scale(1, 1.5)
    for j in range(8):
        tbl[0, j].set_facecolor("#4C78A8")
        tbl[0, j].set_text_props(color="white", fontweight="bold")
    for i, r in enumerate(rows, start=1):
        if r[7] == "NEW":
            tbl[i, 7].set_facecolor("#F4A7A7")
        elif r[7] == "commercial":
            tbl[i, 7].set_facecolor("#F9D77E")
        if r[5] == "2-slot✓":
            tbl[i, 5].set_facecolor("#BFE3BF")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jsons", nargs="+")
    ap.add_argument("--out-dir", default="report")
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    datasets = {}
    all_cards = {}
    for jp in args.jsons:
        data = json.loads(Path(jp).read_text(encoding="utf-8"))
        cards = enrich(data["items"])
        rel = filter_relevant(cards)
        name = re.search(r"(4060|5060)", data.get("query", "") + jp)
        label = f"{name.group(0) if name else Path(jp).stem} 16GB"
        datasets[label] = rel
        all_cards[label] = cards

    chart_path = out_dir / "gpu_prices.png"
    make_distribution_chart(datasets, chart_path)
    print("wrote", chart_path)

    lines = [f"# GPU price report — kleinanzeigen.de ({datetime.now():%Y-%m-%d %H:%M})", ""]
    for label, cards in datasets.items():
        prices = [c.price for c in cards if c.price]
        st = price_stats(prices)
        png = out_dir / f"top5_{label.split()[0]}.png"
        make_top5_table_png(cards, png, f"Top {args.top} cheapest — {label} (bare-card listings)")
        lines.append(f"## {label}")
        lines.append(f"- bare-card listings analyzed: **{len(cards)}** (priced: {st.get('n', 0)})")
        if st:
            lines.append(f"- price: min **{st['min']:.0f}€** | q1 {st['q1']:.0f}€ | median **{st['median']:.0f}€** | q3 {st['q3']:.0f}€ | max {st['max']:.0f}€")
            lines.append(f"- IQR outliers (suspiciously cheap/expensive): {st['outliers']}")
        lines.append("")
        lines.append(f"| # | Price | Title | VRAM | Form | Seller age | Flag | Posted |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for i, c in enumerate(sorted([c for c in cards if c.price], key=lambda x: x.price)[: args.top], 1):
            flag, age = seller_flag(c.active_since, c.seller_type)
            vrmb = {True: "16GB ✓", False: "8GB ✗", None: "?"}[c.vrmb_16gb]
            ff = "2-slot ✓" if c.compact_2slot else ("?" if c.slots is None else f"{c.slots}-slot")
            lines.append(f"| {i} | {c.price:.0f}€{' VB' if c.negotiable else ''} | {c.title[:60]} | {vrmb} | {ff} | {age} | {flag} | {c.posted} |")
        lines.append("")

        # all listings table (for manual review)
        lines.append(f"<details><summary>all {len(cards)} listings</summary>")
        lines.append("")
        lines.append("| Price | Title | VRAM | Form | Seller age | Posted | URL |")
        lines.append("|---|---|---|---|---|---|---|")
        for c in sorted(cards, key=lambda x: (x.price is None, x.price or 0)):
            flag, age = seller_flag(c.active_since, c.seller_type)
            vrmb = {True: "16GB", False: "8GB", None: "?"}[c.vrmb_16gb]
            ff = "2slot" if c.compact_2slot else ("?" if c.slots is None else f"{c.slots}slot")
            lines.append(f"| {c.price or 0:.0f}€ | {c.title[:55]} | {vrmb} | {ff} | {age} | {c.posted[:12]} | {c.url} |")
        lines.append("")
        lines.append("</details>")
        lines.append("")

    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("wrote", out_dir / "report.md")


if __name__ == "__main__":
    main()
