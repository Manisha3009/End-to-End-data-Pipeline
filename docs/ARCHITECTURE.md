# Architecture

![Architecture](images/architecture.png)

## Data flow

```mermaid
flowchart LR
    subgraph Sources
        F[CSV, Excel, JSON]
        R[Partner REST API]
        D[(Store PostgreSQL)]
    end
    subgraph Pipeline
        I[Ingest] --> E[Extract] --> C[Check raw] --> T[Transform] --> G[Quality gate] --> L[Load]
    end
    F --> I
    R --> E
    D --> E
    T -. rejected rows .-> Q[(Quarantine)]
    L --> W[(PostgreSQL warehouse)]
    Pipeline -. runs, logs, reports .-> M[(Pipeline records)]
    W --> A[Analytics queries]
    M --> A
    A --> API[FastAPI] --> V[Status page on Vercel]
    A --> S[Streamlit dashboard]
```

## Who does what

| Package | Responsibility | Depends on |
|---|---|---|
| `config` | Reads environment variables once, validates them | nothing |
| `database` | Connections, table definitions, read-only explorer | `config` |
| `pipeline/contracts.py` | What each dataset must contain, and header aliases | nothing |
| `pipeline/ingest.py`, `file_validation.py` | Accept, store and register files | `database`, `contracts` |
| `pipeline/extract.py` | Read files, API and store database | `database` |
| `pipeline/transform.py` | Clean, type and enrich. Pure functions: no database, no files | `contracts` |
| `validation` | Raw checks, Pandera gate, stored reports | `transform`, `database` |
| `pipeline/load.py` | Write to PostgreSQL in one transaction | `database` |
| `pipeline/orchestrator.py` | Order of the steps and what happens when one fails | all of the above |
| `monitoring` | Run history, logs, removal of secrets | `database` |
| `analytics` | Metrics, statistics, reports | `database` |
| `api`, `app` | Two ways to use the same packages | `orchestrator`, `analytics`, `monitoring` |

The API and the dashboard contain no business logic. Both call the same functions, so a figure can never differ between them.

## Decisions and trade-offs

**Reject rows, not files, up to a limit.** One bad line should not hold back 9,000 good ones, so bad rows go to `rejected_records`. When more than 30% of a dataset is bad, the file itself is wrong, and the run stops before loading.

**One transaction per run.** All four tables, order totals, file statuses and watermarks are saved together or not at all. Readers never see orders without items. The cost is one larger transaction, which is fine at this size.

**Idempotent loading.** Every row has a fingerprint of its content. A repeated row is recognised and left alone, so any run can safely be repeated. This also makes the extraction simple: watermarks use "at or after", which reads the boundary rows twice but never misses one.

**The database prevents overlapping runs.** A partial unique index allows only one row with status `running`. This works across processes and servers, which a lock in Python would not. A run whose process died is closed after 30 minutes.

**Monitoring writes are separate from the load.** Log lines are saved in their own small transactions, so they survive when the load is rolled back. That is exactly when they are needed.

**Order totals are calculated in SQL after loading.** An order and its items can arrive in different runs, so the total cannot be computed reliably from one batch.

**A background task instead of a worker queue.** `POST /pipeline/runs` answers at once and continues in a background thread. A run takes seconds and only one may run at a time, so Celery and Redis would add two services without solving a problem. With many or long jobs, that would change.

**SQLite as a fallback only.** It lets someone try the project without installing a database. All tests run on both databases in CI, and production refuses SQLite.

**Page files are in `app/views/`, not `app/pages/`.** Streamlit gives a folder called `pages` a special meaning: when the first visit after a restart is a link to a sub-page, it runs that file directly and skips `main.py`, which crashed here. A browser test found it.

## Security

| Risk | Protection |
|---|---|
| Secrets in the repository | Environment variables only, `.env` ignored by Git, `SecretStr` in settings |
| Secrets or customer data in logs | A formatter removes passwords, keys and tokens; SQL parameters are hidden in errors |
| SQL injection | Values are always bound parameters. Table and column names are checked against fixed lists. No free SQL box |
| Dangerous uploads | Size limit, extension and content check, zip-bomb check, `defusedxml`, cleaned file names |
| Formulas in downloads | Text that starts with `=`, `+`, `-` or `@` is neutralised in CSV and Excel files |
| Strangers starting runs | API key (compared in constant time) and dashboard password. In production, a missing key locks the action |
| Personal data | Contact details are masked in quarantine, and in the explorer for visitors |
| Error messages that reveal internals | Callers get a short message and a request ID. The detail is in the log |

## Growing beyond this

| Need | Change |
|---|---|
| Tens of millions of rows | Load raw data with `COPY`, transform in SQL (dbt) or Spark |
| Many pipelines with dependencies | Airflow, Dagster or Prefect around the same functions |
| Raw files that must last | Object storage such as S3 instead of the local `data/raw/` folder |
| Price and customer history | Slowly changing dimensions: keep old versions instead of updating in place |
| Users and roles | Single sign-on in front of the dashboard and the API |
