"""One command from an empty database to a working demo.

Creates the tables, fills the point-of-sale source, ingests the sample files,
starts the demo partner API for a moment and runs the pipeline once.

    python scripts/setup_demo.py                add the sample data and run
    python scripts/setup_demo.py --if-empty     do nothing if a run already loaded data
                                                (used when the API starts on Render)
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.demo_partner_server import demo_partner_api

SAMPLE_FILES = {
    "customers": "customers.csv",
    "products": "products.xlsx",
    "orders": "orders.json",
    "order_items": "order_items.csv",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--if-empty", action="store_true", help="only run when the warehouse holds no orders")
    args = parser.parse_args()

    with demo_partner_api() as url:
        os.environ["REST_API_URL"] = url  # must be set before settings are first read
        from sqlalchemy import func, select

        from config.settings import SAMPLE_DIR
        from database.connection import get_engine, get_source_engine, require_database
        from database.init_db import init_database
        from database.models import Order
        from database.source_pos import seed_source_database
        from pipeline.errors import DuplicateFileError, PipelineBusyError
        from pipeline.ingest import ingest_path
        from pipeline.orchestrator import run_pipeline

        engine = get_engine()
        require_database(engine)
        init_database(engine)
        if args.if_empty:
            with engine.connect() as connection:
                if connection.execute(select(func.count()).select_from(Order)).scalar_one():
                    print("The warehouse already holds data. Nothing to do.")
                    return 0

        print(f"Store database: {seed_source_database(get_source_engine()):,} orders added to the source tables")
        for dataset, name in SAMPLE_FILES.items():
            try:
                entry = ingest_path(dataset, SAMPLE_DIR / name)
                print(f"Ingested {name}: {entry['row_count']:,} rows")
            except DuplicateFileError:
                print(f"Skipped {name}: already ingested")
        try:
            summary = run_pipeline("demo")
        except PipelineBusyError as error:
            print(error)
            return 0

    print(f"\nRun {summary.run_id}: {summary.status.upper()}")
    for name, value in vars(summary.counters).items():
        print(f"  {name.replace('_', ' '):<22}{value:>8,}")
    for error in summary.errors:
        print(f"  error: {error}")
    return 1 if summary.status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
