"""Core hub routes (placeholder until the planning API is implemented)."""

from fastapi import APIRouter, Request

from backend.auth import current_user
from backend.db import query

router = APIRouter()


@router.get("/me")
def me(request: Request):
    return {"email": current_user(request)}


@router.get("/health")
def health():
    return {"as_of": str(query("SELECT max(snapshot_date) AS d FROM lakebase.inventory_position")[0]["d"])}
