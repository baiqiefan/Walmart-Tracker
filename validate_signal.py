"""Check local weather effects in Rhode Island and a documented store closure in Asheville."""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import statsmodels.api as sm

from mr_data import CACHE_DIR, _write_cache, aggregate, query


SNAPSHOT = "226c23cf-e264-5986-af11-54d762bd61fb"
START, END = "2023-11-01", "2026-10-31"
HOLDOUT = pd.Timestamp("2025-11-01")
STATIONS = ["USW00014765", "USC00374266"]  # T. F. Green Airport and Kingston
WEATHER = ["precip_mm", "snow_mm"]


def station_weather():
    """Get NOAA monthly totals in mm. Keep the original records in the local data cache."""
    cache = Path(CACHE_DIR) / f"gsom_{'_'.join(STATIONS)}_{START}_{END}_PRCP_SNOW_metric.parquet"
    cached = cache.is_file()
    if cached:
        raw = pd.read_parquet(cache)
    else:
        response = requests.get(
            "https://www.ncei.noaa.gov/access/services/data/v1",
            params={
                "dataset": "global-summary-of-the-month", "stations": ",".join(STATIONS),
                "dataTypes": "PRCP,SNOW", "startDate": START, "endDate": END,
                "units": "metric", "format": "json", "includeStationLocation": "true",
                "includeAttributes": "true",
            },
            timeout=30,
        )
        response.raise_for_status()
        raw = pd.DataFrame(response.json())
        raw["retrieved_utc"] = pd.Timestamp.now(tz="UTC").isoformat()

    weather = raw.rename(columns={"STATION": "station", "LATITUDE": "station_lat",
                                  "LONGITUDE": "station_lon"}).copy()
    weather["month"] = pd.to_datetime(raw["DATE"], format="%Y-%m")
    if set(weather["station"]) != set(STATIONS) or weather.duplicated(["station", "month"]).any():
        raise ValueError("Expected distinct months from both NOAA reference stations.")
    for element, column in [("PRCP", "precip_mm"), ("SNOW", "snow_mm")]:

        flags = raw[f"{element}_ATTRIBUTES"].str.split(",")
        complete = flags.str[0].isin(["", "0"]) & flags.str[2].eq("")
        amount = pd.to_numeric(raw[element], errors="raise")
        weather[column] = amount.where(complete & amount.ge(0))
    if not cached:
        _write_cache(raw, cache)
    return weather[["station", "month", "station_lat", "station_lon", *WEATHER]]


def join_rhode_island(weather):
    radar = query(
        ["store_id", "date", "lat", "lon", "lot_mapped", "images", "change"],
        [{"column": "state", "operator": "eq", "value": "RI"},
         {"column": "date", "operator": "between", "value": [START, END]}],
        page_size=100, opening_version_id=SNAPSHOT,
    )
    radar = radar.loc[radar["images"].gt(0) & radar["change"].notna()].copy()
    radar["month"] = radar["date"].dt.to_period("M").dt.to_timestamp()
    if radar.duplicated(["store_id", "month"]).any():
        raise ValueError("Expected one usable radar reading per store and month.")

    sites = radar.loc[radar["month"].eq(START), ["store_id", "lat", "lon"]]
    stations = weather.loc[weather["month"].eq(START), ["station", "station_lat", "station_lon"]]
    if sites.empty or len(stations) != len(STATIONS):
        raise ValueError("Missing starting locations for the store-to-station match.")
    pairs = sites.merge(stations, how="cross")
    lat, lon, station_lat, station_lon = np.radians(
        pairs[["lat", "lon", "station_lat", "station_lon"]].astype(float).to_numpy().T
    )
    a = (np.sin((lat - station_lat) / 2) ** 2
         + np.cos(lat) * np.cos(station_lat) * np.sin((lon - station_lon) / 2) ** 2)
    pairs["distance_km"] = 6371 * 2 * np.arcsin(np.sqrt(a.clip(0, 1)))
    nearest = pairs.sort_values("distance_km").drop_duplicates("store_id")
    if not np.isfinite(nearest["distance_km"]).all():
        raise ValueError("Missing coordinates for a store-to-station match.")
    panel = radar.merge(nearest[["store_id", "station", "distance_km"]], on="store_id",
                        validate="many_to_one")
    return panel.merge(weather[["station", "month", *WEATHER]], on=["station", "month"],
                       how="left", validate="many_to_one")


def weather_adjustment(panel):
    """Fit on the first two years. Compare both predictions on identical held-out months."""
    data = panel.dropna(subset=["change", *WEATHER]).copy()
    data["calendar_month"] = data["month"].dt.month
    train = data["month"] < HOLDOUT
    seasonal = data.loc[train].groupby(["store_id", "calendar_month"])[["change", *WEATHER]].mean()
    data = data.join(seasonal.add_suffix("_usual"), on=["store_id", "calendar_month"], validate="many_to_one")

    weather_delta = pd.DataFrame({col: data[col] - data[f"{col}_usual"] for col in WEATHER})
    change_delta = data["change"] - data["change_usual"]
    if np.linalg.matrix_rank(weather_delta.loc[train]) != len(WEATHER):
        raise ValueError("Training months have insufficient independent rain and snow variation.")
    # Each store x calendar month has 2 training years whose departures mirror each other,
    # so cluster the standard errors by that pair (24 clusters, not 48 independent rows).
    pair = data.loc[train, "store_id"] + "_" + data.loc[train, "calendar_month"].astype(str)
    model = sm.OLS(change_delta.loc[train], weather_delta.loc[train]).fit(
        cov_type="cluster", cov_kwds={"groups": pair}
    )
    slopes = model.params.to_numpy()
    print(model.summary())
    snow_ci = model.conf_int().loc["snow_mm"].tolist()
    print(f"Snow slope 95% CI: [{snow_ci[0]:.6f}, {snow_ci[1]:.6f}] dB per mm")
    print(f"Snow slope CI includes zero: {snow_ci[0] <= 0 <= snow_ci[1]}")
    weather_term = weather_delta @ model.params
    data["weather_prediction"] = data["change_usual"] + weather_term
    data["adjusted_change"] = data["change"] - weather_term

    test = data.loc[~train].dropna(subset=["weather_prediction"])
    months = pd.date_range(HOLDOUT, END, freq="MS")
    monthly = test.groupby("month")[["adjusted_change", "change_usual", "weather_prediction"]].mean()
    monthly = monthly.reindex(months)
    store_counts = test.groupby("month")["store_id"].nunique().reindex(months, fill_value=0)

    monthly.loc[store_counts < panel["store_id"].nunique()] = np.nan
    if monthly["adjusted_change"].count() == 0:
        raise ValueError("No holdout months have complete coverage for the starting cohort.")
    # A missing weather total can coexist with a valid observed radar reading.
    radar_by_store = panel.pivot(index="month", columns="store_id", values="change")
    monthly["change"] = radar_by_store.mean(axis=1, skipna=False).reindex(months)
    return monthly, slopes


def closure_alarms():
    """Compare four full pre-Helene months with four full closure months at store 1317."""
    before = pd.period_range("2024-05", "2024-08", freq="M")
    closed = pd.period_range("2024-10", "2025-01", freq="M")
    dates = before.append(closed).to_timestamp().strftime("%Y-%m-%d").tolist()
    result = aggregate(
        ["date", "alarm"], [{"function": "count", "as": "n_rows"}],
        [{"column": "store_id", "operator": "eq", "value": "1317"},
         {"column": "date", "operator": "in", "value": dates},
         {"column": "images", "operator": "gt", "value": 0},
         {"column": "z", "operator": "is_not_null"}],
        limit=24, opening_version_id=SNAPSHOT,
    )
    month = pd.to_datetime(result["date"]).dt.to_period("M")
    if month.duplicated().any() or result["n_rows"].ne(1).any():
        raise ValueError("Store 1317 has multiple rows for an event-study month.")
    flags = result.set_index(month)["alarm"].astype("boolean")
    summary = {}
    for label, window in [("Before Helene", before), ("Store closed", closed)]:
        observed = flags.reindex(window)
        summary[label] = {"expected": len(window), "observed": int(observed.count()),
                          "flagged": int(observed.sum())}
    return pd.DataFrame.from_dict(summary, orient="index")


def main():
    panel = join_rhode_island(station_weather())
    matched = panel.dropna(subset=WEATHER)
    monthly, slopes = weather_adjustment(panel)
    print(f"Weather matches: {len(matched)}/{len(panel)} store-months across {panel['store_id'].nunique()} stores")
    print(f"Station distances: {panel['distance_km'].min():.1f} to {panel['distance_km'].max():.1f} km")
    print(f"Training slopes: {slopes[0] * 10:+.3f} dB per 10 mm precipitation, "
          f"{slopes[1] * 100:+.3f} dB per 100 mm snowfall")
    paired_months = monthly["adjusted_change"].count()
    print(f"Holdout: {paired_months}/{len(monthly)} months with the full cohort and weather")
    for label, prediction in [("Seasonal", "change_usual"), ("Seasonal plus weather", "weather_prediction")]:
        mae = (monthly["change"] - monthly[prediction]).abs().mean()
        print(f"{label} mean absolute error: {mae:.3f} dB")
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.plot(monthly.index, monthly["change"], marker="o", label="Observed")
    ax.plot(monthly.index, monthly["adjusted_change"], marker="s", label="Weather-adjusted")
    ax.axhline(0, color="gray", linewidth=0.8)
    ax.set_title(f"Rhode Island radar change across {panel['store_id'].nunique()} stores")
    ax.set_ylabel("Mean change from store baseline (dB)")
    ax.set_xlabel("Held-out month")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)
    fig.text(0.09, 0.025, f"Both series give each store equal weight. Complete weather covers "
             f"{paired_months} of {len(monthly)} held-out months.", fontsize=9, color="0.3")
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    chart_dir = Path(__file__).resolve().parent / "charts"
    chart_dir.mkdir(exist_ok=True)
    fig.savefig(chart_dir / "ri_weather_adjustment.png", dpi=180)
    plt.close(fig)
    print(closure_alarms().to_string())


if __name__ == "__main__":
    main()
