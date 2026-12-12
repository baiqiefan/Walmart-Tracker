from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from mr_data import SNAPSHOT, aggregate, query


def main():
    df = query(
        ["store_id", "date", "z"],
        [{"column": "state", "operator": "eq", "value": "RI"}],
        opening_version_id=SNAPSHOT,
    )

    print(df["store_id"].value_counts())

    df["month"] = df["date"].dt.to_period("M")
    print("Repeated store-months:", df.duplicated(["store_id", "month"]).sum())

    # Reuse the cached date summary for coverage and image availability.
    # Keep all four aggregates: the cache key is the full request body, so dropping
    # the unused mean_z/mean_baseline would trigger a new query.
    images_by_date = aggregate(
        group_by=["date"],
        aggregates=[
            {"function": "count", "as": "rows"},
            {"function": "avg", "column": "images", "as": "mean_images"},
            {"function": "avg", "column": "z", "as": "mean_z"},
            {"function": "avg", "column": "baseline", "as": "mean_baseline"},
        ],
        opening_version_id=SNAPSHOT,
    )
    images_by_date["month"] = pd.to_datetime(images_by_date["date"]).dt.to_period("M")
    counts_by_date = images_by_date[["date", "rows", "month"]].rename(columns={"rows": "n_rows"})
    print(counts_by_date.sort_values("date").tail(10))

    monthly_counts = counts_by_date.groupby("month")["n_rows"].sum()
    print(monthly_counts.tail())

    expected_months = pd.period_range("2023-11", "2026-11", freq="M")
    missing_months = expected_months.difference(monthly_counts.index)

    print("Expected months:", len(expected_months))
    print("Observed months:", len(monthly_counts))
    print("Missing months:", missing_months.astype(str).tolist())

    november_stores = aggregate(
        group_by=["store_id"],
        aggregates=[
            {"function": "count", "as": "n_rows"},
            {"function": "min", "column": "date", "as": "first_date"},
            {"function": "max", "column": "date", "as": "last_date"},
        ],
        filters=[{"column": "date", "operator": "between",
                  "value": ["2026-11-01", "2026-11-30"]}],
        order_by=[{"column": "n_rows", "direction": "desc"}],
        limit=10_000,
        opening_version_id=SNAPSHOT,
    )
    if november_stores["store_id"].isna().any():
        raise ValueError("Missing store IDs in November. Check them before counting stores.")
    if november_stores["n_rows"].sum() != monthly_counts.loc["2026-11"]:
        raise ValueError("November store counts do not reconcile with the date totals.")
    print("November unique stores:", len(november_stores))
    print("Stores with repeated rows:", november_stores["n_rows"].gt(1).sum())
    print("Stores on multiple dates:", november_stores["first_date"].ne(november_stores["last_date"]).sum())
    print("Extra rows beyond one per store:", (november_stores["n_rows"] - 1).sum())

    usable = aggregate(
        group_by=["date"],
        aggregates=[{"function": "count", "as": "n_usable"}],
        filters=[{"column": "z", "operator": "is_not_null"}],
        opening_version_id=SNAPSHOT,
    )

    coverage = counts_by_date.merge(usable, on="date", how="left", validate="one_to_one")
    coverage["n_usable"] = coverage["n_usable"].fillna(0).astype(int)
    if coverage["n_usable"].gt(coverage["n_rows"]).any():
        raise ValueError("Usable observations exceed the number of listed rows.")

    monthly = coverage.groupby("month")[["n_rows", "n_usable"]].sum()
    monthly["share_usable"] = monthly["n_usable"] / monthly["n_rows"]
    print(monthly.tail())

    closed = monthly.reindex(expected_months[:-1])
    print("Min share usable (closed months):", closed["share_usable"].min())
    x = closed.index.to_timestamp()

    fig, ax = plt.subplots(figsize=(10, 4))
    if closed["n_rows"].equals(closed["n_usable"]):
        ax.plot(x, closed["n_rows"], marker="o", label="Listed rows, all with usable z")
    else:
        ax.plot(x, closed["n_rows"], marker="o", label="Listed rows")
        ax.plot(x, closed["n_usable"], marker="s", linestyle="--", label="Usable rows")
    ax.set_ylim(0, 1.1 * closed["n_rows"].max())
    ax.set_title("Walmart lot coverage through Oct 2026")
    ax.set_xlabel("Month")
    ax.set_ylabel("Number of observations")
    ax.legend()
    fig.tight_layout()

    chart_dir = Path(__file__).resolve().parent / "charts"
    chart_dir.mkdir(exist_ok=True)
    fig.savefig(chart_dir / "monthly_coverage.png", dpi=180)
    plt.close(fig)

    # A single reporting date supplies each closed month's mean on this snapshot.
    closed_images = images_by_date.loc[
        images_by_date["month"] < expected_months[-1], ["month", "date", "rows", "mean_images"]
    ].set_index("month").sort_index()
    if not closed_images.index.equals(expected_months[:-1]):
        raise ValueError("Expected one image summary for each closed month.")

    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(closed_images.index.to_timestamp(), closed_images["mean_images"], marker="o", markersize=4)
    ax.set_title("Walmart parking lot image availability, Nov 2023 to Oct 2026")
    ax.set_xlabel("Month")
    ax.set_ylabel("Mean radar images per store observation")
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(chart_dir / "images_per_month.png", dpi=180)
    plt.close(fig)

    # Lot type in one closed month: one row per store.
    lot_types = aggregate(
        group_by=["lot_mapped"],
        aggregates=[
            {"function": "count", "as": "n_stores"},
            {"function": "avg", "column": "z", "as": "mean_z"},
            {"function": "avg", "column": "images", "as": "mean_images"},
        ],
        filters=[{"column": "date", "operator": "eq", "value": "2026-10-01"}],
        opening_version_id=SNAPSHOT,
    )
    print(lot_types)

    lot_by_date = aggregate(
        group_by=["date", "lot_mapped"],
        aggregates=[
            {"function": "count", "as": "n_stores"},
            {"function": "avg", "column": "z", "as": "mean_z"},
        ],
        limit=200,
        opening_version_id=SNAPSHOT,
    )

    lot_by_date["date"] = pd.to_datetime(lot_by_date["date"])
    lot_by_date = lot_by_date[lot_by_date["date"] < pd.Timestamp("2026-11-01")]

    stores_per_month = lot_by_date.groupby(lot_by_date["date"].dt.to_period("M"))["n_stores"].sum()
    if not stores_per_month.equals(closed["n_rows"]):
        raise ValueError("Lot-type counts do not reconcile with monthly totals.")

    z_wide = lot_by_date.pivot(index="date", columns="lot_mapped", values="mean_z")
    z_wide["gap"] = z_wide[False] - z_wide[True]
    print(z_wide["gap"].describe())

    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(z_wide.index, z_wide[False], marker="o", label="300 m circle")
    ax.plot(z_wide.index, z_wide[True], marker="o", label="Mapped lot")
    ax.axhline(0, color="grey", linewidth=0.8)
    ax.set_title("Mean z by lot type, Nov 2023 to Oct 2026")
    ax.set_xlabel("Month")
    ax.set_ylabel("Mean radar z (standard deviations)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(chart_dir / "z_by_lot_type.png", dpi=180)
    plt.close(fig)

    # Distribution of z: raw rows for one winter and one summer month (~5.5k rows).
    months = {"Jan 2026": "2026-01-01", "Jul 2026": "2026-07-01"}
    z_rows = pd.concat(
        [
            query(
                ["store_id", "date", "z", "lot_mapped", "images"],
                [{"column": "date", "operator": "eq", "value": day}],
                opening_version_id=SNAPSHOT,
            ).assign(month=label)
            for label, day in months.items()
        ],
        ignore_index=True,
    )

    print(z_rows.groupby("month")["z"].describe(percentiles=[0.01, 0.25, 0.5, 0.75, 0.99]).round(2))
    print("Skew:", z_rows.groupby("month")["z"].skew().round(2).to_dict())
    print("Share |z| > 3:", z_rows["z"].abs().gt(3).groupby(z_rows["month"]).mean().round(3).to_dict())

    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    bins = np.linspace(-4, 4, 81)
    for ax, (mapped, label) in zip(axes, [(True, "Mapped lot"), (False, "300 m circle")]):
        for month, grp in z_rows[z_rows["lot_mapped"] == mapped].groupby("month"):
            ax.hist(grp["z"].clip(-4, 4), bins=bins, alpha=0.5, label=month)
        ax.axvline(0, color="grey", linewidth=0.8)
        ax.set_title(label)
        ax.set_xlabel("Radar z (standard deviations, clipped to ±4)")
    axes[0].set_ylabel("Stores")
    axes[0].legend()
    fig.suptitle("Distribution of z, winter vs summer")
    fig.tight_layout()
    fig.savefig(chart_dir / "z_distribution.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
