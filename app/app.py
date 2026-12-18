import streamlit as st

st.set_page_config(page_title="GW Reorder Planner", page_icon="⚔️", layout="wide")

pages = st.navigation([
    st.Page("pages/1_Overview.py", title="Network overview", icon="📊", default=True),
    st.Page("pages/2_Reorder_Recommendations.py", title="Reorder recommendations", icon="📦"),
    st.Page("pages/3_SKU_Drilldown.py", title="SKU drilldown", icon="🔎"),
    st.Page("pages/5_Stock_Move_Planner.py", title="Stock move planner", icon="🚚"),
    st.Page("pages/4_Ask_Genie.py", title="Ask Genie", icon="💬"),
])

with st.sidebar:
    st.caption("Games Workshop distribution · mock data · medallion on Unity Catalog")

pages.run()
