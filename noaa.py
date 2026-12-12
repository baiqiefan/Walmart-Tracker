"""Station distances and NOAA monthly totals shared by both weather analyses."""

import numpy as np
import pandas as pd

GSOM_URL = "https://www.ncei.noaa.gov/access/services/data/v1"


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def monthly_total(raw, element):
    """Keep nonnegative totals with complete coverage and a clear quality flag."""
    # GSOM attributes are days missing, measurement flag, quality flag, source.
    # https://www.ncei.noaa.gov/pub/data/cdo/documentation/GSOM_documentation.pdf
    attributes = f"{element}_ATTRIBUTES"
    if element not in raw or attributes not in raw:
        return pd.Series(np.nan, index=raw.index)
    flags = raw[attributes].astype("string").str.split(",")
    complete = flags.str.len().eq(4) & flags.str[0].isin(["", "0"]) & flags.str[2].eq("")
    amount = pd.to_numeric(raw[element], errors="coerce")
    return amount.where(complete & amount.ge(0) & np.isfinite(amount))
