"""Generic price-distribution chart (matplotlib) for kleinanzeigen listings.

Renders one PNG with two panels: histogram + box plot of the given listings'
prices, with the cheapest N listings marked. Product-agnostic: the caller
decides WHICH listings to pass (any filtering — e.g. "only 16GB GPU cards" —
happens in the caller, not here).
"""

from __future__ import annotations

from pathlib import Path


def render_chart(items, out_path: Path, title: str = "kleinanzeigen", top: int = 5) -> None:
    """Histogram + box plot of ``items`` (objects with ``.price``/``.title``).

    Items without a price are ignored; raises RuntimeError if none are priced.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    priced = [it for it in items if getattr(it, "price", None)]
    if not priced:
        raise RuntimeError("no priced items to chart")
    prices = [it.price for it in priced]

    fig, axes = plt.subplots(2, 1, figsize=(11, 8), height_ratios=[3, 1],
                             gridspec_kw={"hspace": 0.12})
    fig.suptitle(f"Price distribution — kleinanzeigen.de '{title}' (n={len(prices)})",
                 fontsize=12, fontweight="bold")

    ax = axes[0]
    ax.hist(prices, bins=range(int(min(prices) // 50 * 50), int(max(prices) // 50 * 50 + 51), 50),
            color="#4C78A8", edgecolor="white", alpha=0.9)
    ps = sorted(prices)
    n = len(ps)
    med = ps[n // 2] if n % 2 else (ps[n // 2 - 1] + ps[n // 2]) / 2
    mean = sum(ps) / n
    ax.axvline(med, color="crimson", linestyle="--", label=f"median {med:.0f} €")
    ax.axvline(mean, color="orange", linestyle=":", label=f"mean {mean:.0f} €")
    ax.set_xlabel("Price (€)")
    ax.set_ylabel("Listings")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)

    ax2 = axes[1]
    ax2.boxplot([prices], vert=False, widths=0.5, patch_artist=True,
                boxprops=dict(facecolor="#4C78A8", alpha=0.6),
                medianprops=dict(color="crimson"),
                flierprops=dict(marker="o", markerfacecolor="gray", markersize=5))
    # strip of individual listings with labels for the cheapest ones
    cheap = sorted([(it.price, it.title) for it in priced])[:top]
    for price, ttl in cheap:
        ax2.plot(price, 1, "v", color="black", ms=6)
        ax2.annotate(f"{price:.0f}€", (price, 1.18), ha="center", fontsize=8)
    ax2.set_yticks([])
    ax2.set_xlabel("Price (€)")
    ax2.set_title(f"Box plot — ▼ marks top-{top} cheapest listings", fontsize=9)
    ax2.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
