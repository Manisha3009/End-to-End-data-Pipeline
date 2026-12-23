-- =====================================================================
-- End-to-End Data Pipeline: PostgreSQL schema
--
-- Run it with:  psql "$DATABASE_URL" -f database/schema.sql
-- Or let Python create the same tables:  python scripts/init_db.py
--
-- Safe to run repeatedly (IF NOT EXISTS). tests/test_database.py checks
-- that this file and database/models.py describe identical tables.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. Business tables
--    Every table carries four audit columns:
--      record_hash  fingerprint of the business columns; tells an update from a no-op
--      created_at   first time the row was loaded
--      updated_at   last time its content changed
--      last_run_id  pipeline run that last changed it
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS customers (
    customer_id  VARCHAR(20)  PRIMARY KEY,
    first_name   VARCHAR(80)  NOT NULL,
    last_name    VARCHAR(80)  NOT NULL,
    full_name    VARCHAR(161) NOT NULL,
    email        VARCHAR(254),
    phone        VARCHAR(30),
    city         VARCHAR(80)  NOT NULL,
    state        VARCHAR(80)  NOT NULL,
    region       VARCHAR(20)  NOT NULL,
    signup_date  DATE,
    record_hash  VARCHAR(32)  NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_run_id  VARCHAR(40)
);
CREATE INDEX IF NOT EXISTS ix_customers_region_state ON customers (region, state);

CREATE TABLE IF NOT EXISTS products (
    product_id   VARCHAR(20)   PRIMARY KEY,
    product_name VARCHAR(200)  NOT NULL,
    category     VARCHAR(60)   NOT NULL,
    brand        VARCHAR(80)   NOT NULL,
    cost_price   NUMERIC(14,2) NOT NULL,
    list_price   NUMERIC(14,2) NOT NULL,
    margin_pct   NUMERIC(6,2)  NOT NULL,
    is_active    BOOLEAN       NOT NULL,
    launch_date  DATE,
    record_hash  VARCHAR(32)   NOT NULL,
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_run_id  VARCHAR(40),
    CONSTRAINT ck_products_cost_price CHECK (cost_price >= 0),
    CONSTRAINT ck_products_list_price CHECK (list_price > 0)
);
CREATE INDEX IF NOT EXISTS ix_products_category ON products (category);

CREATE TABLE IF NOT EXISTS orders (
    order_id       VARCHAR(30)   PRIMARY KEY,
    customer_id    VARCHAR(20)   NOT NULL REFERENCES customers (customer_id),
    order_date     DATE          NOT NULL,
    status         VARCHAR(20)   NOT NULL,
    payment_method VARCHAR(30)   NOT NULL,
    sales_channel  VARCHAR(20)   NOT NULL,
    shipped_date   DATE,
    delivered_date DATE,
    -- calculated by the transform step
    order_month    VARCHAR(7)    NOT NULL,   -- 'YYYY-MM'
    order_quarter  VARCHAR(7)    NOT NULL,   -- 'YYYY-Qn'
    day_of_week    INTEGER       NOT NULL,   -- 0 = Monday
    is_weekend     BOOLEAN       NOT NULL,
    delivery_days  INTEGER,
    -- calculated in SQL once the order's items are loaded
    item_count     INTEGER       NOT NULL DEFAULT 0,
    order_total    NUMERIC(14,2) NOT NULL DEFAULT 0,
    record_hash    VARCHAR(32)   NOT NULL,
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_run_id    VARCHAR(40),
    CONSTRAINT ck_orders_status
        CHECK (status IN ('processing', 'shipped', 'delivered', 'cancelled', 'returned')),
    CONSTRAINT ck_orders_sales_channel
        CHECK (sales_channel IN ('web', 'marketplace', 'store'))
);
CREATE INDEX IF NOT EXISTS ix_orders_customer_id ON orders (customer_id);
CREATE INDEX IF NOT EXISTS ix_orders_order_date  ON orders (order_date);
CREATE INDEX IF NOT EXISTS ix_orders_order_month ON orders (order_month);
CREATE INDEX IF NOT EXISTS ix_orders_last_run_id ON orders (last_run_id);

CREATE TABLE IF NOT EXISTS order_items (
    order_item_id   VARCHAR(40)   PRIMARY KEY,
    order_id        VARCHAR(30)   NOT NULL REFERENCES orders (order_id),
    line_number     INTEGER       NOT NULL,
    product_id      VARCHAR(20)   NOT NULL REFERENCES products (product_id),
    quantity        INTEGER       NOT NULL,
    unit_price      NUMERIC(14,2) NOT NULL,
    discount_pct    NUMERIC(5,4)  NOT NULL,   -- 0.1000 = 10 %
    gross_amount    NUMERIC(14,2) NOT NULL,   -- quantity * unit_price
    discount_amount NUMERIC(14,2) NOT NULL,
    line_total      NUMERIC(14,2) NOT NULL,   -- gross_amount - discount_amount
    price_imputed   BOOLEAN       NOT NULL DEFAULT FALSE,  -- price was missing, list price used
    is_outlier      BOOLEAN       NOT NULL DEFAULT FALSE,  -- unusually large line, kept but flagged
    record_hash     VARCHAR(32)   NOT NULL,
    created_at      TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_run_id     VARCHAR(40),
    -- This unique constraint also serves as the index for joins on order_id.
    CONSTRAINT uq_order_items_order_line UNIQUE (order_id, line_number),
    CONSTRAINT ck_order_items_quantity   CHECK (quantity > 0),
    CONSTRAINT ck_order_items_unit_price CHECK (unit_price >= 0),
    CONSTRAINT ck_order_items_discount   CHECK (discount_pct >= 0 AND discount_pct < 1)
);
CREATE INDEX IF NOT EXISTS ix_order_items_product_id  ON order_items (product_id);
CREATE INDEX IF NOT EXISTS ix_order_items_last_run_id ON order_items (last_run_id);

-- ---------------------------------------------------------------------
-- 2. Pipeline bookkeeping
-- ---------------------------------------------------------------------

-- One row per execution.
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id              VARCHAR(40)   PRIMARY KEY,
    status              VARCHAR(20)   NOT NULL,
    triggered_by        VARCHAR(30)   NOT NULL,
    started_at          TIMESTAMPTZ   NOT NULL,
    finished_at         TIMESTAMPTZ,
    duration_seconds    NUMERIC(10,2),
    records_extracted   INTEGER       NOT NULL DEFAULT 0,
    duplicates_removed  INTEGER       NOT NULL DEFAULT 0,
    records_transformed INTEGER       NOT NULL DEFAULT 0,
    records_failed      INTEGER       NOT NULL DEFAULT 0,
    records_inserted    INTEGER       NOT NULL DEFAULT 0,
    records_updated     INTEGER       NOT NULL DEFAULT 0,
    records_unchanged   INTEGER       NOT NULL DEFAULT 0,
    error_message       TEXT,
    CONSTRAINT ck_pipeline_runs_status
        CHECK (status IN ('running', 'success', 'partial', 'failed'))
);
CREATE INDEX IF NOT EXISTS ix_pipeline_runs_started_at ON pipeline_runs (started_at);
-- Partial unique index: the database refuses a second 'running' row,
-- so two triggers can never overlap.
CREATE UNIQUE INDEX IF NOT EXISTS uq_pipeline_runs_one_running
    ON pipeline_runs (status) WHERE status = 'running';

-- Step-by-step events inside a run.
CREATE TABLE IF NOT EXISTS pipeline_logs (
    log_id           BIGSERIAL     PRIMARY KEY,
    run_id           VARCHAR(40)   REFERENCES pipeline_runs (run_id) ON DELETE CASCADE,
    logged_at        TIMESTAMPTZ   NOT NULL,
    level            VARCHAR(10)   NOT NULL,
    stage            VARCHAR(30)   NOT NULL,
    message          TEXT          NOT NULL,
    records          INTEGER,
    duration_seconds NUMERIC(10,2)
);
CREATE INDEX IF NOT EXISTS ix_pipeline_logs_run_id    ON pipeline_logs (run_id);
CREATE INDEX IF NOT EXISTS ix_pipeline_logs_logged_at ON pipeline_logs (logged_at);

-- One row per check, per dataset, per run.
CREATE TABLE IF NOT EXISTS data_quality_reports (
    report_id       BIGSERIAL    PRIMARY KEY,
    run_id          VARCHAR(40)  NOT NULL REFERENCES pipeline_runs (run_id) ON DELETE CASCADE,
    dataset         VARCHAR(40)  NOT NULL,
    stage           VARCHAR(10)  NOT NULL,   -- 'raw' as received, 'clean' gate before loading
    check_name      VARCHAR(60)  NOT NULL,
    status          VARCHAR(10)  NOT NULL,
    records_checked INTEGER      NOT NULL,
    records_failed  INTEGER      NOT NULL,
    failure_rate    NUMERIC(7,4) NOT NULL,
    message         TEXT         NOT NULL,
    details         JSONB,
    checked_at      TIMESTAMPTZ  NOT NULL,
    CONSTRAINT ck_dq_status CHECK (status IN ('passed', 'warning', 'failed')),
    CONSTRAINT ck_dq_stage  CHECK (stage IN ('raw', 'clean'))
);
CREATE INDEX IF NOT EXISTS ix_dq_run_dataset ON data_quality_reports (run_id, dataset);

-- Quarantine: rejected rows, with the reason. Personal data is masked before it is written.
CREATE TABLE IF NOT EXISTS rejected_records (
    rejected_id BIGSERIAL    PRIMARY KEY,
    run_id      VARCHAR(40)  NOT NULL REFERENCES pipeline_runs (run_id) ON DELETE CASCADE,
    dataset     VARCHAR(40)  NOT NULL,
    source      VARCHAR(120),
    record_key  VARCHAR(80),
    reason      TEXT         NOT NULL,
    payload     JSONB,
    rejected_at TIMESTAMPTZ  NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rejected_run_dataset ON rejected_records (run_id, dataset);

-- Register of every file received. The checksum blocks accidental re-ingestion.
CREATE TABLE IF NOT EXISTS ingestion_files (
    file_id       BIGSERIAL    PRIMARY KEY,
    dataset       VARCHAR(40)  NOT NULL,
    original_name VARCHAR(255) NOT NULL,
    stored_path   VARCHAR(500) NOT NULL,
    file_format   VARCHAR(10)  NOT NULL,
    size_bytes    BIGINT       NOT NULL,
    row_count     INTEGER      NOT NULL,
    sha256        VARCHAR(64)  NOT NULL,
    status        VARCHAR(20)  NOT NULL,
    ingested_at   TIMESTAMPTZ  NOT NULL,
    processed_at  TIMESTAMPTZ,
    run_id        VARCHAR(40)  REFERENCES pipeline_runs (run_id) ON DELETE SET NULL,
    error_message TEXT,
    CONSTRAINT uq_ingestion_files_checksum UNIQUE (dataset, sha256),
    CONSTRAINT ck_ingestion_files_status CHECK (status IN ('landed', 'processed', 'failed'))
);
CREATE INDEX IF NOT EXISTS ix_ingestion_files_status ON ingestion_files (status);

-- How far each incremental source has been read.
CREATE TABLE IF NOT EXISTS pipeline_watermarks (
    source_name VARCHAR(60)  PRIMARY KEY,
    watermark   VARCHAR(40)  NOT NULL,
    updated_at  TIMESTAMPTZ  NOT NULL,
    run_id      VARCHAR(40)
);

COMMIT;
