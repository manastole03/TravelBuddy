"""HTTP API."""

import uuid
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.agents.state import Context
from src.api.calendar import to_ics
from src.api.sessions import client_ip, owner_of
from src.core.settings import get_settings

router = APIRouter(prefix="/api")
Owner = Annotated[str, Depends(owner_of)]


class RunRequest(BaseModel):
    """A message for a new or existing trip, or a request to resume an unfinished run."""

    message: str = Field(default="", max_length=8000)
    trip_id: str | None = Field(default=None, max_length=64)
    resume: bool = False


class KeyRequest(BaseModel):
    groq_api_key: str = Field(min_length=8, max_length=300)


class ShareRequest(BaseModel):
    shared: bool


def _secret(value) -> str | None:
    return value.get_secret_value() if value else None


def _config(request: Request, owner: str) -> dict:
    settings = get_settings()
    own_key = request.app.state.keys.get(owner)
    source = "session" if own_key else "server" if settings.groq_api_key else None
    return {
        "ready": source is not None,
        "key_source": source,
        "models": {"chat": settings.groq_model, "planner": settings.groq_planner_model},
        "web_search": settings.tavily_api_key is not None,
        "airline_lookup": settings.aviationstack_api_key is not None,
        "saves_trips": request.app.state.persistent,
        "max_message_chars": settings.max_message_chars,
    }


async def _limit(request: Request, owner: str, action: str, limit: int) -> None:
    """Limit by session and by address, since a session is free to recreate."""
    window, cache = get_settings().rate_window_seconds, request.app.state.web.cache
    for who, cap in ((owner, limit), (client_ip(request), limit * 3)):
        if not await cache.allow(f"{action}:{who}", cap, window):
            raise HTTPException(
                429, "Too many requests. Please wait a few minutes.", {"Retry-After": str(window)}
            )


def _view(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "share_token": row["share_token"],
        "updated_at": row["updated_at"],
        "plan": None,
        "messages": [],
        "resumable": False,
        **row["snapshot"],
    }


async def _owned_trip(request: Request, trip_id: str, owner: str) -> dict:
    row = await request.app.state.trips.get(trip_id, owner)
    if not row:
        raise HTTPException(404, "That trip doesn't exist, or belongs to another browser.")
    return row


# ---- settings


@router.get("/config")
async def read_config(request: Request, owner: Owner):
    return _config(request, owner)


@router.put("/config/key")
async def save_key(request: Request, body: KeyRequest, owner: Owner):
    await _limit(request, owner, "key", 10)
    key = body.groq_api_key.strip()
    base = get_settings().groq_base_url or "https://api.groq.com"
    try:
        reply = await request.app.state.web.client.get(
            f"{base}/openai/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=10
        )
    except (httpx.HTTPError, UnicodeEncodeError) as error:
        raise HTTPException(502, "Couldn't check the key with Groq. Try again.") from error
    if reply.status_code in (400, 401, 403):
        raise HTTPException(422, "Groq rejected this key.")
    if reply.is_error:
        raise HTTPException(502, "Groq couldn't check the key right now. Try again.")
    request.app.state.keys.set(owner, key)
    return _config(request, owner)


@router.delete("/config/key")
async def forget_key(request: Request, owner: Owner):
    request.app.state.keys.clear(owner)
    return _config(request, owner)


# ---- runs


@router.post("/runs")
async def run(request: Request, response: Response, body: RunRequest, owner: Owner):
    settings, state = get_settings(), request.app.state
    message = body.message.strip()
    if not body.resume and not message:
        raise HTTPException(422, "Write a message first.")
    if len(message) > settings.max_message_chars:
        raise HTTPException(422, f"Keep it under {settings.max_message_chars} characters.")
    if body.resume and not body.trip_id:
        raise HTTPException(422, "Nothing to resume.")
    api_key = state.keys.get(owner) or _secret(settings.groq_api_key)
    if not api_key:
        raise HTTPException(428, "Add a Groq API key in Settings to start planning.")

    trip_id = body.trip_id
    if trip_id:
        trip = await _owned_trip(request, trip_id, owner)
        if body.resume and not trip["snapshot"].get("resumable"):
            raise HTTPException(409, "There is nothing left to resume. Send a new message.")
    await _limit(request, owner, "run", settings.runs_per_window)
    if not trip_id:
        trip_id = uuid.uuid4().hex
        await state.trips.create(trip_id, owner, message[:80])
    if not state.runner.reserve(trip_id):
        raise HTTPException(409, "This trip is already being worked on.")

    context = Context(
        groq_api_key=api_key,
        web=state.web,
        tavily_api_key=_secret(settings.tavily_api_key),
        aviationstack_api_key=_secret(settings.aviationstack_api_key),
    )
    stream = StreamingResponse(
        state.runner.stream(trip_id, None if body.resume else message, context),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
    # Returning our own response skips the injected one, so carry its cookie over.
    for cookie in response.headers.getlist("set-cookie"):
        stream.headers.append("set-cookie", cookie)
    return stream


# ---- trips


@router.get("/trips")
async def list_trips(request: Request, owner: Owner):
    return await request.app.state.trips.list(owner)


@router.get("/trips/{trip_id}")
async def read_trip(request: Request, trip_id: str, owner: Owner):
    return _view(await _owned_trip(request, trip_id, owner))


@router.delete("/trips/{trip_id}", status_code=204)
async def delete_trip(request: Request, trip_id: str, owner: Owner):
    if request.app.state.runner.is_active(trip_id):
        raise HTTPException(409, "Stop the current run before deleting this trip.")
    if not await request.app.state.trips.delete(trip_id, owner):
        raise HTTPException(404, "That trip doesn't exist.")
    await request.app.state.checkpointer.adelete_thread(trip_id)


@router.put("/trips/{trip_id}/share")
async def share_trip(request: Request, trip_id: str, body: ShareRequest, owner: Owner):
    await _owned_trip(request, trip_id, owner)
    return {"share_token": await request.app.state.trips.set_shared(trip_id, owner, body.shared)}


def _calendar(row: dict) -> Response:
    plan = row["snapshot"].get("plan")
    if not plan:
        raise HTTPException(404, "This trip has no plan yet.")
    return Response(
        to_ics(row["id"], plan),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="trip.ics"'},
    )


@router.get("/trips/{trip_id}/calendar.ics")
async def trip_calendar(request: Request, trip_id: str, owner: Owner):
    return _calendar(await _owned_trip(request, trip_id, owner))


# ---- shared links: read-only, and without the conversation


async def _shared_trip(request: Request, token: str) -> dict:
    row = await request.app.state.trips.by_token(token)
    if not row or not row["snapshot"].get("plan"):
        raise HTTPException(404, "This link is no longer shared.")
    return row


@router.get("/shared/{token}")
async def read_shared(request: Request, token: str):
    row = await _shared_trip(request, token)
    return {"title": row["title"], "plan": row["snapshot"]["plan"]}


@router.get("/shared/{token}/calendar.ics")
async def shared_calendar(request: Request, token: str):
    return _calendar(await _shared_trip(request, token))
