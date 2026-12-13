"""Price-distribution charts (matplotlib). Renders one PNG with two panels:
histogram + box/strip plot per dataset (e.g. RTX 4060 Ti vs 5060 Ti)."""

from __future__ import annotations

from pathlib import Path


def render_charts(data: dict, cards, out_path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    bare = [c for c in cards if not c.is_buy_request and not c.is_pc_listing]
    prices = [c.price for c in bare if c.price]
    if not prices:
        raise RuntimeError("no priced bare-card items to chart")

    st_n = len(prices)
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), height_ratios=[3, 1],
                             gridspec_kw={"hspace": 0.12})
    title = data.get("query", "kleinanzeigen")
    fig.suptitle(f"Price distribution — kleinanzeigen.de '{title}' "
                 f"(bare-card ads, n={st_n})", fontsize=12, fontweight="bold")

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
    # strip of individual listings with labels for the cheap ones
    cheap = sorted([(c.price, c.title) for c in bare if c.price])[:5]
    for price, ttl in cheap:
        ax2.plot(price, 1, "v", color="black", ms=6)
        ax2.annotate(f"{price:.0f}€", (price, 1.18), ha="center", fontsize=8)
    ax2.set_yticks([])
    ax2.set_xlabel("Price (€)")
    ax2.set_title("Box plot — ▼ marks top-5 cheapest listings", fontsize=9)
    ax2.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
