import glob
import hashlib
import json
import os
import time
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()
TABLE_ID = "c9814ce8-03ce-4ff8-8ec6-fce624b89dca"
SNAPSHOT = "226c23cf-e264-5986-af11-54d762bd61fb"
# November 2026 is incomplete in this snapshot.
FIRST_MONTH, LAST_MONTH = "2023-11", "2026-10"
URL = f"https://mostlyright.md/api/v2/public/tables/{TABLE_ID}/query"
# Launching a script from another directory must still find the same paid downloads.
CACHE_DIR = Path(__file__).resolve().parent / "data"
MAX_PAGES = 20  # safety net: 20 x 10,000 rows is more than the whole table


def _post(body):
    """One API call: retries on 429, clear error on 402, returns the JSON."""
    headers = {"x-api-key": os.environ["MOSTLYRIGHT_USE_KEY"]}

    # retry the SAME request on 429 (up to 5 tries)
    for attempt in range(5):
        resp = requests.post(URL, json=body, headers=headers, timeout=60)
        if resp.status_code != 429 or attempt == 4:
            break
        wait = int(resp.headers.get("Retry-After", 10))
        print(f"rate limited, waiting {wait}s...")
        time.sleep(wait)

    if resp.status_code == 402:
        raise RuntimeError(f"Allowance used up: {resp.json().get('upgrade_url')}")
    resp.raise_for_status()
    return resp.json()


def current_version():
    """Ask the API which table version is live. Costs 1 query + 1 row."""
    data = _post({"columns": ["store_id"], "limit": 1})
    return data["table"]["version_id"]


def _write_cache(df, path):
    directory = Path(path).parent
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp_path = temp.name
    try:
        df.to_parquet(temp_path, index=False)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def query(columns, filters=None, page_size=10_000, check_version=True, *,
          opening_version_id=None, cache_only=False):
    """Read matching rows. cache_only forbids both version lookups and live downloads."""
    if not 1 <= page_size <= 10_000:
        raise ValueError("page_size must be between 1 and 10,000 rows")
    body = {"columns": columns, "filters": filters or [], "limit": page_size}

    # The version is already in the filename. Keep the hash compatible with older caches.
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]

    cache_version = opening_version_id
    if cache_version is None and check_version and not cache_only:
        cache_version = current_version()
    if cache_version is not None:
        path = os.path.join(CACHE_DIR, f"{key}_{cache_version[:8]}.parquet")
        if os.path.isfile(path):
            cached = pd.read_parquet(path)
            # The filename has only eight characters of the version ID.
            if not cached.empty and cached["version_id"].isin([cache_version]).all():
                print(f"cache hit (version {cache_version[:8]}): {path}")
                return cached
    else:
        matches = sorted(glob.glob(os.path.join(CACHE_DIR, f"{key}_*.parquet")),
                         key=os.path.getmtime)
        if matches:
            print(f"cache hit (version not checked): {matches[-1]}")
            return pd.read_parquet(matches[-1])

    if cache_only:
        raise FileNotFoundError(f"No matching cached rows for {key} (version {cache_version}).")

    page_body = body.copy()
    if opening_version_id is not None:
        page_body["opening_version_id"] = opening_version_id

    rows = []
    expected_version = opening_version_id
    seen_cursors = set()
    for page in range(MAX_PAGES):
        data = _post(page_body)
        version = data["table"]["version_id"]
        if expected_version is None:
            expected_version = version
        if version != expected_version:
            raise ValueError(f"Expected table version {expected_version}, got {version}.")
        rows.extend(data["rows"])
        cols = [c["name"] for c in data["columns"]]
        cursor = data["next_cursor"]
        print(f"page {page + 1}: {len(data['rows'])} rows")
        if cursor is None:
            break
        if cursor in seen_cursors:
            raise RuntimeError("The API repeated a cursor. Stopped before requesting duplicate pages.")
        seen_cursors.add(cursor)
        # The cursor carries the version selected on the first page.
        page_body = {**body, "cursor": cursor}
    else:
        raise RuntimeError(f"Stopped after {MAX_PAGES} pages without reaching the end")

    df = pd.DataFrame(rows, columns=cols)  # columns= keeps names even with 0 rows
    if df.empty:
        print("warning: 0 rows returned, not caching (check your filters)")
        return df
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
    df["version_id"] = version
    df["fetched_at"] = pd.Timestamp(date.today())

    path = os.path.join(CACHE_DIR, f"{key}_{version[:8]}.parquet")
    _write_cache(df, path)
    return df


def aggregate(group_by, aggregates, filters=None, *, limit=100, order_by=None,
              opening_version_id=None):
    if not 1 <= limit <= 10_000:
        raise ValueError("limit must be between 1 and 10,000 groups")
    body = {
        "columns": group_by,
        "group_by": group_by,
        "aggregates": aggregates,
        "filters": filters or [],
        "limit": limit,
    }
    if order_by:
        body["order_by"] = order_by
    if opening_version_id:
        body["opening_version_id"] = opening_version_id
        key = hashlib.sha256(json.dumps([TABLE_ID, body], sort_keys=True).encode()).hexdigest()
        path = os.path.join(CACHE_DIR, f"aggregate_{key}.parquet")
        if os.path.isfile(path):
            print(f"aggregate cache hit ({opening_version_id[:8]})")
            return pd.read_parquet(path)
    data = _post(body)
    if opening_version_id and data["table"]["version_id"] != opening_version_id:
        raise ValueError("Aggregate response has an unexpected table version.")
    execution = data.get("execution", {})
    if execution.get("truncated") or data.get("truncated") or data.get("next_cursor"):
        raise ValueError("The API returned only some groups. Increase the limit.")

    print(execution)

    df = pd.DataFrame(data["rows"], columns=[c["name"] for c in data["columns"]])
    if df.empty:
        print("warning: 0 groups returned. not caching (check your filters)")
        return df

    if opening_version_id:
        _write_cache(df, path)
    return df


if __name__ == "__main__":
    df = query(["store_id", "date", "z"],
               [{"column": "state", "operator": "eq", "value": "RI"}],
               opening_version_id=SNAPSHOT)
    print(df.shape)
    print(df.head())
