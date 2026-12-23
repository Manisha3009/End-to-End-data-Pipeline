# ETL workflow

`pipeline/orchestrator.py` runs six steps in order. The command line, the API and the dashboard all start the same function.

## 1. Ingest

A file is accepted in three stages:

1. **Validate** (`file_validation.py`): size, extension, real content, required columns.
2. **Fingerprint**: if the same content (SHA-256) was already ingested for this dataset, it is refused, even under another file name.
3. **Land**: the original is stored untouched in `data/raw/<dataset>/` and registered in `ingestion_files` with status `landed`.

Landing and processing are separate, so a run can always be repeated from the original file. A file moves from `landed` to `processed`, or to `failed` with the reason. A failed file may be sent again.

## 2. Extract

| Source | Data | How |
|---|---|---|
| Files | Customers (CSV), products (Excel), web orders (JSON), order lines (CSV) | All files with status `landed`, oldest first |
| Partner REST API | Marketplace orders with nested lines | All pages. Retries network errors, 429 and 5xx with growing pauses. Does not retry other 4xx |
| Store database | Point-of-sale orders | `SELECT … WHERE updated_at >= watermark`, read in batches |

**Watermarks.** After a successful load, the newest `updated_at` is saved per source, in the same transaction as the data. The next run asks for rows from that moment on, inclusive. The boundary rows are read again and recognised as unchanged. That is why a run with nothing new can still report a few extracted records.

If one source fails, the others continue and the run ends as `partial`.

## 3. Check raw data

Column names are first mapped to one vocabulary: `Customer ID`, `customerId` and `cust_id` all become `customer_id`. Then the data is measured as it arrived:

| Check | Finds |
|---|---|
| Schema validation | Missing required columns |
| Null values | Empty required fields |
| Duplicate records | The same key or the same row twice |
| Data types | Text where a number belongs |
| Invalid dates | `31/02/2026`, `2026-13-45` |
| Negative amounts | Negative quantity or price |
| Outliers | Quantity above Q3 + 3 × IQR, and above 10 |
| Referential integrity | Customer, order or product that does not exist (checked after cleaning) |

A check is `passed` with no bad rows, a `warning` up to 10%, and `failed` above. Outliers never count as failed, because an unusual sale may be real.

## 4. Transform

| Step | Rule |
|---|---|
| Text | Trimmed. `N/A`, `-`, `null` and empty become real nulls |
| Duplicates | Removed. The latest version of a record is kept |
| Dates | Five known formats. `03/04/2026` is 3 April: slash dates are day-first |
| Numbers | `₹1,299.00` becomes 1299.0 |
| Customers | Names in title case, state codes written out, region derived, invalid emails cleared |
| Products | Missing brand becomes `Unbranded`, margin calculated |
| Orders | Status spellings unified, month, quarter, weekday and delivery days calculated |
| Order lines | Missing price filled from the list price **and marked** `price_imputed`, amounts calculated, bulk quantities marked `is_outlier` |

**Rejected with a reason:** missing key fields, impossible or future order dates, unknown status, quantity of zero, negative, fractional or above 500, negative price, discount outside 0 to 1, unknown customer, order or product. A line whose order was rejected is rejected with it.

**Missing values are filled only when it is safe.** No discount recorded means 0%. A missing order date is never guessed.

**Every record has exactly one fate:**

```
extracted   = duplicates removed + failed + transformed
transformed = new + updated + unchanged
```

## 5. Quality gate

Clean data must match a strict Pandera schema: types, ranges, unique keys, and amounts that add up. This catches mistakes in the transform code itself. If the gate fails, or more than 30% of a dataset was rejected (counted from 20 rows upwards), the run stops and nothing is loaded.

## 6. Load

In one transaction: customers, products, orders, lines, then order totals, file statuses and watermarks. Each row is compared by fingerprint with the stored one and inserted, updated or skipped.

## When something goes wrong

| Problem | What happens |
|---|---|
| API is down | Retries, then the run continues without it and ends `partial`. The watermark stays, so nothing is lost |
| A raw file has disappeared | File marked `failed`, others continue |
| File mostly bad | Run `failed`, nothing loaded, file marked `failed` so it cannot block later runs |
| Database connection lost | Up to three attempts. The transaction is rolled back each time |
| Constraint broken during loading | Rolled back at once, run `failed`, files stay queued |
| Process killed during a run | PostgreSQL rolls back. After 30 minutes the next start closes the old run |
| Two runs started together | The second gets "already in progress" (HTTP 409) |

## Definitions used in analytics

| Term | Definition |
|---|---|
| Revenue | Sum of `line_total` (after discount), without cancelled and returned orders |
| Average order value | Revenue ÷ orders |
| Gross profit | Revenue − quantity × current cost price |
| Growth | Change against the previous month, only between two complete months |
| Customer segment | Recency, frequency and money, each scored 1 to 5 by comparing customers with one another |
| Forecast | Least squares on log revenue: straight trend plus one yearly wave. Tested on three hidden months and compared with simply repeating the last month |
| Unusual day | More than 4 robust standard deviations (median and MAD) from the surrounding four weeks |

Gross profit uses today's cost price for old orders, because the source sends no cost history.
