import os, json, hashlib, time, glob
from tempfile import NamedTemporaryFile
from datetime import date
import requests
import pandas as pd
from dotenv import load_dotenv

load_dotenv()
TABLE_ID = "c9814ce8-03ce-4ff8-8ec6-fce624b89dca"
URL = f"https://mostlyright.md/api/v2/public/tables/{TABLE_ID}/query"
CACHE_DIR = "data"
MAX_PAGES = 20  # safety net: 20 x 10,000 rows is more than the whole table


def _post(body):
    """One API call: retries on 429, clear error on 402, returns the JSON."""
    headers = {"x-api-key": os.environ["MOSTLYRIGHT_USE_KEY"]}

    # retry the SAME request on 429 (up to 5 tries)
    for attempt in range(5):
        resp = requests.post(URL, json=body, headers=headers, timeout=60)
        if resp.status_code != 429:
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
    os.makedirs(CACHE_DIR, exist_ok=True)
    with NamedTemporaryFile(dir=CACHE_DIR, delete=False) as temp:
        temp_path = temp.name
    try:
        df.to_parquet(temp_path, index=False)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def query(columns, filters=None, page_size=10_000, check_version=True, *,
          opening_version_id=None):
    """Read matching rows. An explicit version takes priority over check_version."""
    body = {"columns": columns, "filters": filters or [], "limit": page_size}

    # The version is already in the filename. Keep the hash compatible with older caches.
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]

    cache_version = opening_version_id
    if cache_version is None and check_version:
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

    page_body = body.copy()
    if opening_version_id is not None:
        page_body["opening_version_id"] = opening_version_id

    rows = []
    for page in range(MAX_PAGES):
        data = _post(page_body)
        version = data["table"]["version_id"]
        if opening_version_id is not None and version != opening_version_id:
            raise ValueError(f"Requested table version {opening_version_id}, got {version}.")
        rows.extend(data["rows"])
        cols = [c["name"] for c in data["columns"]]
        cursor = data["next_cursor"]
        print(f"page {page + 1}: {len(data['rows'])} rows")
        if cursor is None:
            break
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
    execution = data.get("execution", {})
    if execution.get("truncated") or data.get("truncated"):
        raise ValueError("The API returned only some groups. Increase the limit.")

    print(execution)
    
    df = pd.DataFrame(data["rows"], columns=[c["name"] for c in data["columns"]])
    if df.empty:
        print("warning: 0 groups returned. not caching (check your filters)")
        return df
    
    if opening_version_id:
        if data["table"]["version_id"] != opening_version_id:
            raise ValueError("Aggregate response has an unexpected table version.")
        _write_cache(df, path)
    return df


if __name__ == "__main__":
    df = query(["store_id", "date", "z"],
               [{"column": "state", "operator": "eq", "value": "RI"}])
    print(df.shape)
    print(df.head())
