#!/usr/bin/env python3
"""GPU listing analysis — an EXAMPLE of domain-specific post-processing.

The kleinanzeigen package itself is product-agnostic (crawl -> generic listing
objects -> price stats). What a specific search is looking for — here "genuine
16GB bare graphics cards only, compact form factor preferred" — is this kind of
extension. An agent using the skill adapts this pattern per task: classify,
filter, and verify against the ad text, then compute stats.

What this script does
---------------------
- merges + de-dups one or more crawl JSONs by adid
- drops want-to-buy/swap/box-only/accessory ads and whole-PC listings
- classifies each listing to a GPU model from the TITLE first (earliest-match
  wins; descriptions are not used for identification because sellers mention
  other cards there), falling back to the URL slug
- verifies the sold card is 16GB (explicit marker; "16GB RAM" in a PC title is
  system RAM and is ignored)
- infers form factor (slots/height/length) from a small knowledge table of
  common AIB model names + keyword hints — a heuristic from public reference
  specs, NOT a measurement; confirm with the seller before buying
- flags seller account age (from --details seller enrichment)
- renders report/report.md + distribution chart + top-N table PNGs

Usage:
  python3 scripts/gpu_analysis.py data/rtx4060ti_16gb.json data/rtx5060ti_16gb.json \
      --out-dir report --top 5 [--report-only]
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

# --------------------------------------------------------------------------
# Domain knowledge: GPUs (this whole block is example/application logic)
# --------------------------------------------------------------------------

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

# model -> (slots, length_class, height_class)
# slots: number of expansion slots (2 = compact dual-slot)
# length_class: 'compact' (~<=250mm), 'standard' (~250-310mm), 'large' (>310mm)
# height_class: 'standard' (<=~130mm, fits most cases), 'tall' (>~130mm)
MODEL_SPECS = {
    # --- MSI ---
    "ventus 2x": (2, "compact", "standard"),
    "ventus 2x oc": (2, "compact", "standard"),
    "ventus 3x": (2, "standard", "standard"),
    "gaming x slim": (2, "compact", "standard"),
    "gaming x trio": (3, "large", "standard"),
    "gaming z trio": (3, "large", "standard"),
    # --- Gigabyte ---
    "windforce": (2, "standard", "standard"),
    "windforce oc": (2, "standard", "standard"),
    "eagle": (2, "standard", "standard"),
    "eagle oc": (2, "standard", "standard"),
    "gaming oc": (3, "large", "standard"),
    "aorus master": (3, "large", "tall"),
    "aorus elite": (3, "large", "standard"),
    # --- ASUS ---
    "dual": (2, "compact", "standard"),
    "dual oc": (2, "compact", "standard"),
    "tuf": (2, "standard", "tall"),       # TUF = 2.5 slot but ~2-slot height on 4060Ti/5060Ti
    "tuf gaming": (2, "standard", "tall"),
    "proart": (3, "large", "standard"),
    # --- Zotac ---
    "twin edge": (2, "compact", "standard"),
    "amp": (2, "standard", "standard"),
    # --- PNY ---
    "dual fan": (2, "compact", "standard"),
    "occ": (2, "standard", "standard"),
    # --- Palit ---
    "infinity": (2, "standard", "standard"),
    "infinity 2": (2, "standard", "standard"),
    "infinity 3": (3, "large", "standard"),
    "gamerock": (2, "standard", "standard"),
    # --- Inno3D ---
    "twin x2": (2, "compact", "standard"),
    "twin x3": (2, "standard", "standard"),
    # --- KFA2 ---
    "screenshot": (3, "large", "tall"),
    "ex-core": (2, "standard", "standard"),
    # --- Sapphire (AMD, included for completeness) ---
    "pulse": (2, "standard", "standard"),
    "nitro+": (3, "large", "tall"),
}

VRAM_16GB_RES = [
    re.compile(r"\b16\s*gb\b", re.I),
    re.compile(r"\b16gb\b", re.I),
    re.compile(r"\b16\s*g\s*b\b", re.I),
]
VRAM_8GB_RE = re.compile(r"\b8\s*gb\b|\b8gb\b", re.I)

SWAP_RE = re.compile(r"\btausch|\bgegen\b|tauschen|tausche", re.I)
WTB_TITLE_RE = re.compile(r"^\s*(suche|✨|★|ankauf|kf[oa]ufe|gesucht|buy)\b", re.I)
WTB_DESC_RE = re.compile(
    r"\bich\s+(?:suche|such|scuhe|sueche)\b|\bsuche\s+hier\b|\bgesucht\s*$", re.I
)
BOX_ONLY_RE = re.compile(r"\bnur\s+(ovp|leerkarton|originalverpackung|box)|keine\s+karte|ohne\s+grafikkarte|nur\s+verpackung", re.I)
WATERBLOCK_RE = re.compile(r"waterblock|wasserkühlung.*(zubehör|kühlkörper)|kühler\s+für", re.I)
EGPU_RE = re.compile(r"\begpu\b|ai\s*box|thunderbolt", re.I)
PC_KEYWORDS_RE = re.compile(r"\b(gaming\s*-?\s*pc|gaming\s*setup|desktop\s*-?\s*pc|pc\s*\||ryzen \d|intel i[3579]|core i[3579])\b", re.I)


def _first_gpu_match(source: str):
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


def detect_gpu(title: str, slug: str = "") -> str:
    """Classify the GPU being SOLD from the TITLE first (most reliable).

    Descriptions are NOT used for GPU identification: sellers routinely
    mention other cards there ('wie 3080 5060 TI', comparison charts).
    Empty/generic titles fall back to the URL slug, which is seller-written
    but usually model-accurate.
    """
    for source in (title, slug.replace("-", " ")):
        if not source.strip():
            continue
        hit = _first_gpu_match(source)
        if hit:
            return hit[0]
    return "Other"


def detect_vram(title: str, description: str = "") -> tuple:
    """Return (is_16gb, evidence). True/False/None(unknown).

    Title wins over description; '16GB RAM' in a PC title refers to system
    RAM, not VRAM, so that context is skipped.
    """
    for pat in VRAM_16GB_RES:
        m = pat.search(title)
        if m:
            ctx = title[max(0, m.start() - 40): m.end() + 20].lower()
            if "ram" in ctx:
                pass  # system RAM mention — fall through to description check
            else:
                return True, f"title: '{m.group(0)}'"
    m8 = VRAM_8GB_RE.search(title)
    if m8:
        return False, f"title: '{m8.group(0)}'"
    if description:
        for pat in VRAM_16GB_RES:
            m = pat.search(description)
            if m:
                ctx = description[max(0, m.start() - 60): m.end() + 30].lower()
                if "vram" in ctx or "grafik" in ctx or "speicher" in ctx:
                    return True, f"desc: '...{description[max(0, m.start() - 20):m.end() + 20]}...'"
        m8 = VRAM_8GB_RE.search(description)
        if m8 and re.search(r"grafik|vram|karte", description[max(0, m8.start() - 80): m8.end() + 40], re.I):
            return False, f"desc: '{m8.group(0)}'"
    return None, "no explicit 8/16GB marker found"


def detect_model(title: str, description: str = "") -> tuple:
    """Return (model_name, evidence) for known AIB models."""
    text = f"{title} {description[:500]}".lower()
    best = None
    for name in MODEL_SPECS:
        if name in text and (best is None or len(name) > len(best)):
            best = name
    if best:
        return best, f"model keyword '{best}' in title/description"
    return None, ""


def classify_form_factor(title: str, description: str = "") -> dict:
    """Heuristic 2-slot / compact / low-height classification."""
    text = f"{title} \n {description}".lower()
    model, evidence = detect_model(title, description)
    slots = length_class = height_class = None

    if model:
        slots, length_class, height_class = MODEL_SPECS[model]

    kw_hints = []
    if re.search(r"\bitx\b|\bsff\b|low profile|low-profile", text):
        kw_hints.append("itx/sff/low-profile keyword")
    if re.search(r"\b2\s*[.-]?\s*slot|zwei\s*slot|dual[- ]?slot", text):
        kw_hints.append("explicit 2-slot mention")
    if re.search(r"\b3\s*[.-]?\s*slot|drei\s*slot|triple[- ]?fan|3[- ]?lüfter|3 fans", text):
        kw_hints.append("explicit 3-slot/triple-fan mention")
    if re.search(r"\bdual[- ]?fan|2[- ]?lüfter|2 fans|zwei lüfter", text):
        kw_hints.append("dual-fan mention")

    if kw_hints:
        evidence = (evidence + "; " if evidence else "") + ", ".join(kw_hints)
        if any("3-slot" in h or "triple" in h for h in kw_hints):
            slots = slots or 3
        elif any("2-slot" in h or "dual" in h for h in kw_hints):
            slots = slots or 2

    compact = None
    if slots is not None:
        compact = slots <= 2 and height_class != "tall" and length_class in ("compact", "standard")
    return {
        "model": model,
        "slots": slots,
        "length_class": length_class,
        "height_class": height_class,
        "compact_2slot": compact,
        "evidence": evidence,
    }


# --------------------------------------------------------------------------
# Filtering / seller trust heuristics
# --------------------------------------------------------------------------

def classify(l):
    """Return (keep: bool, reason: str) for a GPU-relevant-listing filter."""
    title = l.title
    desc = (l.full_description or "") + " " + (l.description_snippet or "")
    if WTB_TITLE_RE.search(title) or WTB_DESC_RE.search(desc[:300]) or l.is_buy_request:
        return False, "want-to-buy ad"
    if SWAP_RE.search(title):
        return False, "swap ad (Tausch)"
    if BOX_ONLY_RE.search(title) or BOX_ONLY_RE.search(desc[:200]):
        return False, "box/OVP-only, no card"
    if WATERBLOCK_RE.search(title):
        return False, "accessory (waterblock)"
    if l.price is not None and l.price < 50:
        return False, "price < 50€ (not a card sale)"
    if PC_KEYWORDS_RE.search(title) and "grafikkarte" not in title.lower():
        return False, "whole PC listing"
    if l.category_id not in ("225", "228") and "grafik" not in title.lower():
        return False, "not a PC-parts category ad"
    return True, ""


def seller_age_days(active_since):
    if not active_since:
        return None
    try:
        dt = datetime.strptime(active_since, "%d.%m.%Y")
    except ValueError:
        return None
    return (datetime.now() - dt).days


def seller_label(l):
    """Rough legitimacy flag from account age + type."""
    days = seller_age_days(l.active_since)
    commercial = (l.seller_type or "") == "Gewerblicher Nutzer"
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


def form_factor_label(ff: dict, suspect: bool = False) -> str:
    if ff["compact_2slot"]:
        base = "2-SLOT ✓"
    elif ff["slots"] is None:
        base = "?"
    elif ff["slots"] >= 3:
        base = f"{ff['slots']}-slot ✗"
    elif ff["height_class"] == "tall":
        base = "2.5-slot/tall ✗"
    else:
        base = f"{ff['slots']}-slot ~"
    return base + (" ⚠" if suspect else "")


def vrmb_label(v: dict) -> str:
    return {True: "16GB ✓", False: "8GB ✗", None: "? VRAM"}[v[0]]


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def analyze_card(l) -> dict:
    """Apply all GPU domain heuristics to one listing -> flat dict."""
    combined = (l.description_snippet or "") + "\n" + (l.full_description or "")
    vrmb = detect_vram(l.title, combined)
    ff = classify_form_factor(l.title, combined)
    gpu = detect_gpu(l.title, l.slug)
    # cross-check with AIB model keyword when the title was empty/ambiguous
    if gpu == "Other" and ff["model"]:
        m = re.search(r"(4060|5060|4070|5070|3060|9060)", ff["model"])
        if m:
            gpu = "RTX " + m.group(1) + (" Ti" if m.group(1) in ("4060", "5060") else "")
    return {
        "gpu": gpu,
        "vrmb": vrmb,
        "form_factor": ff,
        "price_below_market": bool(
            gpu == "RTX 4060 Ti" and l.price is not None and l.price < 250
        ),
    }


def render_report(groups, other, out_dir: Path, top: int, report_only: bool) -> Path:
    """Write report/report.md from classified groups. Returns the path."""
    md = ["# GPU price report — kleinanzeigen.de",
          f"_generated {datetime.now():%Y-%m-%d %H:%M}_" if not report_only else
          f"_generated {datetime.now():%Y-%m-%d %H:%M} — report only, no charts_", ""]
    for name, rows in groups.items():
        cards = [r["l"] for r in rows]
        prices = [c.price for c in cards if c.price]
        st = price_stats(prices)
        md.append(f"## {name}")
        md.append(f"- genuine listings: **{len(cards)}** (priced: {st.get('n', 0)})")
        if st:
            md.append(f"- price: min **{st['min']:.0f}€** | q1 {st['q1']:.0f}€ | **median {st['median']:.0f}€** | q3 {st['q3']:.0f}€ | max {st['max']:.0f}€")
            md.append(f"- outliers beyond IQR fences: {st['outliers']}")
        md.append("")
        md.append(f"### Top {top} cheapest")
        md.append("| # | Price | Title | VRAM | Form factor | Seller age | Flag | Posted | Location |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(sorted(rows, key=lambda r: (r["l"].price is None, r["l"].price or 0))[:top], 1):
            c = r["l"]
            flag, age = seller_label(c)
            price = f"{c.price:.0f}€{' VB' if c.negotiable else ''}" if c.price else "—"
            md.append(f"| {i} | {price} | {c.title[:60]} | {vrmb_label(r['vrmb'])} | {form_factor_label(r['form_factor'], r['price_below_market'])} | {age} | {flag} | {c.posted} | {c.location} |")
        md.append("")
        md.append("<details><summary>all genuine listings</summary>")
        md.append("")
        md.append("| Price | Title | VRAM | Form | Seller age | Flag | Posted | URL |")
        md.append("|---|---|---|---|---|---|---|---|")
        for r in sorted(rows, key=lambda r: (r["l"].price is None, r["l"].price or 0)):
            c = r["l"]
            flag, age = seller_label(c)
            md.append(f"| {c.price or 0:.0f}€ | {c.title[:55]} | {vrmb_label(r['vrmb'])} | {form_factor_label(r['form_factor'], r['price_below_market'])} | {age} | {flag} | {c.posted[:12]} | {c.url} |")
        md.append("")
        md.append("</details>")
        md.append("")

    if other:
        md.append("## Set aside (other GPU models found in the searches)")
        md.append("")
        for gpu, l in sorted(other, key=lambda x: (x[1].price is None, x[1].price or 0)):
            md.append(f"- [{gpu}] {l.price or 0:.0f}€ — {l.title[:70]} ({l.url})")
        md.append("")

    path = out_dir / "report.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("jsons", nargs="+", help="crawl JSON file(s) from `python -m kleinanzeigen search`")
    ap.add_argument("--out-dir", default="report")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--groups", default=None,
                    help="comma-separated GPU models to include in stats (e.g. 'RTX 4060 Ti,RTX 5060 Ti'); "
                         "default: all detected models. Non-matching listings go to 'set aside'.")
    ap.add_argument("--report-only", action="store_true", help="skip chart/table rendering (no matplotlib needed)")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # merge + dedup by adid
    merged: dict[str, dict] = {}
    for jp in args.jsons:
        data = json.loads(Path(jp).read_text(encoding="utf-8"))
        for it in data["items"]:
            merged.setdefault(it["adid"], it)
    listings = enrich(list(merged.values()))
    print(f"merged unique listings: {len(listings)}")

    # apply domain heuristics + filtering
    groups: dict[str, list] = {}
    other = []
    dropped: dict[str, int] = {}
    want_groups = {g.strip() for g in args.groups.split(",")} if args.groups else None
    for l in listings:
        keep, reason = classify(l)
        if not keep:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        info = analyze_card(l)
        if info["gpu"] == "Other":
            other.append((info["gpu"], l))
            continue
        if args.groups and info["gpu"] not in want_groups:
            other.append((info["gpu"], l))
            continue
        if EGPU_RE.search(l.title):
            other.append((info["gpu"] + " (eGPU/Box)", l))
            continue
        # only genuine 16GB sales belong in the price stats
        if info["vrmb"][0] is False:
            dropped["explicit 8GB"] = dropped.get("explicit 8GB", 0) + 1
            continue
        if info["vrmb"][0] is None and not re.search(r"16\s*gb", l.title + " " + (l.full_description or ""), re.I):
            dropped["16GB not verifiable"] = dropped.get("16GB not verifiable", 0) + 1
            continue
        groups.setdefault(info["gpu"], []).append({"l": l, **info})

    print("dropped:", dropped)
    print("other-GPU listings set aside:", len(other))
    for name, rows in groups.items():
        prices = [r["l"].price for r in rows if r["l"].price]
        st = price_stats(prices)
        print(f"{name}: {len(rows)} genuine 16GB listings | median {st['median']:.0f}€ | IQR {st['q1']:.0f}-{st['q3']:.0f}€ | min {st['min']:.0f}€ max {st['max']:.0f}€")

    report_path = render_report(groups, other, out_dir, args.top, args.report_only)
    print("wrote", report_path)

    if not args.report_only:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt

            all_prices = [r["l"].price for rows in groups.values() for r in rows if r["l"].price]
            lo = int(min(all_prices) // 50 * 50)
            hi = int(max(all_prices) // 50 * 50 + 50)
            bins = list(range(lo, hi + 50, 50))

            fig, axes = plt.subplots(2, 1, figsize=(11.5, 9.5), height_ratios=[3.2, 1],
                                     gridspec_kw={"hspace": 0.18})
            ax = axes[0]
            for name, rows in groups.items():
                prices = [r["l"].price for r in rows if r["l"].price]
                st = price_stats(prices)
                ax.hist(prices, bins=bins, alpha=0.55, edgecolor="white",
                        label=f"{name} 16GB (n={st['n']}, median {st['median']:.0f}€, IQR {st['q1']:.0f}–{st['q3']:.0f}€)")
                ax.axvline(st["median"], linestyle="--", alpha=0.9)
            ax.set_title(f"Price distribution — genuine 16GB GPU listings, kleinanzeigen.de\n"
                         f"(generated {datetime.now():%Y-%m-%d %H:%M}, bare-card sales only)",
                         fontweight="bold")
            ax.set_xlabel("Price (€)")
            ax.set_ylabel("Listings")
            ax.legend(loc="upper right")
            ax.grid(axis="y", alpha=0.3)

            ax2 = axes[1]
            data = [[r["l"].price for r in rows if r["l"].price] for rows in groups.values()]
            bp = ax2.boxplot(data, vert=False, widths=0.55, patch_artist=True,
                             medianprops=dict(color="black"),
                             flierprops=dict(marker="o", markersize=4, alpha=0.5))
            for patch in bp["boxes"]:
                patch.set_alpha(0.6)
            for name, rows in groups.items():
                y = list(groups.keys()).index(name) + 1
                for r in sorted(rows, key=lambda r: r["l"].price)[:5]:
                    if r["l"].price is None:
                        continue
                    ax2.plot(r["l"].price, y, "v", color="black", ms=6)
                    ax2.annotate(f"{r['l'].price:.0f}", (r["l"].price, y + 0.17), ha="center", fontsize=7.5)
            ax2.set_yticks(range(1, len(groups) + 1))
            ax2.set_yticklabels(list(groups.keys()), fontsize=10)
            ax2.set_xlabel("Price (€)")
            ax2.set_title(f"Box plots — ▼ = 5 cheapest genuine 16GB listings each", fontsize=9)
            ax2.grid(axis="x", alpha=0.3)

            fig.tight_layout()
            chart = out_dir / "gpu_price_distribution.png"
            fig.savefig(chart, dpi=130)
            plt.close(fig)
            print("wrote", chart)
        except ImportError as exc:
            print(f"[chart] matplotlib not available, skipped: {exc}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
