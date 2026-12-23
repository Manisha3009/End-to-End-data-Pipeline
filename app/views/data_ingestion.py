"""Page 2: bring data in."""

import streamlit as st

from app.components import ui
from app.components.auth import actions_unlocked
from config.settings import SAMPLE_DIR, get_settings
from database.connection import get_source_engine
from database.source_pos import source_is_available
from pipeline.contracts import CONTRACTS, standardise_columns
from pipeline.errors import DuplicateFileError, IngestionError
from pipeline.extract import DATABASE_SOURCE, REST_SOURCE, read_watermark
from pipeline.file_validation import validate_file
from pipeline.ingest import ingest_bytes, list_files

ui.page_header(
    "Data Ingestion",
    "Upload a file, or let the next run collect new records from the partner API and the store database.",
)
ui.show_run_message()
settings = get_settings()
unlocked = actions_unlocked()

left, right = st.columns([1.35, 1])
with left, ui.card("upload", "Upload a file"):
    if not unlocked:
        st.caption("Uploads are locked for visitors. An admin can unlock them in the sidebar.")
    dataset = st.selectbox(
        "Dataset", CONTRACTS, format_func=lambda name: name.replace("_", " ").title(), disabled=not unlocked
    )
    contract = CONTRACTS[dataset]
    st.caption(
        f"Required columns: {', '.join(contract.required)}. Optional: {', '.join(contract.optional)}. "
        "Common variations such as 'Customer ID' or 'qty' are recognised."
    )
    upload = st.file_uploader(
        f"CSV, Excel or JSON, up to {settings.max_upload_mb} MB", type=["csv", "xlsx", "json"],
        max_upload_size=settings.max_upload_mb, disabled=not unlocked, key="upload",
    )  # fmt: skip
    if upload:
        try:
            _, preview = validate_file(upload.name, upload.getvalue(), dataset)
        except IngestionError as error:
            st.error(f"This file cannot be used. {error}")
        else:
            st.caption(f"{len(preview):,} rows. First five, with standard column names:")
            st.dataframe(standardise_columns(preview, dataset).head().astype(str), hide_index=True)
            if st.button("Ingest file", type="primary", icon=":material/upload:"):
                try:
                    entry = ingest_bytes(dataset, upload.name, upload.getvalue())
                    st.success(f"Stored {entry['row_count']:,} rows. They are loaded by the next run.")
                except DuplicateFileError as error:
                    st.warning(str(error))
                except IngestionError as error:
                    st.error(str(error))

with right:
    with ui.card("sources", "Automatic sources"):
        for name, title, ready in (
            (REST_SOURCE, "Partner REST API", bool(settings.rest_api_url)),
            (DATABASE_SOURCE, "Store database (PostgreSQL)", source_is_available(get_source_engine())),
        ):
            st.markdown(f"**{title}**")
            if ready:
                mark = read_watermark(name)
                st.caption(f"Connected. Read up to {mark.replace('T', ' ')}." if mark else "Connected. Not read yet.")
            else:
                hint = (
                    "Set REST_API_URL to connect it."
                    if name == REST_SOURCE
                    else "Run scripts/setup_demo.py to create it."
                )
                st.caption(f"Not configured. {hint}")
    with ui.card("try", "Try an incremental load"):
        st.caption(
            "A small December batch: new orders, plus older orders that have since been delivered. Upload both files, "
            "then run the pipeline and compare new, updated and unchanged records."
        )
        folder = SAMPLE_DIR / "incremental"
        for path in sorted(folder.glob("*.*")):
            st.download_button(
                path.name, path.read_bytes(), path.name, icon=":material/download:", on_click="ignore", key=path.name
            )

waiting = list_files("landed")
with ui.card("files", "Files received"):
    info, action = st.columns([3, 1], vertical_alignment="center")
    info.caption(
        f"{len(waiting)} waiting for the next run."
        if len(waiting)
        else "Nothing is waiting. A run still checks the API and the database."
    )
    with action, st.container(horizontal_alignment="right"):
        ui.run_button("run_from_ingestion")
    files = list_files()
    if files.empty:
        st.caption("No files yet.")
    else:
        files["ingested_at"] = ui.local_time(files["ingested_at"])
        files["size_kb"] = files["size_bytes"] / 1024
        ui.table(
            files,
            {
                "ingested_at": st.column_config.DatetimeColumn("Received", format="DD MMM YYYY, HH:mm"),
                "original_name": "File", "dataset": "Dataset", "file_format": "Format",
                "row_count": st.column_config.NumberColumn("Rows", format="%,d"),
                "size_kb": st.column_config.NumberColumn("Size (KB)", format="%,.0f"),
                "status": "Status",
                "sha256": st.column_config.TextColumn("Fingerprint", width="small", help="SHA-256. The same content is never ingested twice."),
                "error_message": "Problem",
            },
        )  # fmt: skip
