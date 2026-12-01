# Walmart Parking-Lot Nowcast — Progress

Legend: `[ ]` todo · `[~]` in progress · `[x]` done

## Step 0 — API setup
- [x] 0.1 Concepts: API, API key, HTTP headers, MCP
- [x] 0.2 Connect Mostly Right MCP in Claude Code; get schema, sample rows, access info
- [x] 0.3 Find the Python query route (capabilities, openapi.json, MCP tool docs); note anything undocumented
- [x] 0.4 Safe key handling (.env, python-dotenv, .gitignore)
- [x] 0.5 Data-access module (filters, errors, pagination, Parquet cache stamped with query date) — verified 2026-11-21: RI = 77 rows, 2nd run cache hit
  - Raw cache files use `data/<query hash>_<version[:8]>.parquet`. An explicit `opening_version_id` skips the live version lookup and checks the full ID inside the cached file. For an unpinned query, `check_version=False` uses the newest matching cache and can call the API on a miss.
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
  - [x] Cache complete, version-pinned aggregates under `data/` by table and full request body. The coverage section of `explore.py` runs from its populated Rhode Island and aggregate caches.
- [x] lot_mapped vs 300 m circle stores, Chart correlates
  - Oct 2026: 1,855 mapped vs 960 circle stores (sum = 2,815 ✓). Mapped lots get slightly more images (3.1 vs 2.8).
  - Gap (circle − mapped mean z) flips with season: −0.3 to −0.8 in Dec–Feb (mapped lots much brighter in winter, likely wet/snowy asphalt), +0.1 to +0.5 in Apr–Oct. 36-month mean ≈ 0. Summer gap widening (2024 ~+0.15, 2026 ~+0.4), unexplained, could be composition. Chart: `charts/z_by_lot_type.png`.
  - Implications: compare same month across years; weather-adjust per lot type; same-store panel for composition.
- [x] Distribution of z (Jan 2026 vs Jul 2026, ~5.6k raw rows; chart `charts/z_distribution.png`)
  - Median 0.45 (Jan) vs -0.33 (Jul); IQR ~1.9 but std ~2.0 and range -27 to +22: heavy tails, ~8-9% of stores have |z| > 3 each month.
  - Tails are not explained by image count (share |z| > 3 is 6-12% at every image count).
  - Winter shift is mostly in mapped lots; circle-store distribution barely moves between Jan and Jul.
  - Use median or trimmed mean for the chain index (Phase 3), not the plain mean.
  - Regenerated on the analysis snapshot `226c23cf` (5,587 rows, 2026-11-29). Statistics are identical to the earlier `78be526f` run, so the two snapshots agree for Jan and Jul 2026.
  - [x] Pinned the January, July and Rhode Island raw reads to `226c23cf`. Verified the existing 77-row Rhode Island cache with zero API queries. Simulated pages verified that a version mismatch stops the read before caching. The distribution code rendered synthetic data and reran from cache in an offline test.
- [x] Images per month over time
  - [x] Verified the date summary on snapshot `226c23cf` loads from cache with zero API queries. It contains `rows` and `mean_images`, with one date per closed month from November 2023 through October 2026 (36 months).
  - Saved `charts/images_per_month.png` and matched the row counts to the cached coverage totals. Mean radar images per store observation ranged from 1.97 in February 2024 to 3.74 in April 2025. Each mean uses listed observations with a recorded image count, so changes in which stores appear can affect it.

## Phase 2 — Validate the signal
- [~] Join NOAA monthly precipitation/snow by location
  - [x] Rhode Island pilot on `226c23cf`. Both stores present in November 2023 supplied all 36 closed months (72 usable store-months, one mapped lot and one circle). Assigned each to the nearer of two reference stations, T. F. Green Airport (`USW00014765`) and Kingston (`USC00374266`), at 9.1 and 24.0 km respectively. Both stations had complete precipitation and snowfall in the preceding 12 months.
  - The NOAA extract retrieved November 29, 2026 matched 71 of 72 store-months. Kingston had no October 2026 record. The join retains missing observations, uses monthly totals in mm and excludes totals with missing days or a quality flag. These stations represent local weather over the whole month. [NOAA monthly summaries](https://www.ncei.noaa.gov/access/search/datasets/global-summary-of-the-month/) · [NOAA field and flag definitions](https://www.ncei.noaa.gov/pub/data/cdo/documentation/gsom_doc.pdf)
- [~] Weather effect on `change` and weather-adjusted series
  - [x] Fit precipitation and snowfall to departures from each store's own same-calendar-month averages using November 2023 through October 2025. The fitted associations were −0.006 dB per 10 mm of precipitation and +0.137 dB per 100 mm of snowfall, each holding the other variable fixed. Subtracting that fitted weather component gives the adjusted series. [Radar measurement definitions](https://mostlyright.md/datasets/walmart-supercenter-parking-lot-fullness-us-since-2023)
  - Across 11 held-out months with both stores, adding weather reduced mean absolute error for their equal-weight mean radar change from 0.364 to 0.353 dB. The benchmark uses each store's training-period average for that calendar month. PILOT ONLY: n = 2 stores, 11 test months, no standard errors. A 0.011 dB gain is within noise and the rain slope is effectively zero, so this is not evidence that weather adjustment helps. It is a code template to scale to many stores. Both inputs are retrospective releases. The chart is saved in `charts/ri_weather_adjustment.png`.
  - PILOT OLS (statsmodels, no intercept, nonrobust SEs, 2026-11-30): precip −0.0006 dB/mm (SE 0.001, p = 0.57); snow +0.0014 dB/mm (SE 0.002, p = 0.45, 95% CI −0.0023 to 0.0050, includes zero). Uncentered R² 0.013, F-test p = 0.73. No detectable weather effect in this pilot.
  - The printed SEs are too small. Each store × calendar month has exactly 2 training years, so departures come in mirror pairs (x, y) and (−x, −y). That leaves 24 independent observations, not 48: residual df is really 22, not 46, so SEs are understated by about √(46/22) ≈ 1.45×. Refit with SEs clustered by store × calendar month (24 clusters): coefficients unchanged; snow p = 0.57, 95% CI −0.0034 to 0.0062 dB/mm (wider, still includes zero); precip p = 0.62.
  - Scope of the holdout test: it scores raw `change` against seasonal and seasonal-plus-weather predictions (`adjusted_change` is only plotted). A lower MAE would show that weather explains unusual radar movement, not that the adjusted series tracks store busyness better.
- [~] Does `alarm` catch known events (hurricanes, closures)?
  - [x] Asheville store 1317 closed after Helene in late September 2024 and partially reopened February 14, 2025. Its recorded alarm flagged 2 of 4 full closure months (October through January). It flagged 0 of 3 observed months in the four-month pre-event window (May through August). One pre-event month lacked a usable flag. The transition months are excluded. ANECDOTE ONLY (n = 1 store): monthly alarms were Oct F, Nov T, Dec T, Jan F, so the alarm missed half of the fully closed months. Store 1317's coordinates (35.577, -82.516) are consistent with the Bleachery Blvd store; WLOS confirms that store closed at the end of September 2024 and partially reopened Feb 14, 2025 (full reopening planned for spring). The Walmart directory page could not be loaded to confirm the store number. [Walmart store directory](https://www.walmart.com/store/1317-asheville-nc) · [On-site reopening coverage and store manager interview](https://wlos.com/news/local/reopen-asheville-walmart-welcomes-shoppers-for-first-time-since-helene-bleachery-boulevard-swannanoa-river-hurricane-tropical-storm-flooding)
- Reproduce all three checks with `python validate_signal.py`. Initial radar requests used 2 queries returning 72 store observations and 7 event groups. Verified a full offline rerun and checked that changing held-out radar outcomes leaves both sets of predictions intact. Broader geographic and event validation remain open.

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
