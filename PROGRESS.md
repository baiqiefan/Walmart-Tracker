# Walmart Parking-Lot Nowcast — Progress

Legend: `[ ]` todo · `[~]` in progress · `[x]` done

## Step 0 — API setup
- [x] 0.1 Concepts: API, API key, HTTP headers, MCP
- [x] 0.2 Connect Mostly Right MCP in Claude Code; get schema, sample rows, access info
- [x] 0.3 Find the Python query route (capabilities, openapi.json, MCP tool docs); note anything undocumented
- [x] 0.4 Safe key handling (.env, python-dotenv, .gitignore)
- [x] 0.5 Data-access module (filters, errors, pagination, Parquet cache stamped with query date) — verified 2026-11-21: RI = 77 rows, 2nd run cache hit
  - Cache file = `data/<query hash>_<version[:8]>.parquet`; `check_version=False` skips the 1-query version check (offline)
  - Deps: requests, pandas, pyarrow, python-dotenv

## Phase 1 — Explore
- [x] Coverage and missing months
  - [x] Rhode Island cache (`226c23cf`): 77 rows across 5 stores, 0 repeated store-months. Two stores have 37 observed months each and three have one each.
  - [x] Nationwide count by exact date: 38 groups returned, untruncated. November 2026 had 2,793 rows on Nov 1 and 717 on Nov 21.
  - [x] Combined exact-date counts by calendar month; verified November 2026 totals 3,510 observations.
  - [x] Nationwide series covers all 37 expected months from November 2023 through November 2026.
  - [x] November 2026 nationwide audit on version `226c23cf`: 3,510 rows, 3,510 distinct store IDs, zero repeated stores and zero overlap between the two dates. Month-end completeness is unverified.
  - [x] Saved `charts/monthly_coverage.png` (listed vs usable) through October 2026. Min share usable over closed months = 1.0: z is never null for a listed store-month; only the 717 Nov 21 listings lack z. Exclude November from closed-month comparisons and signal estimates for this snapshot.
  - [x] On snapshot `226c23cf`, grouping the full history by store ID and taking the minimum date returned 3,559 stores. All 717 rows on Nov 21 were stores first seen that day. Across those rows the mean image count was 0 and the mean baseline and z were null. Distinguish listed stores from stores with a usable signal.
  - [ ] Compare the all-available-store signal with a matched same-store signal. For each year-over-year comparison, require usable observations in both months and report the number of matched stores. Use only information available at the forecast date.
  - [ ] Explain the coverage changes. April to July 2024 fell from 2,639 to 2,376 rows. February to April 2025 rose from 2,645 to 2,829 while mean images per returned row rose from 2.84 to 3.74. Missing stores are absent from these means. Sentinel-1C data access opened March 26, 2025 according to [ESA](https://lps25.esa.int/lps25-presentations/presentations/1297/_1297.pdf). Check source acquisition records to establish attribution.
  - [x] Cache complete, version-pinned aggregates under `data/` by table and full request body. With the Rhode Island and aggregate caches populated, rerunning `explore.py` uses zero API queries.
- [x] lot_mapped vs 300 m circle stores, Chart correlates
  - Oct 2026: 1,855 mapped vs 960 circle stores (sum = 2,815 ✓). Mapped lots get slightly more images (3.1 vs 2.8).
  - Gap (circle − mapped mean z) flips with season: −0.3 to −0.8 in Dec–Feb (mapped lots much brighter in winter, likely wet/snowy asphalt), +0.1 to +0.5 in Apr–Oct. 36-month mean ≈ 0. Summer gap widening (2024 ~+0.15, 2026 ~+0.4), unexplained, could be composition. Chart: `charts/z_by_lot_type.png`.
  - Implications: compare same month across years; weather-adjust per lot type; same-store panel for composition.
- [x] Distribution of z (Jan 2026 vs Jul 2026, ~5.6k raw rows; chart `charts/z_distribution.png`)
  - Median 0.45 (Jan) vs -0.33 (Jul); IQR ~1.9 but std ~2.0 and range -27 to +22: heavy tails, ~8-9% of stores have |z| > 3 each month.
  - Tails are not explained by image count (share |z| > 3 is 6-12% at every image count).
  - Winter shift is mostly in mapped lots; circle-store distribution barely moves between Jan and Jul.
  - Use median or trimmed mean for the chain index (Phase 3), not the plain mean.
  - NOTE: these raw rows came from new snapshot `78be526f-d089-50bc-af75-d8f5c8092768` (query() is not version-pinned); aggregates are still pinned to `226c23cf`. Jul 2026 count (2,810) matches the old snapshot.
- [ ] Images per month over time

## Phase 2 — Validate the signal
- [ ] Join NOAA monthly precipitation/snow by location
- [ ] Weather effect on `change`; weather-adjusted series
- [ ] Does `alarm` catch known events (hurricanes, closures)?

## Phase 3 — Chain-wide index
- [ ] Robust aggregation (median z, image weighting)
- [ ] Same month across years
- [ ] Map to Walmart fiscal quarters

## Phase 4 — Nowcast
- [ ] Index vs reported Walmart US comp sales
- [ ] Small-sample inference, CIs, avoiding overfitting

## Phase 5 — State panel
- [ ] State × month aggregation
- [ ] Fixed-effects regression vs BLS LAUS unemployment and gas prices

## Phase 6 — Stretch: event study
- [ ] WMT returns around earnings vs index
- [ ] Look-ahead bias; why the test may be inconclusive

## Phase 7 — Write-up
- [ ] README with charts, methods, limits (code and charts only, no raw data)

## Notes / open questions
- Table ID `c9814ce8-03ce-4ff8-8ec6-fce624b89dca`. Original snapshot `f5fa7a16-6d5f-599d-8ea8-2f9086339a2a` (released 2026-11-19) had 100,578 rows. Licence unstated.
- The table refreshed to `226c23cf-e264-5986-af11-54d762bd61fb`, observed by 2026-11-22. The nationwide coverage chart and November audit explicitly request this immutable version. The original row total belongs to the earlier version.
- Grouped requests use one query plus the returned group rows under the published free-tier rule. The verified coverage run returned 38 date groups and 3,510 November store groups. Execution statistics report performance and result size. Account usage is the source for actual balance.
- MCP connects anonymously: schema + sample (first 500 rows) only. No filter/sort without a key.
- Key: self-serve `mr_use_...` at https://mostlyright.md/dashboard/settings/access (shown once). Store as `MOSTLYRIGHT_USE_KEY`.
- REST (verified in OpenAPI spec https://mostlyright.md/api/v2/public/openapi.json): `POST https://mostlyright.md/api/v2/public/tables/{tableId}/query`, header `x-api-key: mr_use_...`. Full Parquet: `GET .../current` (avoid — access rule).
  - `api.mostlyright.md/*` just 308-redirects to `mostlyright.md/*` — use mostlyright.md directly.
  - Body: `columns` (required), `filters` (≤8, ANDed), `order_by` (≤2), `limit` (≤10,000), `cursor`, `group_by`/`aggregates`.
  - Paging: send back `next_cursor` as `cursor` with same columns/filters/order_by until null. Cursor pins the table version.
  - Limits: 60 queries/min, 5,000/day per key. Errors: 400, 401, 402 (allowance spent), 404, 413, 429, 503, 504.
  - UNDOCUMENTED in spec, observed 2026-11-20: 200 response keys = schema_version, query_id, table, columns, next_cursor, rows, execution, citation. `rows` = list of dicts (typed: z is float, date is ISO string). `columns` = [{name, type}]. `table` has version_id + content_digest (save these with the cache).
- Free tier: 100k rows + 1,000 queries per UTC month. Table is ~100k rows, so query only what you need.
- BUDGET: the table (100,578 rows) is bigger than the free 100k rows/month, so never pull every row. Aggregate on the server instead.
- Aggregates (from OpenAPI spec): `group_by` (≤4 cols) + `aggregates` (≤4; functions count/min/max/sum/avg; `count` takes no column; `as` = alias). One row per group, `limit` counts groups, no paging (`truncated` = more groups exist). `order_by` only on group cols/aliases.
- Sample quirks: numbers arrive as strings; `store_id` is a string (sorts "1","10","100"...).
