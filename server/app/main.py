"""FastAPI app: the users, their dashboards, and the agent that edits them.

    uv run uvicorn app.main:app --port 8010

On startup it builds the warehouse if there is none (a few seconds) and gives every demo
user their starting dashboard. "Who is asking" is the ``user_id`` in the path, which
stands in for a real login; everything after that runs as that user.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.container import build_agent, build_layer, ensure_warehouse, seed_dashboards
from app.core.config import get_settings
from app.core.errors import AccessDeniedError, AppError, ConflictError, LLMError
from app.core.logging import setup_logging
from app.dashboards.patch import PatchOp, apply_patch
from app.dashboards.spec import Dashboard, describe_metric_formats, render, validate_spec
from app.dashboards.store import DashboardStore
from app.llm.scripted import ScriptedLLM
from app.semantic.query import SemanticQuery, Strict
from app.services.insights import AnalysisRequest, analyze_metric

settings = get_settings()
setup_logging(settings.log_level)
logger = logging.getLogger(__name__)
state: dict = {}

Provider = Literal["fake", "gemini"]


class ProviderBody(BaseModel):
    provider: Provider


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_warehouse(settings)
    layer = build_layer(settings)
    store = DashboardStore(settings.dashboards_dir)
    seeded = seed_dashboards(layer, store, only_missing=True)
    if seeded:
        logger.info("Seeded dashboards: %s", seeded)
    state.update(
        layer=layer,
        store=store,
        provider=settings.llm if settings.llm in ("fake", "gemini") else "fake",
        provider_error=None,
    )
    provider_settings = settings.model_copy(update={"llm": state["provider"]})
    state["agent"] = build_agent(provider_settings, layer, store)
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
def app_error(_: Request, exc: AppError) -> JSONResponse:
    status = (
        403
        if isinstance(exc, AccessDeniedError)
        else 502
        if isinstance(exc, LLMError)
        else 409
        if isinstance(exc, ConflictError)
        else 400
    )
    return JSONResponse({"detail": str(exc)}, status_code=status)


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


def _user(user_id: str):
    layer = state["layer"]
    if user_id not in layer.users:
        raise HTTPException(404, f"No user {user_id!r}.")
    return layer.users[user_id]


def _view(user_id: str) -> dict:
    layer, store = state["layer"], state["store"]
    user = _user(user_id)
    record = store.load(user_id)
    if record is None:
        return {"user": user_id, "dashboard": None, "widgets": [], "history": []}
    return {
        "user": user_id,
        "dashboard": record.dashboard.model_dump(mode="json"),
        "widgets": render(record.dashboard, layer, user),
        "formats": describe_metric_formats(layer, record.dashboard),
        "history": [h.model_dump() for h in record.history],
        "updated_at": record.updated_at,
        "can_undo": bool(record.versions),
    }


@app.get("/api/health")
def health() -> dict:
    ctx = state["layer"].context
    provider = state.get("provider", settings.llm)
    model = (
        settings.anthropic_model
        if provider == "anthropic"
        else settings.gemini_model
        if provider == "gemini"
        else "scripted"
    )
    return {
        "ok": True,
        "llm": provider,
        "model": model,
        "provider_error": state.get("provider_error"),
        "data": {"start": str(ctx.min_date), "end": str(ctx.max_date)},
    }


@app.get("/api/users")
def users() -> list[dict]:
    return [
        {
            "id": u.id,
            "name": u.name,
            "role": u.role,
            "focus": u.focus,
            "access": u.access_summary(),
            "first_request": u.first_request,
        }
        for u in state["layer"].users.values()
    ]


@app.get("/api/catalog")
def catalog() -> dict:
    return state["layer"].model.catalog()


@app.get("/api/users/{user_id}/dashboard")
def dashboard(user_id: str) -> dict:
    return _view(user_id)


@app.get("/api/users/{user_id}/suggestions")
def suggestions(user_id: str) -> list[str]:
    _user(user_id)
    return ScriptedLLM().prompts_for(user_id)


@app.post("/api/users/{user_id}/chat")
def chat(user_id: str, body: ChatBody) -> dict:
    _user(user_id)
    reply = state["agent"].chat(user_id, body.message)
    return {"reply": asdict(reply), "view": _view(user_id)}


@app.post("/api/provider")
def switch_provider(body: ProviderBody) -> dict:
    """Switch the in-process agent provider without restarting the server."""
    try:
        provider_settings = settings.model_copy(update={"llm": body.provider})
        state["agent"] = build_agent(provider_settings, state["layer"], state["store"])
        state["provider"] = body.provider
        state["provider_error"] = None
    except AppError as exc:
        state["provider_error"] = str(exc)
        raise
    return health()


@app.post("/api/users/{user_id}/undo")
def undo(user_id: str) -> dict:
    _user(user_id)
    if state["store"].undo(user_id) is None:
        raise HTTPException(409, "Nothing to undo.")
    return _view(user_id)


@app.post("/api/users/{user_id}/reset")
def reset(user_id: str) -> dict:
    _user(user_id)
    store = state["store"]
    store.delete(user_id)
    seed_dashboards(state["layer"], store, only_missing=True)
    return _view(user_id)


@app.post("/api/users/{user_id}/query")
def query(user_id: str, body: SemanticQuery) -> dict:
    """Run one semantic query as this user (what the agent's run_semantic_query does)."""
    return state["layer"].run(body, _user(user_id)).to_dict()


@app.get("/api/users/{user_id}/analysis-options")
def analysis_options(user_id: str) -> dict:
    user = _user(user_id)
    layer = state["layer"]
    metrics = []
    for name, metric in layer.model.metrics.items():
        if metric.type != "sum":
            continue
        try:
            layer.compile(SemanticQuery(metrics=[name]), user)
        except AccessDeniedError:
            continue
        metrics.append(
            {
                "name": name,
                "label": metric.label,
                "format": metric.format,
                "dimensions": layer.model.dimensions_for(name),
            }
        )
    return {
        "metrics": metrics,
        "dimensions": layer.model.catalog()["dimensions"],
        "access": user.access_summary(),
    }


@app.get("/api/users/{user_id}/dimensions/{dimension}/values")
def dimension_values(user_id: str, dimension: str) -> list[str]:
    return state["layer"].dimension_values(dimension, _user(user_id))


@app.post("/api/users/{user_id}/analysis")
def analysis(user_id: str, body: AnalysisRequest) -> dict:
    return analyze_metric(state["layer"], _user(user_id), body)


class DashboardEdit(Strict):
    ops: list[PatchOp] = Field(min_length=1, max_length=30)
    expected_dashboard: Dashboard


def _prepare_edit(user_id: str, body: DashboardEdit):
    user = _user(user_id)
    record = state["store"].load(user_id)
    if record is None:
        raise HTTPException(404, "No dashboard yet.")
    if record.dashboard != body.expected_dashboard:
        raise ConflictError("Dashboard changed since preview. Reload and preview again.")
    try:
        spec, changes = apply_patch(record.dashboard, body.ops)
    except ValueError as exc:
        raise HTTPException(422, "The edit would create an invalid dashboard.") from exc
    validate_spec(spec, state["layer"], user)
    return user, spec, changes


@app.post("/api/users/{user_id}/dashboard/preview")
def preview_dashboard(user_id: str, body: DashboardEdit) -> dict:
    user, spec, changes = _prepare_edit(user_id, body)
    widgets = render(spec, state["layer"], user)
    return {
        "dashboard": spec.model_dump(mode="json"),
        "changes": changes,
        "widgets": widgets,
        "warnings": list(
            dict.fromkeys(
                note
                for item in widgets
                for note in item.get("data", {}).get("notes", [])
                if note.startswith("Not filtered") or "partial" in note
            )
        ),
    }


@app.patch("/api/users/{user_id}/dashboard")
def edit_dashboard(user_id: str, body: DashboardEdit) -> dict:
    _, spec, changes = _prepare_edit(user_id, body)
    state["store"].save(
        user_id, spec, "Dashboard controls", changes, expected=body.expected_dashboard
    )
    return _view(user_id)
