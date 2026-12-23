"""Protects the actions on a dashboard that anyone with the link can open.

Reading is public. Uploading files and starting runs need the admin password:
    development, no password set   actions are open (your own machine)
    password set                   actions unlock after entering it
    production, no password set    actions stay locked
"""

import hmac
import time

import streamlit as st

from config.settings import get_settings

MAX_TRIES = 5
WAIT_SECONDS = 60


def actions_unlocked() -> bool:
    settings = get_settings()
    if settings.dashboard_admin_password is None:
        return settings.app_env != "production"
    return bool(st.session_state.get("is_admin"))


def admin_panel() -> None:
    """Sign-in form in the sidebar. Hidden when no password is configured."""
    settings = get_settings()
    if settings.dashboard_admin_password is None:
        return
    if st.session_state.get("is_admin"):
        if st.button("Lock admin actions", icon=":material/lock_open:", width="stretch"):
            st.session_state["is_admin"] = False
            st.rerun()
        return
    with st.popover("Unlock admin actions", icon=":material/lock:", width="stretch"), st.form("admin", border=False):
        password = st.text_input("Admin password", type="password")
        if st.form_submit_button("Unlock", type="primary"):
            _try_unlock(password, settings.dashboard_admin_password.get_secret_value())


def _try_unlock(password: str, expected: str) -> None:
    state = st.session_state
    if time.time() < state.get("locked_until", 0):
        st.error("Too many attempts. Wait a minute and try again.")
        return
    if hmac.compare_digest(password.encode(), expected.encode()):
        state["is_admin"], state["tries"] = True, 0
        st.rerun()
    state["tries"] = state.get("tries", 0) + 1
    if state["tries"] >= MAX_TRIES:
        state["locked_until"], state["tries"] = time.time() + WAIT_SECONDS, 0
    st.error("Wrong password.")
