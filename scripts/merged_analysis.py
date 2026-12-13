#!/usr/bin/env python3
"""Merged GPU resale analysis across multiple crawl JSONs.

Classifies each listing to an exact GPU model (4060 Ti / 5060 Ti / other),
filters to genuine 16GB bare-card sales, verifies seller account age, marks
compact 2-slot designs, and renders:

  - price distribution chart (histogram + box plot per GPU)
  - top-N cheapest tables per GPU (with seller-age + form-factor columns)

Usage:
  python3 scripts/merged_analysis.py data/rtx4060ti_16gb.json data/rtx5060ti_16gb.json \
      --out-dir report --top 5
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kleinanzeigen.analysis import MODEL_SPECS, enrich, price_stats  # noqa: E402

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# exact-GPU detection: ordered, most specific first
GPU_PATTERNS = [
    ("RTX 5070 Ti", re.compile(r"5070\s*ti", re.I)),
    ("RTX 5070", re.compile(r"\b5070\b", re.I)),
    ("RTX 4070 Ti Super", re.compile(r"4070\s*ti\s*(super)?", re.I)),
    ("RTX 4070", re.compile(r"\b4070\b(?!.*ti)", re.I)),
    ("RTX 5060 Ti", re.compile(r"5060\s*ti", re.I)),
    ("RTX 4060 Ti", re.compile(r"4060\s*ti", re.I)),
    ("RTX 5060", re.compile(r"\b5060\b(?!.*ti)", re.I)),
    ("RX 9060 XT", re.compile(r"9060\s*xt", re.I)),
    ("RX 6800", re.compile(r"6800\s*(xt)?", re.I)),
    ("RTX 3060", re.compile(r"\b3060\b", re.I)),
]


def _first_match(source: str):
    """Return (name, pos) of the earliest-matching GPU pattern, or None.

    Earliest position wins because comparison mentions ('wie 3080 5060 TI')
    appear at the end of titles, while the actual product comes first.
    """
    best = None
    for name, pat in GPU_PATTERNS:
        m = pat.search(source)
        if m and (best is None or m.start() < best[1]):
            best = (name, m.start())
    return best

SWAP_RE = re.compile(r"\btausch|\bgegen\b|tauschen|tausche", re.I)
WTB_RE = re.compile(r"^\s*(suche|✨|★|ankauf|kf[oa]ufe|gesucht|buy)\b|gesucht\s*$|ich\s+s[cu]{1,2}[hu]?e", re.I)
# 'ich suche' incl. common typos (scuhe, suche, such e...)
WTB_DESC_RE = re.compile(r"ich\s+s[a-zü]{0,3}[hu]{1,2}[eü]?\b.{0,20}(eine|rtx|grafikkarte|gpu)|suche\s+hier", re.I)
BOX_ONLY_RE = re.compile(r"\bnur\s+(ovp|leerkarton|originalverpackung|box)|keine\s+karte|ohne\s+grafikkarte|nur\s+verpackung", re.I)
WATERBLOCK_RE = re.compile(r"waterblock|wasserkühlung.*(zubehör|kühlkörper)|kühler\s+für", re.I)
EGPU_RE = re.compile(r"\begpu\b|ai\s*box|thunderbolt", re.I)


def detect_gpu(title: str, desc: str, slug: str = "") -> str:
    """Classify the GPU being SOLD from the TITLE first (most reliable).

    Descriptions are NOT used for GPU identification: sellers routinely
    mention other cards there ('wie 3080 5060 TI', 'ich verkaufe eine
    5070 Ti' typos, comparison charts). Empty/generic titles fall back to
    the URL slug, which is seller-written but usually model-accurate.
    """
    for source in (title, slug.replace("-", " ")):
        if not source.strip():
            continue
        hit = _first_match(source)
        if hit:
            return hit[0]
    return "Other"


def model_series(card) -> str | None:
    """Extract the series (e.g. '5060 Ti') from a known AIB model keyword."""
    text = f"{html_lib.unescape(card.title)} {card.description_snippet or ''}".lower()
    if not card.model:
        return None
    m = re.search(r"(4060|5060|4070|5070|3060|9060)", card.model)
    return m.group(1) if m else None


def seller_age_days(active_since: str | None):
    if not active_since:
        return None
    try:
        dt = datetime.strptime(active_since, "%d.%m.%Y")
    except ValueError:
        return None
    return (datetime.now() - dt).days


def seller_label(card) -> tuple[str, str]:
    days = seller_age_days(card.active_since)
    commercial = (card.seller_type or "") == "Gewerblicher Nutzer"
    if days is None:
        return "?", "account age unknown"
    y = days / 365
    if commercial:
        return "commercial", f"{y:.1f}y (gewerblich)"
    if days < 90:
        return "NEW!", f"{days}d"
    if days < 365:
        return "young", f"{y:.1f}y"
    return "ok", f"{y:.1f}y"


def classify(card):
    """Return (keep: bool, reason: str)."""
    title = html_lib.unescape(card.title)
    desc = (card.full_description or "") + " " + (card.description_snippet or "")
    if WTB_RE.search(title) or WTB_DESC_RE.search(desc[:300]) or re.match(r"\s*suche\b", desc, re.I):
        return False, "want-to-buy ad"
    if SWAP_RE.search(title):
        return False, "swap ad (Tausch)"
    if BOX_ONLY_RE.search(title) or BOX_ONLY_RE.search(desc[:200]):
        return False, "box/OVP-only, no card"
    if WATERBLOCK_RE.search(title):
        return False, "accessory (waterblock)"
    if card.price is not None and card.price < 50:
        return False, "price < 50€ (not a card sale)"
    if card.is_pc_listing and "grafikkarte" not in title.lower():
        return False, "whole PC listing"
    return True, ""


def form_factor_label(c) -> str:
    suspect = "PRICE-BELOW-MARKET" in (c.form_factor_evidence or "")
    if c.compact_2slot:
        base = "2-SLOT ✓"
    elif c.slots is None:
        base = "?"
    elif c.slots >= 3:
        base = f"{c.slots}-slot ✗"
    elif c.height_class == "tall":
        base = "2.5-slot/tall ✗"
    else:
        base = f"{c.slots}-slot ~"
    return base + (" ⚠" if suspect else "")


def make_chart(groups, out_path):
    colors = {"RTX 4060 Ti": "#4C78A8", "RTX 5060 Ti": "#E45756"}
    fig, axes = plt.subplots(2, 1, figsize=(11.5, 9.5), height_ratios=[3.2, 1],
                             gridspec_kw={"hspace": 0.18})
    all_prices = [c.price for cards in groups.values() for c in cards if c.price]
    lo = int(min(all_prices) // 50 * 50)
    hi = int(max(all_prices) // 50 * 50 + 50)
    bins = list(range(lo, hi + 50, 50))

    ax = axes[0]
    for name, cards in groups.items():
        prices = [c.price for c in cards if c.price]
        st = price_stats(prices)
        col = colors.get(name, "#888")
        ax.hist(prices, bins=bins, color=col, alpha=0.55, edgecolor="white",
                label=f"{name} 16GB (n={st['n']}, median {st['median']:.0f}€, IQR {st['q1']:.0f}–{st['q3']:.0f}€)")
        ax.axvline(st["median"], color=col, linestyle="--", alpha=0.9)
    ax.set_title("Price distribution — genuine 16GB GPU listings, kleinanzeigen.de\n"
                 f"(crawled {datetime.now():%Y-%m-%d %H:%M}, bare-card sales only)",
                 fontweight="bold")
    ax.set_xlabel("Price (€)")
    ax.set_ylabel("Listings")
    ax.legend(loc="upper right")
    ax.grid(axis="y", alpha=0.3)

    ax2 = axes[1]
    data = [[c.price for c in cards if c.price] for cards in groups.values()]
    bp = ax2.boxplot(data, vert=False, widths=0.55, patch_artist=True,
                     medianprops=dict(color="black"),
                     flierprops=dict(marker="o", markersize=4, alpha=0.5))
    for patch, name in zip(bp["boxes"], groups.keys()):
        patch.set_facecolor(colors.get(name, "#888"))
        patch.set_alpha(0.6)
    for name, cards in groups.items():
        y = list(groups.keys()).index(name) + 1
        for c in sorted([c for c in cards if c.price], key=lambda x: x.price)[:5]:
            ax2.plot(c.price, y, "v", color="black", ms=6)
            ax2.annotate(f"{c.price:.0f}", (c.price, y + 0.17), ha="center", fontsize=7.5)
    # silence: orientation deprecation handled by matplotlib default
    ax2.set_yticks(range(1, len(groups) + 1))
    ax2.set_yticklabels(list(groups.keys()), fontsize=10)
    ax2.set_xlabel("Price (€)")
    ax2.set_title("Box plots — ▼ = 5 cheapest genuine 16GB listings each", fontsize=9)
    ax2.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


def make_top_table(cards, out_path, title, top):
    rows = []
    for i, c in enumerate(sorted([c for c in cards if c.price], key=lambda x: x.price)[:top], 1):
        flag, age = seller_label(c)
        vr = {True: "16GB ✓", False: "8GB ✗", None: "? VRAM"}[c.vrmb_16gb]
        rows.append([str(i), f"{c.price:.0f}€{' VB' if c.negotiable else ''}",
                     html_lib.unescape(c.title)[:55], c.location[:22], c.posted[:16],
                     vr, form_factor_label(c), age, flag])
    fig, ax = plt.subplots(figsize=(14, 0.5 * (len(rows) + 1.8)))
    ax.axis("off")
    ax.set_title(title, fontweight="bold", loc="left")
    tbl = ax.table(cellText=rows,
                   colLabels=["#", "Price", "Title", "Location", "Posted", "VRAM", "Form factor", "Seller age", "Flag"],
                   loc="center", cellLoc="center")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(8.5)
    tbl.scale(1, 1.6)
    for j in range(9):
        tbl[0, j].set_facecolor("#4C78A8")
        tbl[0, j].set_text_props(color="white", fontweight="bold")
    for i, r in enumerate(rows, start=1):
        if r[8] == "NEW!":
            tbl[i, 8].set_facecolor("#F4A7A7")
        elif r[8] == "commercial":
            tbl[i, 8].set_facecolor("#F9D77E")
        if "✓" in r[6]:
            tbl[i, 6].set_facecolor("#BFE3BF")
        elif "✗" in r[6]:
            tbl[i, 6].set_facecolor("#F4C7C3")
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

    # merge + dedup by adid
    merged: dict[str, dict] = {}
    for jp in args.jsons:
        data = json.loads(Path(jp).read_text(encoding="utf-8"))
        for it in data["items"]:
            merged.setdefault(it["adid"], it)
    cards = enrich(list(merged.values()))
    print(f"merged unique listings: {len(cards)}")

    groups: dict[str, list] = {"RTX 4060 Ti": [], "RTX 5060 Ti": []}
    dropped = {"want-to-buy ad": 0, "swap ad (Tausch)": 0, "box/OVP-only, no card": 0,
               "accessory (waterblock)": 0, "price < 50€ (not a card sale)": 0,
               "whole PC listing": 0}
    other_gpu = []
    for c in cards:
        keep, reason = classify(c)
        if not keep:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        gpu = detect_gpu(html_lib.unescape(c.title), c.full_description or "", c.slug)
        # cross-check with AIB model keyword when title was empty/ambiguous
        if gpu == "Other" and c.model:
            ser = model_series(c)
            if ser == "4060":
                gpu = "RTX 4060 Ti"
            elif ser == "5060":
                gpu = "RTX 5060 Ti"
        if gpu not in groups:
            other_gpu.append((gpu, c))
            continue
        if EGPU_RE.search(html_lib.unescape(c.title)):
            other_gpu.append((gpu + " (eGPU/Box)", c))
            continue
        # price plausibility flags (kept, but marked for manual review)
        if gpu == "RTX 4060 Ti" and c.price and c.price < 250:
            c.form_factor_evidence = (c.form_factor_evidence + "; ") if c.form_factor_evidence else ""
            c.form_factor_evidence += "PRICE-BELOW-MARKET (suspect)"
        if c.vrmb_16gb is False:
            continue  # explicit 8GB -> not a 16GB listing
        if c.vrmb_16gb is None:
            # verify via description keywords
            text = (c.full_description or "") + " " + c.title
            if not re.search(r"16\s*gb", text, re.I):
                continue
        groups[gpu].append(c)

    print("dropped:", dropped)
    print("other-GPU listings set aside:", len(other_gpu))
    for name, cards_g in groups.items():
        prices = [c.price for c in cards_g if c.price]
        st = price_stats(prices)
        print(f"{name}: {len(cards_g)} genuine 16GB listings | median {st['median']:.0f}€ | IQR {st['q1']:.0f}-{st['q3']:.0f}€ | min {st['min']:.0f}€ max {st['max']:.0f}€")

    chart = out_dir / "gpu_price_distribution.png"
    make_chart(groups, chart)
    print("wrote", chart)

    md = [f"# RTX 4060 Ti vs 5060 Ti (16GB) — kleinanzeigen.de resale analysis",
          f"_crawled {datetime.now():%Y-%m-%d %H:%M}; {len(cards)} unique listings merged, filtered to genuine 16GB bare-card sales_", ""]
    for name, cards_g in groups.items():
        prices = [c.price for c in cards_g if c.price]
        st = price_stats(prices)
        png = out_dir / f"top{args.top}_{name.replace(' ', '_')}.png"
        make_top_table(cards_g, png, f"Top {args.top} cheapest genuine {name} 16GB listings", args.top)
        md.append(f"## {name} 16GB")
        md.append(f"- genuine listings: **{len(cards_g)}** (priced: {st.get('n', 0)})")
        md.append(f"- price: min **{st['min']:.0f}€** | q1 {st['q1']:.0f}€ | **median {st['median']:.0f}€** | q3 {st['q3']:.0f}€ | max {st['max']:.0f}€")
        md.append(f"- outliers beyond IQR fences: {st['outliers']}")
        md.append("")
        md.append(f"### Top {args.top} cheapest (seller-verified)")
        md.append("| # | Price | Title | VRAM | Form factor | Seller age | Flag | Posted | Location |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for i, c in enumerate(sorted([c for c in cards_g if c.price], key=lambda x: x.price)[: args.top], 1):
            flag, age = seller_label(c)
            vr = {True: "16GB ✓", False: "8GB ✗", None: "?"}[c.vrmb_16gb]
            md.append(f"| {i} | {c.price:.0f}€{' VB' if c.negotiable else ''} | {html_lib.unescape(c.title)[:60]} | {vr} | {form_factor_label(c)} | {age} | {flag} | {c.posted} | {c.location} |")
        md.append("")
        md.append("<details><summary>all genuine listings</summary>")
        md.append("")
        md.append("| Price | Title | VRAM | Form | Seller age | Flag | Posted | URL |")
        md.append("|---|---|---|---|---|---|---|---|")
        for c in sorted(cards_g, key=lambda x: (x.price is None, x.price or 0)):
            flag, age = seller_label(c)
            vr = {True: "16GB", False: "8GB", None: "?"}[c.vrmb_16gb]
            md.append(f"| {c.price or 0:.0f}€ | {html_lib.unescape(c.title)[:55]} | {vr} | {form_factor_label(c)} | {age} | {flag} | {c.posted[:12]} | {c.url} |")
        md.append("")
        md.append("</details>")
        md.append("")

    if other_gpu:
        md.append("## Set aside (other GPU models found in the searches)")
        md.append("")
        for gpu, c in sorted(other_gpu, key=lambda x: (x[1].price is None, x[1].price or 0)):
            md.append(f"- [{gpu}] {c.price or 0:.0f}€ — {html_lib.unescape(c.title)[:70]} ({c.url})")
        md.append("")

    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote", out_dir / "report.md")


if __name__ == "__main__":
    main()
