from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ei_protocol import (
    BodyEventPayload,
    CapabilitiesSyncPayload,
    ControlAction,
    ControlCommandPayload,
    ErrorPayload,
    FsmState,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    SpeechEventPayload,
    SupportedFeatures,
    ToolDefinition,
    parse_envelope,
)

from .arbiter import DualSourceArbiter
from .duplexa_adapter import JepaDuplexaAdapter
from .recorder import SessionRecorder, export_replay_bundle, load_replay

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class StartRecordingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)
    title: str = ""
    scenario: str = ""
    llm_provider: str | None = None
    llm_model: str | None = None


def _validate_session_dir(replays_dir: Path, session_id: str) -> Path:
    if not _SAFE_SESSION_ID_RE.fullmatch(session_id) or ".." in session_id:
        raise HTTPException(status_code=400, detail="Invalid session_id format")
    root_resolved = replays_dir.resolve()
    target_resolved = (replays_dir / session_id).resolve()
    if not target_resolved.is_relative_to(root_resolved) or target_resolved == root_resolved:
        raise HTTPException(status_code=400, detail="Invalid session_id path")
    return target_resolved


def default_capabilities(body_backend: str = "sim-mock") -> CapabilitiesSyncPayload:
    return CapabilitiesSyncPayload(
        body_backend=body_backend,
        supported_features=SupportedFeatures(
            emotion_modulation=True,
            fault_injection=True,
            exact_tts_watermark=True,
        ),
        scene_objects=["red_cup", "medicine_box", "blue_bowl"],
        tools=[
            ToolDefinition(
                name="arm_execute_task",
                description="Start or preempt a manipulation task (L2 if busy).",
                parameters={
                    "type": "object",
                    "properties": {
                        "skill": {"type": "string", "enum": ["pick_and_place", "hand_over", "put_down"]},
                        "target": {"type": "string"},
                        "instruction": {"type": "string"},
                    },
                    "required": ["skill", "instruction"],
                },
            ),
            ToolDefinition(
                name="arm_modulate",
                description="Adjust speed or compliance of the ongoing task without interrupting it (L1).",
                parameters={
                    "type": "object",
                    "properties": {
                        "speed_scale": {"type": "number", "minimum": 0.2, "maximum": 1.5},
                        "compliance": {"type": "string", "enum": ["SOFT", "NORMAL", "FIRM"]},
                    },
                },
            ),
            ToolDefinition(
                name="arm_estop",
                description="Immediately stop and hold the robotic arm (L3).",
                parameters={"type": "object", "properties": {"reason": {"type": "string"}}},
            ),
        ],
    )


class CoreHub:
    """In-memory connection hub routing control/events across Console, Voice Brain, and Body Microservice."""

    def __init__(self, body_backend: str = "sim-mock", replays_dir: Path | None = None) -> None:
        self.arbiter = DualSourceArbiter()
        self.duplexa = JepaDuplexaAdapter(self.arbiter)
        self.body_backend = body_backend
        env_dir = os.environ.get("EI_REPLAYS_DIR")
        self.replays_dir = replays_dir or (Path(env_dir) if env_dir else None)
        self.recorder: SessionRecorder | None = None
        self.console_clients: set[WebSocket] = set()
        self.voice_clients: set[WebSocket] = set()
        self.body_clients: set[WebSocket] = set()

    def record_envelope(self, envelope: MessageEnvelope) -> None:
        if self.recorder is not None:
            self.recorder.record(envelope)

    def start_recording(self, req: StartRecordingRequest) -> dict[str, Any]:
        if self.replays_dir is None:
            raise HTTPException(status_code=400, detail="replays_dir is not configured on CoreHub")
        target = _validate_session_dir(self.replays_dir, req.session_id)
        if self.recorder is not None:
            self.recorder.finalize()
        self.recorder = SessionRecorder(
            target,
            session_id=req.session_id,
            title=req.title,
            scenario=req.scenario,
            body_backend=self.body_backend,
            llm_provider=req.llm_provider,
            llm_model=req.llm_model,
        )
        return self.recorder.manifest.model_dump(mode="json")

    def stop_recording(self) -> dict[str, Any]:
        if self.recorder is None:
            raise HTTPException(status_code=400, detail="No active recording session")
        manifest = self.recorder.finalize()
        self.recorder = None
        return manifest.model_dump(mode="json")

    async def send_error(self, websocket: WebSocket, code: str, message: str, raw: str = "") -> None:
        err_env = MessageEnvelope.wrap(
            sender="ei_core",
            msg_type=MessageType.ERROR,
            payload=ErrorPayload(code=code, message=message, raw_excerpt=raw[:160] if raw else None),
            command_epoch=self.arbiter.fsm.command_epoch,
            seq=self.arbiter.fsm.next_seq(),
        )
        try:
            await websocket.send_text(err_env.model_dump_json())
        except Exception:
            pass

    async def broadcast(self, clients: set[WebSocket], envelope: MessageEnvelope) -> None:
        payload = envelope.model_dump_json()
        dead: list[WebSocket] = []
        for ws in list(clients):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    async def dispatch_result(
        self,
        to_body: list[MessageEnvelope],
        to_voice: list[MessageEnvelope],
        telemetry: list[MessageEnvelope],
    ) -> None:
        for env in telemetry:
            self.record_envelope(env)
            await self.broadcast(self.console_clients, env)
        for env in to_body:
            self.record_envelope(env)
            await self.broadcast(self.body_clients, env)
            await self.broadcast(self.console_clients, env)
        for env in to_voice:
            self.record_envelope(env)
            await self.broadcast(self.voice_clients, env)
            await self.broadcast(self.console_clients, env)

    async def handle_control_frame(self, env: MessageEnvelope, payload: ControlCommandPayload) -> None:
        if payload.action == ControlAction.FAULT_INJECT:
            if (
                self.arbiter.fsm.state == FsmState.IDLE
                and payload.fault_inject is not None
                and payload.fault_inject.fault_code.value in ("OBJECT_SLIP", "GRASP_MISS")
            ):
                return
            stamped = env.model_copy(update={"command_epoch": self.arbiter.fsm.command_epoch})
            self.record_envelope(stamped)
            await self.broadcast(self.body_clients, stamped)
            await self.broadcast(self.console_clients, stamped)
            return

        if payload.action == ControlAction.RESUME:
            res = self.arbiter.handle_resume(
                source_path=payload.source_path,
                reason=payload.reason or "RESUME",
                turn_id=env.turn_id,
            )
            await self.dispatch_result(res.to_body, res.to_voice, res.telemetry)
            return

        level = payload.interrupt_level or (
            InterruptLevel.L3
            if payload.action == ControlAction.ESTOP
            else InterruptLevel.L1
            if payload.action == ControlAction.TASK_MODULATE
            else InterruptLevel.L2
        )
        res = self.arbiter.handle_user_command(
            interrupt_level=level,
            source_path=payload.source_path,
            task=payload.task,
            modulation=payload.modulation,
            reason=payload.reason,
            turn_id=env.turn_id,
            meta=env.meta,
        )
        await self.dispatch_result(res.to_body, res.to_voice, res.telemetry)


def create_app(hub: CoreHub | None = None) -> FastAPI:
    core_hub = hub or CoreHub()
    app = FastAPI(title="ei-voice Core Middleware", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.hub = core_hub

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "body_backend": core_hub.body_backend,
            "recording": core_hub.recorder.manifest.session_id if core_hub.recorder else None,
            "connected": {
                "console": len(core_hub.console_clients),
                "voice": len(core_hub.voice_clients),
                "body": len(core_hub.body_clients),
            },
        }

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        snap = core_hub.arbiter.fsm.snapshot()
        return {
            "state": snap.state.value,
            "command_epoch": snap.command_epoch,
            "active_task": snap.active_task.model_dump(mode="json") if snap.active_task else None,
            "pending_task": snap.pending_task.model_dump(mode="json") if snap.pending_task else None,
            "gripper_holding": snap.gripper_holding,
            "retry_count": snap.retry_count,
            "speed_scale": core_hub.arbiter.current_speed_scale,
        }

    @app.get("/api/capabilities")
    async def get_capabilities() -> dict[str, Any]:
        return default_capabilities(core_hub.body_backend).model_dump(mode="json")

    @app.post("/api/recorder/start")
    async def start_recorder(req: StartRecordingRequest) -> dict[str, Any]:
        return core_hub.start_recording(req)

    @app.post("/api/recorder/stop")
    async def stop_recorder() -> dict[str, Any]:
        return core_hub.stop_recording()

    @app.get("/api/replays")
    async def list_replays() -> list[dict[str, Any]]:
        if core_hub.replays_dir is None or not core_hub.replays_dir.exists():
            return []
        items: list[dict[str, Any]] = []
        for child in sorted(core_hub.replays_dir.iterdir()):
            if child.is_dir() and (child / "manifest.json").exists():
                manifest, _ = load_replay(child)
                items.append(manifest.model_dump(mode="json"))
        return items

    @app.get("/api/replays/{session_id}")
    async def get_replay(session_id: str) -> dict[str, Any]:
        if core_hub.replays_dir is None:
            raise HTTPException(status_code=404, detail="Replays directory not configured")
        target = _validate_session_dir(core_hub.replays_dir, session_id)
        if not target.is_dir() or not (target / "manifest.json").exists():
            raise HTTPException(status_code=404, detail=f"Replay {session_id} not found")
        return export_replay_bundle(target)

    async def _send_capabilities(websocket: WebSocket) -> None:
        caps_env = MessageEnvelope.wrap(
            sender="ei_core",
            msg_type=MessageType.CAPABILITIES_SYNC,
            payload=default_capabilities(core_hub.body_backend),
            command_epoch=core_hub.arbiter.fsm.command_epoch,
            seq=core_hub.arbiter.fsm.next_seq(),
        )
        await websocket.send_text(caps_env.model_dump_json())

    @app.websocket("/ws/console")
    async def ws_console(websocket: WebSocket) -> None:
        await websocket.accept()
        core_hub.console_clients.add(websocket)
        try:
            await _send_capabilities(websocket)
            while True:
                raw = await websocket.receive_text()
                try:
                    env, payload = parse_envelope(raw)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    await core_hub.send_error(websocket, "INVALID_ENVELOPE", str(exc), raw)
                    continue
                if isinstance(payload, ControlCommandPayload):
                    await core_hub.handle_control_frame(env, payload)
                elif isinstance(payload, SpeechEventPayload):
                    core_hub.record_envelope(env)
                    await core_hub.broadcast(core_hub.console_clients, env)
        except WebSocketDisconnect:
            pass
        finally:
            core_hub.console_clients.discard(websocket)

    @app.websocket("/ws/voice")
    async def ws_voice(websocket: WebSocket) -> None:
        await websocket.accept()
        core_hub.voice_clients.add(websocket)
        try:
            await _send_capabilities(websocket)
            while True:
                raw = await websocket.receive_text()
                try:
                    env, payload = parse_envelope(raw)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    await core_hub.send_error(websocket, "INVALID_ENVELOPE", str(exc), raw)
                    continue
                if isinstance(payload, ControlCommandPayload):
                    await core_hub.handle_control_frame(env, payload)
                elif isinstance(payload, SpeechEventPayload):
                    if payload.speaker == "ai":
                        core_hub.duplexa.speech.speaking = not payload.is_final
                        core_hub.duplexa.speech.spoken_so_far = payload.text
                        if not core_hub.duplexa.speech.planned_text:
                            core_hub.duplexa.speech.planned_text = payload.text
                    core_hub.record_envelope(env)
                    await core_hub.broadcast(core_hub.console_clients, env)
        except WebSocketDisconnect:
            pass
        finally:
            core_hub.voice_clients.discard(websocket)

    @app.websocket("/ws/body")
    async def ws_body(websocket: WebSocket) -> None:
        await websocket.accept()
        core_hub.body_clients.add(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    env, payload = parse_envelope(raw)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    await core_hub.send_error(websocket, "INVALID_ENVELOPE", str(exc), raw)
                    continue
                if isinstance(payload, BodyEventPayload):
                    core_hub.record_envelope(env)
                    await core_hub.broadcast(core_hub.console_clients, env)
                    res = core_hub.arbiter.handle_body_event(env, payload, speech=core_hub.duplexa.speech)
                    await core_hub.dispatch_result(res.to_body, res.to_voice, res.telemetry)
        except WebSocketDisconnect:
            pass
        finally:
            core_hub.body_clients.discard(websocket)

    return app
