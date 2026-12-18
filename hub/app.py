"""Supply chain hub: FastAPI backend + single-page UI (see API.md)."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend import routes_chat, routes_core

STATIC = Path(__file__).parent / "static"

app = FastAPI(title="GW supply chain hub")
app.include_router(routes_core.router, prefix="/api")
app.include_router(routes_chat.router, prefix="/api")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
