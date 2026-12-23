# Build phases

How the project fits together, one layer at a time. Each phase lists what was created, why it is needed, how it connects to the rest, and how to check it. Read it from top to bottom to understand the code before an interview.

## Phase 1: Structure and configuration

| Created | Why |
|---|---|
| `config/settings.py` | One place for everything that differs between computers. Validates values at the start instead of failing later |
| `requirements.txt`, `requirements-dev.txt` | Exact versions, so every machine installs the same |
| `pyproject.toml` | Settings for Pytest, coverage and the Ruff linter |
| `.env.example`, `.gitignore` | Shows which variables exist, keeps real values out of Git |

**Connects to:** every other package imports `get_settings()`.

```bash
pip install -r requirements-dev.txt
pip check                       # reports missing or conflicting packages
```

## Phase 2: Python modules

| Created | Why |
|---|---|
| `pipeline/contracts.py` | Defines the four datasets once. Ingestion, transformation and validation all read it |
| `pipeline/errors.py` | Named errors, so the API can answer 409 for a duplicate and 422 for a bad file |
| `monitoring/logger.py`, `redaction.py` | Logs to console and file, with secrets removed |
| `scripts/generate_sample_data.py` | Repeatable sample data with planted faults |

**Connects to:** the contract is the shared language between the later steps.

```bash
python scripts/generate_sample_data.py
```

## Phase 3: Database

| Created | Why |
|---|---|
| `database/models.py` | Tables as Python classes, used by all queries that write |
| `database/schema.sql` | The same tables as SQL, for `psql` and for reading |
| `database/connection.py` | Connection pool and safe transactions |
| `database/source_pos.py` | The store database the pipeline extracts from |

**Connects to:** `load.py` writes the tables, `analytics` and `monitoring` read them.

```bash
python scripts/init_db.py
pytest tests/test_database.py
```

## Phase 4: ETL pipeline

| Created | Why |
|---|---|
| `pipeline/file_validation.py`, `ingest.py` | Accept only usable files, store the original, block duplicates |
| `pipeline/extract.py` | Files, REST API and database behind one return type, `SourceBatch` |
| `pipeline/transform.py` | All cleaning rules as pure functions, which makes them easy to test |
| `validation/quality_checks.py`, `schemas.py` | Measure the raw data, guard the load |
| `pipeline/load.py` | One transaction, insert or update or skip |
| `pipeline/orchestrator.py` | The order of the steps and the reaction to failures |
| `monitoring/pipeline_monitor.py` | Writes run history while the run happens |

**Connects to:** `orchestrator.run_pipeline()` is the only entry point. The scripts, the API and the dashboard all call it.

```bash
python scripts/setup_demo.py
pytest tests/test_ingestion_and_extract.py tests/test_transform.py tests/test_quality.py tests/test_pipeline.py
```

## Phase 5: Analytics, API and dashboard

| Created | Why |
|---|---|
| `analytics/metrics.py` | Every figure, from one definition of a sale |
| `analytics/insights.py` | Forecast, unusual days, findings in words |
| `analytics/reports.py` | CSV and Excel downloads |
| `api/` | The same functions over HTTP, with validation and an API key |
| `app/main.py`, `app/views/`, `app/components/` | Navigation, eight pages, shared look |

**Connects to:** neither the API nor the dashboard calculates anything itself.

```bash
uvicorn api.main:app --reload        # http://localhost:8000/docs
streamlit run app/main.py            # http://localhost:8501
```

## Phase 6: Testing and bug fixing

`tests/conftest.py` creates an empty database for each test. A small dataset of four files has results that can be worked out by hand, and the metrics are compared with those.

Bugs that testing found while the project was built, and their fixes:

| Found by | Bug | Fix |
|---|---|---|
| Running on PostgreSQL | `ROUND(double, 2)` exists in SQLite but not in PostgreSQL | Round in Pandas |
| Empty-database test | Regional figures crashed with no rows | Convert the column type before dividing |
| Redaction test | `"api_key": "…"` in JSON was not masked | Pattern accepts a quote before the colon |
| Browser test | A direct link to a page crashed after a restart | Page files moved from `pages/` to `views/` |

```bash
pytest --cov
ruff check .
```

## Phase 7: GitHub

| Created | Why |
|---|---|
| `README.md` | First impression, setup, screenshots |
| `.github/workflows/ci.yml` | On each push: linter, tests on SQLite and PostgreSQL, build of the status page and the Docker image |

Commands: [README](../README.md#put-it-on-github).

## Phase 8: Deployment

| Created | Why |
|---|---|
| `Dockerfile`, `docker-compose.yml` | The whole system on one computer with one command |
| `render.yaml` | Database, API and dashboard on Render |
| `vercel-frontend/` | Static status page for Vercel |
| `.github/workflows/scheduled-run.yml` | Daily run without a paid cron job |

**Connects to:** the status page calls the API; GitHub Actions calls the API with the key; the API and the dashboard share one database.

Steps: [DEPLOYMENT.md](DEPLOYMENT.md).

## Phase 9: Documentation

`docs/` holds the architecture, ETL rules, database schema, API reference, deployment guide and [interview guide](INTERVIEW_GUIDE.md).
