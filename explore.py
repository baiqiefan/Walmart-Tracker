from mr_data import query, aggregate
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt

df = query(["store_id", "date", "z"],
           [{"column": "state", "operator": "eq", "value": "RI"}],
           check_version=False,
           )

print(df["store_id"].value_counts())

df["month"] = df["date"].dt.to_period("M")
print("Repeated store-months:", df.duplicated(["store_id",
"month"]).sum())

snapshot = "226c23cf-e264-5986-af11-54d762bd61fb"
counts_by_date = aggregate(
    group_by=["date"],
    aggregates=[{"function": "count", "as": "n_rows"}],
    opening_version_id=snapshot,
)

print(counts_by_date.sort_values("date").tail(10))

counts_by_date["month"] = pd.to_datetime(counts_by_date["date"]).dt.to_period("M")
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
    opening_version_id=snapshot,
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
    opening_version_id=snapshot,
)

coverage = counts_by_date.merge(usable, on="date", how="left")
coverage["n_usable"] = coverage["n_usable"].fillna(0).astype(int)

monthly = coverage.groupby("month")[["n_rows", "n_usable"]].sum()
monthly["share_usable"] = monthly["n_usable"] / monthly["n_rows"]
print(monthly.tail())

closed = monthly.reindex(expected_months[:-1])
x = closed.index.to_timestamp()
print("Min share usable (closed months):", closed["share_usable"].min())


fig, ax = plt.subplots(figsize=(10, 4))
ax.plot(x, closed["n_rows"], marker="o", label="Listed rows")
ax.plot(x, closed["n_usable"], marker="o", label="Usable rows (z not null)")
ax.set_ylim(bottom=0)
ax.set_title("Walmart parking lot coverage by month through October 2026")
ax.set_xlabel("Month")
ax.set_ylabel("Number of observations")
ax.legend()
fig.tight_layout()

chart_dir = Path(__file__).resolve().parent / "charts"
chart_dir.mkdir(exist_ok=True)
fig.savefig(chart_dir / "monthly_coverage.png", dpi=180)
plt.close(fig)




