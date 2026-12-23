"""Create the database tables.

python scripts/init_db.py            create missing tables, keep existing data
python scripts/init_db.py --reset    delete everything and start again (asks first)
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from database.connection import get_engine, require_database
from database.init_db import init_database, reset_database
from database.source_pos import source_metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="drop all tables first (destroys data)")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation question")
    args = parser.parse_args()

    engine = get_engine()
    require_database(engine)
    where = engine.url.render_as_string(hide_password=True)
    if args.reset:
        if get_settings().app_env == "production":
            sys.exit("Refusing to reset a production database.")
        if not args.yes and input(f"Delete ALL data in {where}? Type 'yes' to continue: ").strip() != "yes":
            sys.exit("Cancelled, nothing was changed.")
        source_metadata.drop_all(engine)
        tables = reset_database(engine)
    else:
        tables = init_database(engine)
    print(f"Database ready: {where}")
    print("Tables: " + ", ".join(tables))


if __name__ == "__main__":
    main()
