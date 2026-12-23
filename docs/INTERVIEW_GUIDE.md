# Interview guide

Know the code before you present it. Read [BUILD_PHASES.md](BUILD_PHASES.md) once with the files open, then practise the answers below in your own words. Interviewers notice memorised text quickly, and they ask follow-up questions.

## In 30 seconds

> "I built an end-to-end data platform for an e-commerce business. It collects orders from files, a REST API and a PostgreSQL database, validates and cleans them, and loads them incrementally into a PostgreSQL warehouse. A FastAPI service and a Streamlit dashboard sit on top. The part I like most is that no record gets lost silently: every row is loaded, counted as a duplicate, or quarantined with a reason, and a test proves that the numbers add up."

## In two minutes

1. **Problem.** Sales data arrives from three channels in different formats, with duplicates, bad dates and missing values. Reports built on it cannot be trusted.
2. **Pipeline.** Six steps: ingest, extract, check raw data, transform, quality gate, load.
3. **Reliability.** Runs can be repeated safely, each load is one transaction, and one broken source does not stop the others.
4. **Result.** Eight dashboard pages, 19 API endpoints, automated tests on two databases, deployment files for Render and Vercel.

## Numbers to know

All from the sample data, on a 2-core machine with local PostgreSQL:

| | |
|---|---|
| First run | 25,291 records read, 160 duplicates, 250 rejected, 24,881 loaded, about 9 seconds |
| December batch | 718 new, 51 updated, 10 unchanged, about 1 second |
| Forecast | 10% average error on three hidden months, against 24% for repeating the last month |
| Tests | 190 tests, 97% line coverage of the backend |

## Live demo (5 minutes)

Open the links beforehand if they are on Render's free plan, because the services sleep.

1. **Executive Overview.** Change the region filter: every figure follows.
2. **Data Quality.** Show the first run: which checks raised warnings, then the quarantined rows and their reasons.
3. **Data Ingestion.** Upload the two December files and run the pipeline. Point out *new*, *updated* and *unchanged*.
4. Upload one of them again: it is refused as a duplicate.
5. **ETL Pipeline Monitor.** Show where the records went and how long each step took.
6. **`/docs`** of the API: open one endpoint.

## Questions for a Data Engineer

**What does idempotent mean here, and how did you do it?**
Running the same load twice gives the same result as once. Each row has a hash of its business columns. I compare it with the stored one: a new key is inserted, a new hash is an update, the same hash is skipped. `ON CONFLICT DO UPDATE` is the safety net underneath.

**How does incremental loading work?**
For the API and the store database I save a watermark, the newest `updated_at` I have loaded. The next run asks for rows from that moment on. I use *greater or equal*, not *greater*, because several rows can share a timestamp and one could arrive late. A few rows are read twice, and the hash recognises them.

**Why is the watermark in the same transaction as the data?**
If it were saved first and the load failed, those rows would be skipped forever. If it were saved after, a crash in between would only cause a repeat. In the same transaction, neither can happen.

**What happens if the load fails halfway?**
PostgreSQL rolls everything back, including file statuses and watermarks. The log survives, because monitoring uses its own transactions. The files stay queued for the next run.

**How do you stop two runs at the same time?**
With a partial unique index: `UNIQUE (status) WHERE status = 'running'`. The database refuses the second row, and the API answers 409. A lock in Python would only work inside one process.

**Why not Airflow?**
One pipeline with six steps in a fixed order does not need a scheduler with its own servers. The steps are plain functions, so they could become Airflow tasks. I would add it when there are several pipelines that depend on each other.

**How would it handle 100 times more data?**
The limit is Pandas memory in the transform step. I would load raw data with `COPY` into staging tables and transform with SQL or dbt, or use Spark. Watermarks, quality gate and run tracking would stay.

**Star schema?**
It is close to one: `order_items` is the fact table with one row per order line; customers and products are dimensions. I kept orders as their own table, because they have their own status that changes over time. For history I would add slowly changing dimensions.

## Questions for a Python Developer

**How is the code organised?**
By responsibility. Transform functions are pure: DataFrame in, result out. The orchestrator decides the order, the API and the dashboard are thin layers on top. That is why both show the same numbers.

**Why does the trigger endpoint return 202?**
The work is not finished yet. It returns a `run_id` at once and continues in the background. The client asks a status address.

**How do you prevent SQL injection?**
Values are always bound parameters. Table and column names cannot be bound, so they are compared with a fixed list. A test sends `'; DROP TABLE orders; --` as a region.

**How did you test a system with a database and an API?**
Transform rules without a database, loading on a real one, and the REST source with a fake transport that returns errors in order: 503, 429, then success. The same tests run on SQLite and PostgreSQL. That found a real bug: `ROUND` with two arguments does not accept a double in PostgreSQL.

**How do you handle secrets?**
Environment variables, never in the code. They are stored as `SecretStr`, so printing the settings shows stars. The log formatter removes passwords and tokens. In production, a missing API key locks the endpoint instead of opening it.

## Questions for a Data Analyst

**How do you define revenue?**
Order lines after discount, without cancelled and returned orders. The definition exists once in the code, so all pages agree.

**Why does the current month show no growth?**
It is not complete. Comparing 20 days with 30 always looks like a fall. The bar is pale and the growth is left empty.

**What is RFM?**
Recency, frequency, monetary value. Each customer gets 1 to 5 points for each, compared with the other customers. "At risk" means someone who used to buy often but has been quiet for a long time. That is the list marketing should call first.

**What did you find in the data?**
Look at *Key findings* on the overview page and pick one. Say that the data is synthetic, then explain what you would do about it in a real company.

**What do you do with outliers?**
Mark them, not delete them. An order for 45 pieces may be a business customer. A quantity of 999 is rejected as a typing error. The limits are written down.

**SQL you used?**
CTEs, joins over four tables, `RANK() OVER (PARTITION BY …)` for the best product per category, `ROW_NUMBER()` for first purchases, conditional sums.

## Questions for a Data Scientist

**How does the forecast work?**
Linear regression on the logarithm of monthly revenue, with a trend and one yearly wave (sine and cosine). The logarithm turns effects into percentages and keeps forecasts positive.

**Why not Prophet, ARIMA or a neural network?**
There are 24 monthly values. A model with four parameters is what that supports. A complex one would learn the noise.

**How do you know it is any good?**
I hide the last three months, forecast them and measure the error, then compare with a naive baseline. If the baseline wins, the dashboard says so. Three months is a small test, and I would use rolling evaluation with more data.

**How do you detect unusual days?**
Distance from the median of the surrounding four weeks, divided by the median absolute deviation. The mean and standard deviation would be pulled up by the spike I am looking for.

**What would you add next?**
Churn prediction from the RFM features, evaluated with a time-based split so that no future information leaks into training.

## Difficult questions, honest answers

**Is this real company data?** No. It is generated, and faults were planted to test the rules.

**Did you use AI to build it?** If you did, say yes, and show that you understand it: explain a decision, change a rule live, or walk through a test. Being caught in a false answer costs more than the true one.

**Is it used in production?** No, it is a portfolio project with production practices. Say which ones: transactions, tests, monitoring, CI.

**What is weak about it?** Rejected rows are not replayed automatically, there is one shared admin password instead of accounts, raw files on the free host are temporary, and Pandas limits the size.

## Practise before the interview

Do these yourself. After them you can answer most follow-up questions:

1. Add a rule: reject orders with an unknown payment method. Start in `transform_orders`, then write the test.
2. Add a state to `REGIONS` in `transform.py` and run the pipeline.
3. Add an endpoint `/api/v1/analytics/channels`. The function `channel_performance` already exists.
4. Break something on purpose: change a line in `load.py`, run `pytest`, and read which test fails and why.

## For your resume

Use only what you can explain:

- Built an end-to-end ETL platform in Python and PostgreSQL that ingests CSV, Excel, JSON, REST API and database sources with incremental, idempotent loading (25,000+ sample records in about 9 seconds).
- Designed a data quality framework with raw-data checks, a Pandera schema gate and a quarantine table that accounts for every record.
- Developed a FastAPI service with 19 endpoints and an eight-page Streamlit dashboard with RFM segmentation and a backtested revenue forecast.
- Set up CI with GitHub Actions that runs 187 automated tests on SQLite and PostgreSQL.
