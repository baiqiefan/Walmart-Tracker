"""Store 1317 (Asheville, Bleachery Blvd): did the radar see the Hurricane Helene closure?

The store was fully closed Oct 2024 - Jan 2025 and partly reopened Feb 14, 2025.
Compare those months with the same calendar months one year later, when the store was
open, to account for winter seasonality. This is one store: an anecdote.
"""
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from mr_data import LAST_MONTH, SNAPSHOT, query

CLOSED = pd.period_range("2024-10", "2025-01", freq="M")   # fully closed months
OPEN_LATER = CLOSED + 12


def normal_moves(z):
    """Compute changes only between adjacent months outside the Helene event window."""
    months = pd.period_range(z.index.min(), z.index.max(), freq="M")
    normal = z.reindex(months).where((months < "2024-09") | (months > "2025-02"))
    return normal.diff().dropna()


def main():
    # Every month for this one store (~35 rows, 1 query, then cached).
    store = query(
        ["store_id", "date", "images", "z", "change", "alarm"],
        [{"column": "store_id", "operator": "eq", "value": "1317"}],
        opening_version_id=SNAPSHOT,
    )
    store["month"] = store["date"].dt.to_period("M")
    store = store.loc[store["month"] <= LAST_MONTH]
    if store["month"].duplicated().any():
        raise ValueError("Store 1317 has more than one row in a month.")
    store = store.set_index("month").sort_index()

    # 1. The months around the storm.
    print(store.loc["2024-03":"2025-05", ["images", "z", "change", "alarm"]].round(2).to_string())

    # 2. Closed months vs the same calendar months a year later.
    comparison = pd.DataFrame(
        {
            "closed_z": store["z"].reindex(CLOSED).to_numpy(),
            "open_z": store["z"].reindex(OPEN_LATER).to_numpy(),
        },
        index=CLOSED.strftime("%b"),
    )
    comparison["difference"] = comparison["closed_z"] - comparison["open_z"]
    print(comparison.round(2))
    print("Mean difference (closed - open):", round(comparison["difference"].mean(), 2))

    # 3. How much does z normally move? Month-to-month changes outside the storm period.
    print("Typical month-to-month move in z (std of diff):", round(normal_moves(store["z"]).std(), 2))

    # 4. Chart: z over time, closure shaded, alarm months marked.
    store = store.reindex(pd.period_range(store.index.min(), store.index.max(), freq="M"))
    x = store.index.to_timestamp()
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(x, store["z"], marker="o", markersize=4, label="z")
    alarm = store["alarm"].astype("boolean").fillna(False).to_numpy(dtype=bool)
    ax.scatter(x[alarm], store["z"][alarm], color="red", zorder=3, label="alarm = True")
    ax.axvspan(pd.Timestamp("2024-09-27"), pd.Timestamp("2025-02-14"), color="grey",
               alpha=0.2, label="Closed after Helene")
    ax.axhline(0, color="grey", linewidth=0.8)
    ax.set_title("Walmart store 1317 (Asheville, NC): radar z around the Helene closure")
    ax.set_xlabel("Month")
    ax.set_ylabel("Radar z (standard deviations)")
    ax.legend()
    fig.tight_layout()
    chart_dir = Path(__file__).resolve().parent / "charts"
    chart_dir.mkdir(exist_ok=True)
    fig.savefig(chart_dir / "store_1317_closure.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
