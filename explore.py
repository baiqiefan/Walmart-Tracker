from mr_data import query, aggregate
import pandas as pd

df = query(["store_id", "date", "z"],
           [{"column": "state", "operator": "eq", "value": "RI"}],
           check_version=False,
           )

print(df["store_id"].value_counts())

df["month"] = df["date"].dt.to_period("M")
print("Repeated store-months:", df.duplicated(["store_id",
"month"]).sum())

counts_by_date=aggregate(
    group_by=["date"],
    aggregates=[{"function": "count", "as": "n_rows"}],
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
