import pandas as pd
import streamlit as st

from lib.db import GENIE_SPACE_ID, workspace

st.title("Ask Genie")
st.caption("Natural-language questions over the gold supply chain tables, answered by an AI/BI Genie space.")

if not GENIE_SPACE_ID:
    st.warning("GENIE_SPACE_ID is not set. Run src/genie/create_genie_space.py, put the id in app/app.yaml, and redeploy.")
    st.stop()

SUGGESTIONS = [
    "Which A-class SKUs in Memphis are projected to stock out in the next 14 days?",
    "What was the fill rate by DC last quarter?",
    "Top 10 Citadel Contrast paints by units ordered in the last 90 days",
    "Total recommended order value by supplier",
]

st.session_state.setdefault("genie_conversation_id", None)
st.session_state.setdefault("genie_history", [])


def query_result(w, conv_id, msg_id, att_id):
    getter = (getattr(w.genie, "get_message_attachment_query_result", None)
              or w.genie.get_message_query_result_by_attachment)
    stmt = getter(GENIE_SPACE_ID, conv_id, msg_id, att_id).statement_response
    cols = [c.name for c in stmt.manifest.schema.columns]
    return pd.DataFrame((stmt.result.data_array or []) if stmt.result else [], columns=cols)


def ask(question):
    w = workspace()
    conv = st.session_state.genie_conversation_id
    if conv is None:
        msg = w.genie.start_conversation_and_wait(GENIE_SPACE_ID, question)
        st.session_state.genie_conversation_id = msg.conversation_id
    else:
        msg = w.genie.create_message_and_wait(GENIE_SPACE_ID, conv, question)
    msg_id = getattr(msg, "message_id", None) or msg.id
    parts = []
    for att in msg.attachments or []:
        if att.text and att.text.content:
            parts.append(("text", att.text.content))
        if att.query:
            parts.append(("text", att.query.description or ""))
            parts.append(("sql", att.query.query))
            parts.append(("table", query_result(w, msg.conversation_id, msg_id, att.attachment_id)))
    if msg.error:
        parts.append(("text", f"Genie error: {msg.error.error}"))
    return parts or [("text", "Genie returned no answer for that question.")]


def render(parts):
    for kind, val in parts:
        if kind == "text" and val:
            st.markdown(val)
        elif kind == "sql":
            with st.expander("Generated SQL"):
                st.code(val, language="sql")
        elif kind == "table":
            st.dataframe(val, hide_index=True, use_container_width=True)


cols = st.columns(len(SUGGESTIONS) + 1)
picked = None
for i, s in enumerate(SUGGESTIONS):
    if cols[i].button(s, use_container_width=True):
        picked = s
if cols[-1].button("New conversation", use_container_width=True):
    st.session_state.genie_conversation_id, st.session_state.genie_history = None, []
    st.rerun()

for role, content in st.session_state.genie_history:
    with st.chat_message(role):
        render(content) if role == "assistant" else st.markdown(content)

question = st.chat_input("Ask about demand, stock, service levels or reorders…") or picked
if question:
    st.session_state.genie_history.append(("user", question))
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Genie is thinking…"):
            try:
                parts = ask(question)
            except Exception as e:  # surface API / permission errors in the chat
                parts = [("text", f"Request failed: {e}")]
        render(parts)
    st.session_state.genie_history.append(("assistant", parts))
