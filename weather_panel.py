"""Phase 2 scale-up: does local weather explain store-level year-over-year changes in z?

For every matched store pair (month vs the same month a year earlier) from same_store.py,
use the nearest NOAA station reporting each variable in both months, then fit

    dz = month effect + b1 * d_precip + b2 * d_snow + error

separately for mapped lots and 300 m circles. The month effect absorbs anything common to
all stores that month (national traffic), so b1 and b2 come only from differences in
weather between stores. Fit on Nov 2024-Oct 2025, test on Nov 2025-Oct 2026.
Uses only cached Mostly Right rows (zero queries); NOAA data is cached under data/noaa/.
"""
import hashlib
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import statsmodels.formula.api as smf

from mr_data import CACHE_DIR, FIRST_MONTH, LAST_MONTH, _write_cache
from noaa import GSOM_URL, haversine_km, monthly_total
from same_store import (
    CHART_DIR,
    fiscal_quarter,
    load_panel,
    matched_pairs,
    quarterly_means,
)

NOAA_DIR = Path(CACHE_DIR) / "noaa"
INVENTORY_URL = "https://www.ncei.noaa.gov/pub/data/ghcn/daily/ghcnd-inventory.txt"
START = pd.Period(FIRST_MONTH, "M").start_time.strftime("%Y-%m-%d")
END = pd.Period(LAST_MONTH, "M").end_time.strftime("%Y-%m-%d")
N_CANDIDATES, MAX_KM = 5, 50     # fall back through the 5 nearest stations within 50 km
BATCH = 50                       # stations per NOAA request
TRAIN_END = pd.Period("2025-10", "M")  # train on pairs ending Nov 2024-Oct 2025, test after


def store_locations(panel):
    """One row per store: its most recent location, state and lot type."""
    latest = panel.sort_values("month").groupby("store_id").last()
    return latest[["lat", "lon", "state", "lot_mapped"]]


def candidate_stations():
    """US stations whose PRCP and SNOW records span the study years, possibly with gaps."""
    path = NOAA_DIR / "ghcnd-inventory.txt"
    if not path.is_file():
        NOAA_DIR.mkdir(parents=True, exist_ok=True)
        response = requests.get(INVENTORY_URL, timeout=300)
        response.raise_for_status()
        path.write_bytes(response.content)
    # The six inventory fields are separated by spaces, including negative longitudes.
    inv = pd.read_csv(path, sep=r"\s+", names=["station", "lat", "lon", "element", "first", "last"])
    inv = inv.loc[inv["station"].str.startswith("US") & inv["element"].isin(["PRCP", "SNOW"])
                  & (inv["first"] <= pd.Timestamp(START).year) & (inv["last"] >= pd.Timestamp(END).year)]
    both = inv.groupby(["station", "lat", "lon"])["element"].nunique()
    return both[both == 2].reset_index()[["station", "lat", "lon"]]


def nearest_stations(stores, stations):
    """The N_CANDIDATES nearest stations within MAX_KM of each store, ranked by distance."""
    rows = []
    for start in range(0, len(stores), 200):  # chunks keep the distance matrix small
        chunk = stores.iloc[start:start + 200]
        dist = haversine_km(chunk["lat"].to_numpy()[:, None], chunk["lon"].to_numpy()[:, None],
                            stations["lat"].to_numpy()[None, :], stations["lon"].to_numpy()[None, :])
        order = np.argsort(dist, axis=1)[:, :N_CANDIDATES]
        for i, store_id in enumerate(chunk.index):
            for rank, j in enumerate(order[i]):
                rows.append((store_id, stations["station"].iat[j], dist[i, j], rank))
    near = pd.DataFrame(rows, columns=["store_id", "station", "distance_km", "rank"])
    return near.loc[near["distance_km"] <= MAX_KM]


def fetch_gsom(station_ids):
    """NOAA monthly summaries (mm), one cached file per batch of stations."""
    station_ids = sorted(set(station_ids))
    frames = []
    for start in range(0, len(station_ids), BATCH):
        batch = station_ids[start:start + BATCH]
        key = hashlib.sha1(f"{START}{END}{','.join(batch)}".encode()).hexdigest()[:12]
        path = NOAA_DIR / f"gsom_{key}.parquet"
        if path.is_file():
            frames.append(pd.read_parquet(path))
            continue
        response = requests.get(GSOM_URL, params={
            "dataset": "global-summary-of-the-month", "stations": ",".join(batch),
            "dataTypes": "PRCP,SNOW", "startDate": START, "endDate": END,
            "units": "metric", "format": "json", "includeAttributes": "true",
        }, timeout=120)
        response.raise_for_status()
        raw = pd.DataFrame(response.json())
        if raw.empty:
            continue
        if raw.duplicated(["STATION", "DATE"]).any() or not raw["STATION"].isin(batch).all():
            raise ValueError("Unexpected or duplicate NOAA station records.")
        raw = raw.reindex(columns=["STATION", "DATE", "PRCP", "PRCP_ATTRIBUTES",
                                   "SNOW", "SNOW_ATTRIBUTES"]).astype(str)
        _write_cache(raw, path)
        frames.append(raw)
        print(f"NOAA batch {start // BATCH + 1}/{-(-len(station_ids) // BATCH)}: {raw['STATION'].nunique()} stations")
        time.sleep(0.3)  # stay well under NOAA's request rate limit

    if not frames:
        raise ValueError("No monthly NOAA observations for the candidate stations.")
    raw = pd.concat(frames, ignore_index=True).replace({"None": None, "nan": None})
    weather = pd.DataFrame({"station": raw["STATION"],
                            "month": pd.PeriodIndex(raw["DATE"], freq="M")})
    weather["precip_mm"] = monthly_total(raw, "PRCP")
    weather["snow_mm"] = monthly_total(raw, "SNOW")
    return weather


def store_weather(near, gsom):
    """Choose the nearest station with both years of data, separately for each variable."""
    # Match by calendar month before choosing a station. A twelve-row shift can
    # span more than a year when a station skips a month.
    base = gsom.assign(month=gsom["month"] + 12)
    yearly = gsom.merge(base, on=["station", "month"], suffixes=("", "_base"),
                        validate="one_to_one")
    merged = near.merge(yearly, on="station").sort_values(["store_id", "month", "rank"])
    out = []
    for element in ["precip", "snow"]:
        column = f"{element}_mm"
        totals = [column, f"{column}_base"]
        valid = merged.dropna(subset=totals)
        first = valid.drop_duplicates(["store_id", "month"]).set_index(["store_id", "month"])
        out.append(first[[*totals, "station", "distance_km"]].rename(
            columns={"station": f"{element}_station", "distance_km": f"{element}_km"}))
    return out[0].join(out[1], how="outer")


def weather_pairs(panel, weather):
    """Matched YoY store pairs with the change in precipitation and snowfall."""
    months = set(panel["month"])
    targets = sorted(m for m in months if m - 12 in months)
    if not targets:
        raise ValueError("The radar panel needs at least one year-over-year comparison.")
    frames = []
    for m in targets:
        pairs = matched_pairs(panel, m, m - 12)[2].reset_index()
        pairs["month"] = m
        frames.append(pairs)
    pairs = pd.concat(frames, ignore_index=True)
    pairs = pairs.join(weather, on=["store_id", "month"], validate="one_to_one")
    pairs["d_precip"] = pairs["precip_mm"] - pairs["precip_mm_base"]
    pairs["d_snow"] = pairs["snow_mm"] - pairs["snow_mm_base"]
    pairs["has_weather"] = pairs[["d_precip", "d_snow"]].notna().all(axis=1)
    return pairs


def fit(pairs):
    """Month fixed effects + weather, per lot type, SEs clustered by state."""
    train = pairs.loc[pairs["has_weather"] & (pairs["month"] <= TRAIN_END)].copy()
    # z has heavy tails; cap the outcome at its 1st/99th percentiles so a few extreme
    # stores cannot drive the fit.
    lo, hi = train["dz"].quantile([0.01, 0.99])
    train["dz_capped"] = train["dz"].clip(lo, hi)
    train["month_str"] = train["month"].astype(str)
    models, rows = {}, []
    for mapped, label in [(True, "mapped"), (False, "circle")]:
        data = train.loc[train["lot_mapped"] == mapped]
        if data["state"].isna().any() or data["state"].nunique() < 2:
            raise ValueError(f"Need at least two known state clusters for {label} lots.")
        regression = smf.ols("dz_capped ~ C(month_str) + d_precip + d_snow", data=data)
        if regression.df_resid <= 0 or np.linalg.matrix_rank(regression.exog) < regression.exog.shape[1]:
            raise ValueError(f"Insufficient independent weather variation for {label} lots.")
        model = regression.fit(cov_type="cluster", cov_kwds={"groups": data["state"]})
        models[mapped] = model.params[["d_precip", "d_snow"]]
        ci = model.conf_int().loc[["d_precip", "d_snow"]]
        for term, scale, unit in [("d_precip", 10, "per 10 mm precip"), ("d_snow", 100, "per 100 mm snow")]:
            rows.append({"lot": label, "term": unit, "coef": model.params[term] * scale,
                         "ci_lo": ci.loc[term, 0] * scale, "ci_hi": ci.loc[term, 1] * scale,
                         "p": model.pvalues[term], "n_pairs": int(model.nobs),
                         "n_states": data["state"].nunique()})
    return models, pd.DataFrame(rows)


def adjust(pairs, models):
    """dz minus the fitted weather effect (training slopes, applied to every month)."""
    pairs = pairs.copy()
    slopes = pd.DataFrame(models).T
    precip = pairs["lot_mapped"].map(slopes["d_precip"])
    snow = pairs["lot_mapped"].map(slopes["d_snow"])
    pairs["weather_term"] = precip * pairs["d_precip"] + snow * pairs["d_snow"]
    pairs["dz_adj"] = pairs["dz"] - pairs["weather_term"]
    return pairs


def evaluate(pairs):
    """Test year: does removing weather shrink each store's deviation from that month's median?"""
    test = pairs.loc[pairs["has_weather"] & (pairs["month"] > TRAIN_END)]
    rows = []
    for mapped, label in [(True, "mapped"), (False, "circle")]:
        part = test.loc[test["lot_mapped"] == mapped]
        dev = {}
        for col in ["dz", "dz_adj"]:
            dev[col] = (part[col] - part.groupby("month")[col].transform("median")).abs()
        rows.append({"lot": label, "test_pairs": len(part),
                     "mean_abs_dev_raw": dev["dz"].mean(), "mean_abs_dev_adjusted": dev["dz_adj"].mean(),
                     "share_improved": (dev["dz_adj"] < dev["dz"]).mean()})
    return pd.DataFrame(rows)


def index(pairs):
    """Monthly same-store median, raw vs weather-adjusted, on stores with weather data."""
    with_weather = pairs.loc[pairs["has_weather"]]
    monthly = with_weather.groupby("month").agg(n=("dz", "size"), raw=("dz", "median"),
                                                adjusted=("dz_adj", "median"))
    months = pd.period_range(pairs["month"].min(), pairs["month"].max(), freq="M", name="month")
    monthly = monthly.reindex(months)
    monthly["n"] = monthly["n"].fillna(0).astype(int)
    monthly["fiscal_quarter"] = [fiscal_quarter(m) for m in monthly.index]
    quarterly = quarterly_means(monthly[["raw", "adjusted"]])
    return monthly, quarterly


def plot(monthly):
    x = monthly.index.to_timestamp()
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(x, monthly["raw"], marker="o", label="Same-store (raw)")
    ax.plot(x, monthly["adjusted"], marker="s", linestyle="--", label="Same-store, weather-adjusted")
    split = TRAIN_END.start_time + (TRAIN_END.end_time - TRAIN_END.start_time) / 2
    ax.axvline(split, color="grey", linestyle=":", linewidth=1)
    ax.text(split, 0.98, "  test year →", transform=ax.get_xaxis_transform(), va="top", fontsize=8)
    ax.axhline(0, color="grey", linewidth=0.8)
    ax.set_title("Same-store change in z for stores with paired weather observations")
    ax.set_ylabel("Median store change in z")
    ax.set_xlabel("Month (vs the same month a year earlier)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    CHART_DIR.mkdir(exist_ok=True)
    fig.savefig(CHART_DIR / "weather_adjusted_index.png", dpi=180)
    plt.close(fig)


def main():
    panel = load_panel(pd.period_range(FIRST_MONTH, LAST_MONTH, freq="M"), cache_only=True)
    stores = store_locations(panel)
    near = nearest_stations(stores, candidate_stations())
    print(f"Stores with a station within {MAX_KM} km: {near['store_id'].nunique()} of {len(stores)}; "
          f"{near['station'].nunique()} candidate stations")

    weather = store_weather(near, fetch_gsom(near["station"]))
    pairs = weather_pairs(panel, weather)
    print("Same-station YoY pairs with precipitation:", pairs["d_precip"].count(),
          "| with snow:", pairs["d_snow"].count())
    print("Distance to the station used (km), median / 95th percentile:",
          f"precip {pairs['precip_km'].median():.1f} / {pairs['precip_km'].quantile(0.95):.1f},",
          f"snow {pairs['snow_km'].median():.1f} / {pairs['snow_km'].quantile(0.95):.1f}")
    print(f"YoY pairs with weather: {pairs['has_weather'].sum()} of {len(pairs)} "
          f"({pairs['has_weather'].mean():.1%})")

    models, coefs = fit(pairs)
    print(coefs.round(4).to_string(index=False))
    pairs = adjust(pairs, models)
    print(evaluate(pairs).round(3).to_string(index=False))

    monthly, quarterly = index(pairs)
    print(monthly.round(3).to_string())
    print(quarterly.round(3).to_string())
    monthly.to_csv(Path(CACHE_DIR) / "weather_adjusted_yoy.csv")
    plot(monthly)


if __name__ == "__main__":
    main()
