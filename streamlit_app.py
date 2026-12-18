"""Entry point for Streamlit Community Cloud: one page per market plus the method."""
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from dashboard import market, method  # noqa: E402

st.set_page_config(page_title="Wealth Committee · Value-dip portfolios", page_icon="🏛️", layout="wide")

page = st.navigation([
    st.Page(lambda: market.render("india"), title="India", icon="🇮🇳", url_path="india", default=True),
    st.Page(lambda: market.render("us"), title="United States", icon="🇺🇸", url_path="us"),
    st.Page(method.render, title="How it works", icon="🧭", url_path="method"),
])
page.run()
