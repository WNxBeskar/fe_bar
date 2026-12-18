"""Assistant chat routes (placeholder until the assistant is implemented)."""

from fastapi import APIRouter

router = APIRouter()


@router.post("/chat")
def chat(body: dict):
    return {"reply": "The assistant is not available yet.", "proposals": [], "genie": []}
