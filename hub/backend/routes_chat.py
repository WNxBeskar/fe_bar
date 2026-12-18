"""Assistant chat route. The assistant can answer and queue proposals; it never approves (see agent.py)."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from backend import agent
from backend.auth import current_user

router = APIRouter()


@router.post("/chat")
async def chat(body: dict, request: Request):
    messages = body.get("messages") or []
    if not messages or messages[-1].get("role") != "user":
        raise HTTPException(400, "messages must end with a user message")
    return await run_in_threadpool(agent.chat, messages, current_user(request))
