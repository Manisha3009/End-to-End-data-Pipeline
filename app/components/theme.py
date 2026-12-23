"""Colors and the small amount of CSS that Streamlit's own theme options do not cover.

The chart colors were checked for color-blind separation on white, in this order.
Keep the order: neighbours in it stay distinguishable.
"""

import streamlit as st

GREEN, PLUM, CLAY, TEAL, OCHRE, ROSE = SERIES = ["#357f4b", "#8d5a97", "#cc6a45", "#0f9488", "#e0a433", "#a8475f"]

INK = "#2f3331"
INK_SOFT = "#66675f"
GRID = "#ece6da"
AXIS = "#cfc6b4"
MUTED = "#cfc8b8"  # context marks that should stay in the background
SURFACE = "#ffffff"

# A color belongs to an entity, so a filter never repaints what remains.
CHANNEL_COLORS = {"web": GREEN, "marketplace": PLUM, "store": CLAY}
# Icon and word always go with a status color; color alone is not readable for everyone.
STATUS_STYLE = {
    "success": ("green", ":material/check_circle:"),
    "passed": ("green", ":material/check_circle:"),
    "processed": ("green", ":material/check_circle:"),
    "partial": ("orange", ":material/warning:"),
    "warning": ("orange", ":material/warning:"),
    "running": ("violet", ":material/progress_activity:"),
    "landed": ("gray", ":material/schedule:"),
    "failed": ("red", ":material/error:"),
}

_CSS = """
<style>
  .stApp, [data-testid="stHeader"] {background: #faf6ef;}
  .block-container {padding-top: 2.6rem; padding-bottom: 3rem; max-width: 1320px;}
  /* cards */
  [data-testid="stMetric"], div[class*="st-key-card"] {
      background: #ffffff; border: 1px solid #e4dac8; border-radius: 12px;
  }
  div[class*="st-key-card"] {padding: 1.05rem 1.2rem 0.9rem;}
  div[class*="st-key-filters"] {
      background: #f3ecdf; border-radius: 12px; padding: 0.7rem 1rem 0.95rem; margin-bottom: 0.4rem;
  }
  [data-testid="stMetricLabel"] p {color: #66675f; font-size: 0.86rem;}
  [data-testid="stMetricValue"] {letter-spacing: -0.01em;}
  h1 {letter-spacing: -0.015em; padding-bottom: 0.1rem !important;}
  h3 {padding: 0 0 0.25rem !important;}
  div[class*="st-key-card_findings"] li {font-size: 0.95rem; margin-bottom: 0.35rem;}
  .page-subtitle {color: #66675f; margin: 0 0 0.6rem; max-width: 72ch;}
  @media (max-width: 640px) {.block-container {padding-left: 1rem; padding-right: 1rem;}}
</style>
"""


def apply_style() -> None:
    st.html(_CSS)
