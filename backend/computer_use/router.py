"""Local-only POC API. Hosted credentials never enter native or preview clients."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .native import NativeBridgeConfig, NativeError
from .sessions import SessionManager
from local_evidence import RecordingBridgeConfig

router = APIRouter(prefix="/computer-use", tags=["Computer Use POC"])
manager = SessionManager()


class WindowSelection(BaseModel):
    id: str
    pid: int
    bounds: dict[str, float]


class StartSession(BaseModel):
    bridge: NativeBridgeConfig
    window: WindowSelection
    instruction: str = Field(min_length=1, max_length=20000)
    max_turns: int = Field(default=60, ge=1, le=200)
    recording_bridge: RecordingBridgeConfig | None = None
    owner_id: str = Field(default="local", min_length=1, max_length=200)


class Control(BaseModel):
    command: Literal["pause", "resume", "stop", "message", "answer"]
    text: str = Field(default="", max_length=20000)


def bearer(request: Request) -> str:
    value = request.headers.get("authorization", "")
    return value[7:] if value.lower().startswith("bearer ") else ""


def failure(exc: Exception):
    if isinstance(exc, NativeError):
        raise HTTPException(status_code=404 if exc.code == "not_found" else 409 if exc.code == "busy" else 400, detail=str(exc))
    raise HTTPException(status_code=400, detail=str(exc))


@router.post("/sessions")
async def create_session(body: StartSession, request: Request):
    try:
        session = await manager.create(bridge=body.bridge, window=body.window.model_dump(),
            instruction=body.instruction, cloud_token=bearer(request) or None, max_turns=body.max_turns,
            recording_bridge=body.recording_bridge, owner_id=body.owner_id)
        return {**session.public(), "control_token": session.token}
    except Exception as exc:
        failure(exc)


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, request: Request, preview: bool = False):
    try:
        from execution_engine import previews, get_preview
        if session_id in previews:
            return await get_preview(session_id, bearer(request)).snapshot()
        result = manager.get(session_id, bearer(request)).public()
        return {key: result[key] for key in ("id", "status", "phase", "window", "frame")} if preview else result
    except Exception as exc:
        failure(exc)


@router.post("/sessions/{session_id}/control")
async def control_session(session_id: str, body: Control, request: Request):
    try:
        from execution_engine import previews, get_preview
        if session_id in previews:
            engine = get_preview(session_id, bearer(request))
            await engine.control(body.command)
            return await engine.snapshot()
        session = manager.get(session_id, bearer(request))
        await manager.control(session, body.command, body.text)
        return session.public()
    except Exception as exc:
        failure(exc)
