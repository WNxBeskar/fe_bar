"""Core hub REST API (see API.md): a thin FastAPI layer over backend.service."""

from functools import wraps

from fastapi import APIRouter, Body, HTTPException, Request

from backend import service
from backend.auth import current_user, require_human
from backend.service import StateError

router = APIRouter()


def handled(fn):
    """Map service exceptions to HTTP status codes: ValueError 400, LookupError 404, StateError 409."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except StateError as e:
            raise HTTPException(409, str(e))
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
    return wrapper


def actor(request: Request) -> str:
    user = current_user(request)
    if not user:
        raise HTTPException(401, "No signed-in user")
    return user


@router.get("/me")
def me(request: Request):
    email = current_user(request)
    name = request.headers.get("X-Forwarded-Preferred-Username") or email.split("@")[0]
    return {"email": email, "display_name": name.replace(".", " ").title() if "@" not in name else name}


@router.get("/health")
@handled
def health():
    return {"as_of": service.meta()["as_of"]}


@router.get("/meta")
@handled
def meta():
    return service.meta()


@router.get("/products")
@handled
def products(q: str | None = None):
    return service.search_products(q)


@router.get("/executive")
@handled
def executive(scenario: str = "Baseline"):
    return service.executive(scenario)


@router.get("/inventory")
@handled
def inventory(dc: str | None = None, q: str | None = None, risk: str | None = None, scenario: str = "Baseline"):
    return service.inventory_rows(dc, q, risk, scenario)


@router.get("/inventory/{sku}")
@handled
def inventory_sku(sku: str):
    return service.sku_detail(sku)


@router.get("/recommendations")
@handled
def recommendations(scenario: str = "Baseline", limit: int = 50):
    return service.recommendations(scenario, limit)


# --- movements -------------------------------------------------------------------
@router.post("/movements/evaluate")
@handled
def evaluate(body: dict = Body(...)):
    return service.evaluate_movement(body.get("sku"), body.get("origin_dc_id"), body.get("dest_dc_id"),
                                     body.get("mode"), body.get("units"), body.get("ship_date"),
                                     body.get("scenario") or "Baseline")


@router.get("/movements")
@handled
def movements(status: str | None = None, sku: str | None = None):
    return service.list_movements(status, sku)


@router.post("/movements")
@handled
def create_movement(request: Request, body: dict = Body(...)):
    source = body.get("source") or "User"
    if source == "Assistant":
        raise HTTPException(400, "Assistant proposals are created through /api/chat")
    return service.create_movement(body, actor(request), source)


@router.patch("/movements/{movement_id}")
@handled
def update_movement(movement_id: str, request: Request, body: dict = Body(...)):
    return service.update_movement(movement_id, body, actor(request))


@router.post("/movements/{movement_id}/approve")
@handled
def approve_movement(movement_id: str, request: Request):
    return service.approve_movement(movement_id, require_human(request))


@router.post("/movements/{movement_id}/reject")
@handled
def reject_movement(movement_id: str, request: Request, body: dict | None = Body(None)):
    return service.reject_movement(movement_id, require_human(request), (body or {}).get("reason"))


@router.delete("/movements/{movement_id}")
@handled
def delete_movement(movement_id: str, request: Request):
    return service.delete_movement(movement_id, actor(request))


# --- factory orders --------------------------------------------------------------
@router.get("/factory-orders")
@handled
def factory_orders(status: str | None = None, sku: str | None = None):
    return service.list_factory_orders(status, sku)


@router.post("/factory-orders")
@handled
def create_factory_order(request: Request, body: dict = Body(...)):
    source = body.get("source") or "User"
    if source == "Assistant":
        raise HTTPException(400, "Assistant proposals are created through /api/chat")
    return service.create_factory_order(body, actor(request), source)


@router.patch("/factory-orders/{order_id}")
@handled
def update_factory_order(order_id: str, request: Request, body: dict = Body(...)):
    return service.update_factory_order(order_id, body, actor(request))


@router.post("/factory-orders/{order_id}/approve")
@handled
def approve_factory_order(order_id: str, request: Request):
    return service.approve_factory_order(order_id, require_human(request))


@router.post("/factory-orders/{order_id}/reject")
@handled
def reject_factory_order(order_id: str, request: Request, body: dict | None = Body(None)):
    return service.reject_factory_order(order_id, require_human(request), (body or {}).get("reason"))


@router.delete("/factory-orders/{order_id}")
@handled
def delete_factory_order(order_id: str, request: Request):
    return service.delete_factory_order(order_id, actor(request))


@router.get("/audit")
@handled
def audit(entity: str | None = None, entity_id: str | None = None):
    return service.audit(entity, entity_id)
