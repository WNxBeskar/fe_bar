"""Acting user from the headers Databricks Apps forwards. Approvals require a real user; the assistant never approves."""

from fastapi import HTTPException, Request

ASSISTANT = "assistant"


def current_user(request: Request) -> str:
    return request.headers.get("X-Forwarded-Email") or request.headers.get("X-Forwarded-Preferred-Username") or ""


def require_human(request: Request) -> str:
    user = current_user(request)
    if not user or ASSISTANT in user.lower():
        raise HTTPException(403, "Approvals need a signed-in user; the assistant can only propose")
    return user


def assistant_actor(user: str) -> str:
    return f"{ASSISTANT} (for {user or 'unknown user'})"
