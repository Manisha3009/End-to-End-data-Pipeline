"""Downloadable reports: single tables as CSV and a full workbook as Excel."""

import io
from datetime import UTC, datetime

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import Engine

from analytics import metrics
from analytics.metrics import Filters

_HEADER_FILL = PatternFill("solid", fgColor="4F6F52")
_LABELS = {
    "total_revenue": "Total revenue", "gross_profit": "Gross profit", "units_sold": "Units sold",
    "total_orders": "Total orders", "total_customers": "Total customers", "average_order_value": "Average order value",
    "gross_margin_pct": "Gross margin (%)",
}  # fmt: skip


def neutralise_formulas(frame: pd.DataFrame) -> pd.DataFrame:
    """Stop spreadsheets from running text as a formula.

    A customer called `=HYPERLINK(...)` would become live code when the file is
    opened. A leading apostrophe makes Excel and Google Sheets treat it as text.
    """
    result = frame.copy()
    for column in result.select_dtypes(include=["object", "string"]).columns:
        result[column] = result[column].map(
            lambda v: f"'{v}" if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
        )
    return result


def to_csv(frame: pd.DataFrame) -> bytes:
    """UTF-8 with a byte-order mark, so Excel on Windows shows ₹ and accents correctly."""
    return neutralise_formulas(frame).to_csv(index=False).encode("utf-8-sig")


def business_report(filters: Filters | None = None, engine: Engine | None = None) -> bytes:
    """The numbers behind the dashboard as one Excel workbook, for the same filters."""
    filters = filters or Filters()
    period = metrics.data_period(engine)
    start = filters.start_date or (period[0] if period else None)
    end = filters.end_date or (period[1] if period else None)
    summary = pd.DataFrame(
        [
            ("Period", f"{start} to {end}"),
            ("Regions", ", ".join(filters.regions) or "All"),
            ("Channels", ", ".join(filters.channels) or "All"),
            ("Categories", ", ".join(filters.categories) or "All"),
            ("Generated (UTC)", f"{datetime.now(UTC):%Y-%m-%d %H:%M}"),
            ("Revenue definition", "Order lines after discount, without cancelled and returned orders"),
            *((_LABELS[name], value) for name, value in metrics.kpis(filters, engine).items()),
        ],
        columns=["Item", "Value"],
    )
    sheets = {
        "Summary": summary,
        "Monthly revenue": metrics.monthly_revenue(filters, engine),
        "Categories": metrics.category_performance(filters, engine),
        "Products": metrics.product_performance(filters, limit=1000, engine=engine),
        "Regions": metrics.regional_performance(filters, engine),
        "States": metrics.state_performance(filters, engine),
        "Channels": metrics.channel_performance(filters, engine),
        "Customer segments": metrics.customer_segments(filters, engine),
    }
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame = neutralise_formulas(frame)
            if name != "Summary":
                frame.columns = [str(c).replace("_pct", " (%)").replace("_", " ").capitalize() for c in frame.columns]
            frame.to_excel(writer, sheet_name=name, index=False)
            _style(writer.sheets[name])
    return buffer.getvalue()


def _style(sheet) -> None:
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center")
    sheet.freeze_panes = "A2"
    for index, column in enumerate(sheet.columns, start=1):
        longest = max((len(str(cell.value)) for cell in column if cell.value is not None), default=8)
        sheet.column_dimensions[get_column_letter(index)].width = min(longest + 3, 60)
        for cell in column[1:]:
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"
