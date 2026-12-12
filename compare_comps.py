"""Phase 4 (first look): quarterly same-store parking-lot index vs Walmart U.S. reported comps.

The small sample supports a descriptive comparison only. The monthly radar data
approximate Walmart's 13-week reporting windows using three calendar months.
Reported figures are Walmart U.S. segment, ex-fuel, from Walmart's earnings releases.
"""
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from mr_data import CACHE_DIR
from same_store import CHART_DIR, quarterly_means

# Walmart U.S., % change vs the same 13 weeks a year earlier (ex-fuel); eCom = contribution to comp, bps.
REPORTED = pd.DataFrame(
    [
        # quarter,   comp, transactions, avg_ticket, ecom_bps, source
        # FY2025 Q4 - FY2026 Q3: prior-year columns of the next year's release for that quarter.
        ("FY2025 Q4", 4.6, 2.8, 1.8, 290,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000032/earningsreleasefy26q4.htm"),
        ("FY2026 Q1", 4.5, 1.6, 2.8, 350,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000095/earningsreleasefy27q1.htm"),
        ("FY2026 Q2", 4.6, 1.5, 3.1, 420,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000145/earningsreleasefy27q2.htm"),
        ("FY2026 Q3", 4.5, 1.8, 2.7, 440,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000168/earningsreleasefy27q3.htm"),
        ("FY2026 Q4", 4.6, 2.6, 2.0, 520,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000032/earningsreleasefy26q4.htm"),
        ("FY2027 Q1", 4.1, 3.0, 1.1, 530,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000095/earningsreleasefy27q1.htm"),
        ("FY2027 Q2", 2.6, 1.5, 1.1, 510,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000145/earningsreleasefy27q2.htm"),
        ("FY2027 Q3", 2.9, 1.5, 1.4, 530,
         "https://www.sec.gov/Archives/edgar/data/104169/000010416926000168/earningsreleasefy27q3.htm"),
    ],
    columns=["fiscal_quarter", "comp", "transactions", "avg_ticket", "ecom_bps", "source"],
).set_index("fiscal_quarter")


def read_quarters(path, columns):
    """Use the actual dates in each CSV so all series cover the same three months."""
    monthly = pd.read_csv(path, index_col="month")
    monthly.index = pd.PeriodIndex(monthly.index, freq="M")
    return quarterly_means(monthly[columns])


def quarterly_index():
    """Mean of the three monthly same-store medians in each complete quarter."""
    same_store = read_quarters(Path(CACHE_DIR) / "same_store_yoy.csv", ["same_store"])
    return same_store["same_store"].rename("lot_index")


def main():
    table = REPORTED.drop(columns="source").join(quarterly_index(), how="inner")
    if table.empty:
        raise ValueError("No complete radar quarters overlap the reported figures.")
    # eCommerce sales mostly do not need a parking space, so in-store comp is roughly
    # comp minus the eCom contribution. Rough: store-fulfilled pickup counts as eCom.
    table["comp_ex_ecom"] = table["comp"] - table["ecom_bps"] / 100
    print(table.round(3).to_string())
    # The series have tied ranks and may share trends. Treat correlations as descriptive.
    for col in ["transactions", "comp", "comp_ex_ecom"]:
        rho = table["lot_index"].corr(table[col], method="spearman")
        print(f"Spearman rho, lot index vs {col}: {rho:+.2f} (n = {len(table)})")

    # Weather-adjusted index (weather_panel.py) on the stores that have weather data.
    # Compare it with the raw index on the SAME stores, so only the adjustment differs.
    weather_file = Path(CACHE_DIR) / "weather_adjusted_yoy.csv"
    if weather_file.is_file():
        adj = read_quarters(weather_file, ["raw", "adjusted"])
        both = table[["transactions"]].join(adj, how="inner")
        for col in ["raw", "adjusted"]:
            rho = both[col].corr(both["transactions"], method="spearman")
            print(f"Spearman rho, weather-subset {col} index vs transactions: {rho:+.2f} (n = {len(both)})")

    x = range(len(table))
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    top.bar(x, table["lot_index"], color="tab:blue")
    top.axhline(0, color="grey", linewidth=0.8)
    top.set_ylabel("Lot index (YoY change in z)")
    top.set_title("Same-store parking-lot index vs Walmart U.S. reported growth")
    for col, label in [("transactions", "Transactions"), ("comp", "Comp sales"),
                       ("comp_ex_ecom", "Comp minus eCom contribution (rough)")]:
        bottom.plot(x, table[col], marker="o", label=label)
    bottom.axhline(0, color="grey", linewidth=0.8)
    bottom.set_ylabel("% YoY (ex-fuel)")
    bottom.set_xticks(list(x), table.index)
    bottom.legend(fontsize=8)
    fig.text(0.08, 0.015, f"Descriptive comparison across {len(table)} complete quarters. "
             "Reported figures come from Walmart earnings releases.", fontsize=8, color="0.3")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    CHART_DIR.mkdir(exist_ok=True)
    fig.savefig(CHART_DIR / "index_vs_comps.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
