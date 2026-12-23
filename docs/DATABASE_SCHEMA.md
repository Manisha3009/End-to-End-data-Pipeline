# Database schema

PostgreSQL. The tables are defined twice: in [`database/schema.sql`](../database/schema.sql) as plain SQL and in [`database/models.py`](../database/models.py) for SQLAlchemy. A test builds both and compares columns, keys, indexes and constraints, so they cannot drift apart.

## Business tables

```mermaid
erDiagram
    customers ||--o{ orders : places
    orders ||--o{ order_items : contains
    products ||--o{ order_items : "is sold as"

    customers {
        varchar customer_id PK
        varchar full_name
        varchar email "can be empty"
        varchar city
        varchar state
        varchar region "from state"
        date signup_date
    }
    products {
        varchar product_id PK
        varchar product_name
        varchar category
        varchar brand
        numeric cost_price
        numeric list_price
        numeric margin_pct "calculated"
        boolean is_active
    }
    orders {
        varchar order_id PK
        varchar customer_id FK
        date order_date
        varchar status
        varchar sales_channel "web, marketplace, store"
        varchar order_month "calculated"
        integer delivery_days "calculated"
        numeric order_total "sum of items"
    }
    order_items {
        varchar order_item_id PK
        varchar order_id FK
        integer line_number
        varchar product_id FK
        integer quantity
        numeric unit_price
        numeric discount_pct
        numeric line_total "calculated"
        boolean price_imputed
        boolean is_outlier
    }
```

The diagram shows the main columns. `schema.sql` has them all.

**Audit columns** on all four tables:

| Column | Meaning |
|---|---|
| `record_hash` | Fingerprint of the business columns. Tells a real change from a repeat |
| `created_at` | When the row was first loaded |
| `updated_at` | When its content last changed |
| `last_run_id` | The run that last changed it |

## Pipeline tables

| Table | One row per | Used for |
|---|---|---|
| `pipeline_runs` | run | Status, times, record counts, error |
| `pipeline_logs` | event in a run | Step-by-step trail |
| `data_quality_reports` | check, dataset and run | Data quality page |
| `rejected_records` | rejected row | Quarantine, with reason and masked content |
| `ingestion_files` | file received | Status, and the fingerprint that blocks duplicates |
| `pipeline_watermarks` | incremental source | Where the next run starts reading |

The store's `pos_orders` and `pos_order_items` are not part of the warehouse. They stand in for a system another team owns, and can live on a different server (`SOURCE_DATABASE_URL`).

## Rules the database enforces itself

The pipeline checks these first. The constraints are the last line of defence, also against changes made by hand.

- Foreign keys: an order needs its customer; an item needs its order and product.
- `UNIQUE (order_id, line_number)`: no line twice.
- `CHECK`: quantity above 0, prices not negative, discount from 0 up to (not including) 1, known status and channel values.
- `UNIQUE (dataset, sha256)` on `ingestion_files`: the same content only once.
- A partial unique index on `pipeline_runs`: only one row with status `running`.

## Indexes

| Index | Serves |
|---|---|
| `orders (order_date)`, `orders (order_month)` | Date filters, monthly totals |
| `orders (customer_id)` | Join to customers, customer history |
| `order_items (order_id, line_number)` | Join to orders. The unique constraint creates it, so a separate one would be waste |
| `order_items (product_id)`, `products (category)` | Product and category figures |
| `customers (region, state)` | Regional figures |
| `orders` and `order_items (last_run_id)` | Recalculating totals for the orders a run touched |

PostgreSQL does not create an index for a foreign key by itself, which is why `orders.customer_id` and `order_items.product_id` have one.

## Useful queries

Revenue by month (cancelled and returned orders left out, as everywhere in this project):

```sql
SELECT o.order_month, SUM(i.line_total) AS revenue, COUNT(DISTINCT o.order_id) AS orders
FROM order_items i
JOIN orders o USING (order_id)
WHERE o.status NOT IN ('cancelled', 'returned')
GROUP BY o.order_month
ORDER BY o.order_month;
```

Best product in each category, with a window function:

```sql
SELECT category, product_name, revenue
FROM (
    SELECT p.category, p.product_name, SUM(i.line_total) AS revenue,
           RANK() OVER (PARTITION BY p.category ORDER BY SUM(i.line_total) DESC) AS position
    FROM order_items i
    JOIN orders o USING (order_id)
    JOIN products p USING (product_id)
    WHERE o.status NOT IN ('cancelled', 'returned')
    GROUP BY p.category, p.product_name
) ranked
WHERE position = 1
ORDER BY revenue DESC;
```

Why were rows rejected in the latest run that rejected any?

```sql
SELECT dataset, reason, COUNT(*) AS records
FROM rejected_records
WHERE run_id = (SELECT run_id FROM rejected_records ORDER BY rejected_id DESC LIMIT 1)
GROUP BY dataset, reason
ORDER BY records DESC;
```
