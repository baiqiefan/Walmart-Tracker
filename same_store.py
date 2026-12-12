"""Same-store year-over-year comparison of standardized parking-lot radar readings.

Each store's z measures its departure from baseline in units of its own noise.
Matching stores with a usable z in both months holds the store mix fixed within a pair.
https://mostlyright.md/datasets/walmart-supercenter-parking-lot-fullness-us-since-2023
"""
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from mr_data import CACHE_DIR, FIRST_MONTH, LAST_MONTH, SNAPSHOT, query

# Rows are what count against the allowance, not columns, so pull the columns later
# steps need too: lat/lon/state let the weather scale-up reuse these same pulls.
COLUMNS = ["store_id", "date", "state", "lat", "lon", "lot_mapped", "images", "z", "change"]
N_BOOT = 1000
CHART_DIR = Path(__file__).resolve().parent / "charts"


def load_month(month, *, cache_only=False):
    """Every store for one calendar month: 1 query, ~2.8k rows, cached after the first run."""
    first = month.start_time.strftime("%Y-%m-%d")
    last = month.end_time.strftime("%Y-%m-%d")
    return query(COLUMNS, [{"column": "date", "operator": "between", "value": [first, last]}],
                 opening_version_id=SNAPSHOT, cache_only=cache_only)


def load_panel(months, *, cache_only=False):
    """Stack the months into one store-month table and keep usable rows (z not null)."""
    panel = pd.concat([load_month(m, cache_only=cache_only) for m in months], ignore_index=True)
    panel["month"] = panel["date"].dt.to_period("M")
    if panel[["store_id", "month"]].isna().any().any():
        raise ValueError("Every store observation needs a store ID and month.")
    if panel.duplicated(["store_id", "month"]).any():
        raise ValueError("Expected at most one row per store and month.")
    return panel.loc[panel["z"].notna()]


def matched_pairs(panel, month, base):
    """Stores with usable z in both months, with each store's own change in z."""
    now = panel.loc[panel["month"] == month].dropna(subset=["z"]).set_index("store_id")
    old = panel.loc[panel["month"] == base].dropna(subset=["z"]).set_index("store_id")
    # Inner join = only stores present (with usable z) in BOTH months.
    matched = old[["z", "images"]].join(now[["z", "images", "lot_mapped", "state"]],
                                        how="inner", lsuffix="_base", rsuffix="_now",
                                        validate="one_to_one")
    if matched[["state", "lot_mapped"]].isna().any().any():
        raise ValueError("Every matched store needs a state and lot type.")
    matched["dz"] = matched["z_now"] - matched["z_base"]
    # The fewer-image month limits how precise the pair is; 6+ images pooled.
    matched["min_images"] = matched[["images_base", "images_now"]].min(axis=1).clip(upper=6)
    return now, old, matched


def image_weights(panel, targets):
    """Inverse-variance weight per min_images bucket, from the spread of store changes.

    MAD (median absolute deviation) instead of variance because z has heavy tails.
    Measured on all pairs: only 1-image pairs are clearly noisier, so weights are near 1.
    """
    pairs = pd.concat([matched_pairs(panel, m, m - 12)[2] for m in targets])
    mad = pairs.groupby("min_images")["dz"].agg(lambda x: (x - x.median()).abs().median())
    # Sparse buckets can have zero MAD. Give them neutral weight instead of
    # dividing by zero and assigning zero weight to every other bucket.
    positive = mad.where(mad > 0)
    weights = ((positive.min() / positive) ** 2).fillna(1.0)
    return pd.DataFrame({"pairs": pairs.groupby("min_images").size(), "mad": mad, "weight": weights})


def weighted_median(values, weights):
    """Average the two central values at an exact split, as for an ordinary median."""
    values, weights = np.asarray(values), np.asarray(weights, dtype=float)
    if not np.isfinite(weights).all() or (weights < 0).any() or not (weights > 0).any():
        raise ValueError("Weights must be finite, nonnegative and have a positive total.")
    values, weights = values[weights > 0], weights[weights > 0]
    if (weights == weights[0]).all():
        return np.median(values)
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order])
    half = 0.5 * cumulative[-1]
    middle = np.searchsorted(cumulative, half)
    if cumulative[middle] == half:
        return np.mean(values[order[middle:middle + 2]])
    return values[order[middle]]


def compare(panel, month, base, rng, weights=None):
    """All-store vs same-store change in z from `base` to `month`."""
    now, old, matched = matched_pairs(panel, month, base)
    if matched.empty:
        raise ValueError(f"No stores with usable z in both {base} and {month}.")
    store_change = matched["dz"]

    # Naive bootstrap: resample stores with replacement. Too narrow, because stores in
    # the same state share weather and are not independent. Kept only for comparison.
    draws = rng.choice(store_change.to_numpy(), size=(N_BOOT, len(store_change)))
    naive = np.median(draws, axis=1)

    # Cluster bootstrap: resample whole states with replacement, then take the median.
    groups = [g.to_numpy() for _, g in store_change.groupby(matched["state"])]
    boot = np.empty(N_BOOT)
    for i in range(N_BOOT):
        picks = rng.integers(len(groups), size=len(groups))
        boot[i] = np.median(np.concatenate([groups[j] for j in picks]))

    mapped = matched["lot_mapped"].astype(bool)
    all_store = now["z"].median() - old["z"].median()
    matched_medians = matched["z_now"].median() - matched["z_base"].median()
    result = {
        "month": month,
        "n_base": len(old),
        "n_now": len(now),
        "n_matched": len(matched),
        # Difference of medians over whatever stores are listed each month.
        "all_store": all_store,
        # Same statistic, matched stores only. all_store - this = composition effect.
        "matched_medians": matched_medians,
        "composition": all_store - matched_medians,
        # Median of each store's own change: the same-store number used from here on.
        "same_store": store_change.median(),
        "same_store_lo": np.percentile(boot, 2.5),   # 95% interval, clustered by state
        "same_store_hi": np.percentile(boot, 97.5),
        "naive_lo": np.percentile(naive, 2.5),       # 95% interval, stores independent
        "naive_hi": np.percentile(naive, 97.5),
        "same_store_mapped": store_change[mapped].median(),
        "same_store_circle": store_change[~mapped].median(),
    }
    if weights is not None:
        # Robustness check: down-weight noisier (fewer-image) pairs.
        w = matched["min_images"].map(weights["weight"]).to_numpy()
        result["same_store_weighted"] = weighted_median(store_change.to_numpy(), w)
    return result


def fiscal_quarter(month):
    """Walmart's fiscal year ends Jan 31 and is named for the year it ends in.
    Q1 = Feb-Apr, Q2 = May-Jul, Q3 = Aug-Oct, Q4 = Nov-Jan. Example: Nov 2025 -> FY2026 Q4."""
    fiscal_year = month.year + 1 if month.month >= 2 else month.year
    quarter = (month.month - 2) % 12 // 3 + 1
    return f"FY{fiscal_year} Q{quarter}"


def quarterly_means(monthly):
    """Average only complete fiscal quarters, with one valid value per series per month."""
    if monthly.index.hasnans or not monthly.index.is_unique:
        raise ValueError("Expected distinct, non-missing calendar months.")
    quarters = pd.Index([fiscal_quarter(m) for m in monthly.index], name="fiscal_quarter")
    grouped = monthly.groupby(quarters)
    complete = grouped.count().eq(3).all(axis=1)
    return grouped.mean().loc[complete]


def plot(yoy):
    x = yoy.index.to_timestamp()
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(10, 7), sharex=True)

    top.fill_between(x, yoy["same_store_lo"], yoy["same_store_hi"], alpha=0.25,
                     label="Same-store 95% interval (states resampled)")
    top.plot(x, yoy["same_store"], marker="o", label="Same-store (median store change)")
    top.plot(x, yoy["all_store"], marker="s", linestyle="--", label="All-store (change in median)")
    top.axhline(0, color="grey", linewidth=0.8)
    top.set_ylabel("Year-over-year change in z")
    top.set_title("Walmart parking-lot z, year over year: all-store vs same-store")
    top.legend(fontsize=8)

    bottom.plot(x, yoy["same_store_mapped"], marker="o", label="Mapped lot")
    bottom.plot(x, yoy["same_store_circle"], marker="o", label="300 m circle")
    bottom.axhline(0, color="grey", linewidth=0.8)
    bottom.set_ylabel("Same-store change in z")
    bottom.set_xlabel("Month (compared with the same month a year earlier)")
    bottom.set_title("Same-store change by lot type")
    bottom.legend(fontsize=8)

    fig.tight_layout()
    CHART_DIR.mkdir(exist_ok=True)
    fig.savefig(CHART_DIR / "same_store_yoy.png", dpi=180)
    plt.close(fig)


def main():
    months = pd.period_range(FIRST_MONTH, LAST_MONTH, freq="M")
    panel = load_panel(months)
    rng = np.random.default_rng(0)

    # Every month whose base month (a year earlier) has been pulled.
    targets = [m for m in months if m - 12 >= months[0]]
    weights = image_weights(panel, targets)
    print("Image weights (by fewer-image month of the pair):")
    print(weights.round(3).to_string())
    yoy = pd.DataFrame([compare(panel, m, m - 12, rng, weights) for m in targets]).set_index("month")
    latest = yoy.index[-1]
    print(f"{latest} vs {latest - 12}")
    print(yoy.loc[latest].round(3).to_string())
    print(yoy.round(2).to_string())
    print("Mean |composition effect|:", round(yoy["composition"].abs().mean(), 3), "z units")
    weighting_effect = (yoy["same_store_weighted"] - yoy["same_store"]).abs()
    print(f"Image weighting changes the monthly index by at most {weighting_effect.max():.3f} "
          f"z units (mean {weighting_effect.mean():.3f})")

    # Walmart fiscal quarters: average the three monthly same-store changes.
    # Only complete quarters (all 3 months pulled) are kept.
    yoy["fiscal_quarter"] = [fiscal_quarter(m) for m in yoy.index]
    quarterly = quarterly_means(yoy[["same_store", "all_store"]])
    quarterly["min_matched"] = yoy.groupby("fiscal_quarter")["n_matched"].min()
    print(quarterly.round(3).to_string())

    yoy.to_csv(Path(CACHE_DIR) / "same_store_yoy.csv")  # derived data stays in data/ (not published)
    plot(yoy)


if __name__ == "__main__":
    main()
