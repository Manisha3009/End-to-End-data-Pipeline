"""Run the pipeline once from the command line.

python scripts/run_pipeline.py                   process whatever is waiting
python scripts/run_pipeline.py --demo-api        also start the demo partner API for this run
python scripts/run_pipeline.py --ingest orders path/to/orders.json
                                                 ingest a file first, then run
"""

import argparse
import os
import sys
from contextlib import nullcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.contracts import CONTRACTS


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo-api", action="store_true", help="serve the sample partner API during the run")
    parser.add_argument(
        "--ingest", nargs=2, action="append", metavar=("DATASET", "FILE"), default=[],
        help=f"file to ingest first; DATASET is one of {', '.join(CONTRACTS)}",
    )  # fmt: skip
    args = parser.parse_args()

    if args.demo_api:
        from scripts.demo_partner_server import demo_partner_api

        context = demo_partner_api()
    else:
        context = nullcontext()

    with context as demo_url:
        if demo_url:
            os.environ["REST_API_URL"] = demo_url  # must be set before settings are first read
        from database.connection import require_database
        from database.init_db import init_database
        from pipeline.errors import IngestionError, PipelineBusyError
        from pipeline.ingest import ingest_path
        from pipeline.orchestrator import run_pipeline

        require_database()
        init_database()
        for dataset, path in args.ingest:
            try:
                entry = ingest_path(dataset, path)
                print(f"Ingested {entry['original_name']}: {entry['row_count']:,} rows")
            except IngestionError as error:
                print(f"Not ingested: {path}: {error}", file=sys.stderr)
        try:
            summary = run_pipeline("cli")
        except PipelineBusyError as error:
            print(error, file=sys.stderr)
            return 2

    print(f"\nRun {summary.run_id}: {summary.status.upper()}")
    for name, value in vars(summary.counters).items():
        print(f"  {name.replace('_', ' '):<22}{value:>8,}")
    for error in summary.errors:
        print(f"  error: {error}")
    return 1 if summary.status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
