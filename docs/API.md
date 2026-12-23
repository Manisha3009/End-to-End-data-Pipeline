# API

Start it with `uvicorn api.main:app --reload`. Interactive documentation, generated from the code: <http://localhost:8000/docs>.

Endpoints marked 🔒 need the header `X-API-Key` with the value of `API_KEY`. On your own computer they are open while `API_KEY` is empty. In production a missing key locks them (HTTP 503).

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /health` | The process is alive |
| `GET /health/ready` | The database answers too |
| 🔒 `POST /api/v1/pipeline/runs` | Start a run |
| `GET /api/v1/pipeline/runs` | Execution history (`limit`, `offset`, `status`) |
| `GET /api/v1/pipeline/runs/{run_id}` | One run |
| `GET /api/v1/pipeline/status` | Latest run and overall success rate |
| 🔒 `POST /api/v1/ingestion/files` | Upload a file |
| `GET /api/v1/ingestion/files` | Files received |
| `GET /api/v1/analytics/summary` | KPIs with change, key findings |
| `GET /api/v1/analytics/monthly-revenue` | Revenue and growth by month |
| `GET /api/v1/analytics/trends` | Daily revenue with moving averages |
| `GET /api/v1/analytics/products` | Products ranked by revenue (`limit`) |
| `GET /api/v1/analytics/regions` | Revenue by region |
| `GET /api/v1/analytics/customer-segments` | RFM segments |
| `GET /api/v1/analytics/forecast` | Forecast and its measured error (`months`) |
| `GET /api/v1/quality/reports` | Quality report (`run_id`, `dataset`, `status`) |
| 🔒 `GET /api/v1/quality/rejected` | Rejected rows with reasons |
| `GET /api/v1/logs` | Log (`run_id`, `level`, `stage`, `search`, `limit`, `offset`) |
| `GET /partner-demo/orders` | Stand-in for a partner's API, used as a data source |

All analytics endpoints accept `start_date`, `end_date` (YYYY-MM-DD), `region`, `channel` and `category`. Repeat a parameter for several values: `?region=South&region=West`.

## Examples

Start a run and follow it:

```bash
curl -X POST http://localhost:8000/api/v1/pipeline/runs -H "X-API-Key: YOUR_KEY"
```

```json
{
  "run_id": "run_20261222_160503_3522f4",
  "status": "running",
  "status_url": "/api/v1/pipeline/runs/run_20261222_160503_3522f4"
}
```

The answer is `202 Accepted`: the run continues in the background. Ask `status_url` until `status` is `success`, `partial` or `failed`.

Upload a file:

```bash
curl -X POST http://localhost:8000/api/v1/ingestion/files \
  -H "X-API-Key: YOUR_KEY" \
  -F "dataset=orders" \
  -F "file=@data/sample/incremental/orders_2026_12.json"
```

`dataset` is `customers`, `products`, `orders` or `order_items`.

Figures for two regions in one quarter:

```bash
curl "http://localhost:8000/api/v1/analytics/summary?start_date=2026-07-01&end_date=2026-09-30&region=South&region=West"
```

In Windows PowerShell, write `curl.exe` instead of `curl`, and put each command on one line.

## Errors

| Code | Meaning |
|---|---|
| 401 | API key missing or wrong |
| 404 | No such run |
| 409 | A run is already in progress, or this content was already ingested |
| 413 | File too large |
| 422 | Invalid parameter or unusable file. `detail` says why |
| 503 | Database not reachable, or no `API_KEY` configured in production |

Every response has an `X-Request-ID` header. The same ID appears in the server log next to the full error.
