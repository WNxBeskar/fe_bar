"""Ask the bundle-managed Genie space (GENIE_SPACE_ID, injected by the app's genie-space resource) a question and
return its answer text, generated SQL and up to 50 result rows."""

import logging
import os
from datetime import timedelta

from backend.db import workspace

log = logging.getLogger(__name__)
MAX_ROWS = 50
TIMEOUT = timedelta(seconds=120)


def _query_result(w, space_id, conversation_id, message_id, attachment_id):
    g = w.genie
    fetch = getattr(g, "get_message_attachment_query_result", None) or g.get_message_query_result_by_attachment
    sr = fetch(space_id, conversation_id, message_id, attachment_id).statement_response
    if sr is None or sr.manifest is None:
        return [], []
    cols = [c.name for c in (sr.manifest.schema.columns or [])]
    rows = (sr.result.data_array if sr.result else None) or []
    return cols, rows[:MAX_ROWS]


def ask(question: str, conversation_id: str | None = None) -> dict:
    """{text, sql, description, columns, rows, conversation_id, error?}"""
    space_id = os.getenv("GENIE_SPACE_ID", "")
    out = {"question": question, "text": None, "sql": None, "description": None, "columns": [], "rows": [],
           "conversation_id": conversation_id}
    if not space_id:
        return out | {"error": "GENIE_SPACE_ID is not configured"}
    w = workspace()
    try:
        if conversation_id:
            msg = w.genie.create_message_and_wait(space_id, conversation_id, question, timeout=TIMEOUT)
        else:
            msg = w.genie.start_conversation_and_wait(space_id, question, timeout=TIMEOUT)
    except Exception as e:  # timeout, permission, Genie failure
        log.warning("Genie question failed: %s", e)
        return out | {"error": f"Genie did not answer: {e}"}

    out["conversation_id"] = msg.conversation_id
    message_id = getattr(msg, "message_id", None) or msg.id
    for att in msg.attachments or []:
        if att.text and att.text.content:
            out["text"] = att.text.content
        if att.query:
            out["sql"] = att.query.query
            out["description"] = att.query.description
            try:
                out["columns"], out["rows"] = _query_result(w, space_id, msg.conversation_id, message_id,
                                                            att.attachment_id)
            except Exception as e:
                log.warning("Genie query result failed: %s", e)
                out["error"] = f"Could not fetch the query result: {e}"
    if msg.error and not (out["text"] or out["sql"]):
        out["error"] = str(msg.error.error if hasattr(msg.error, "error") else msg.error)
    return out
