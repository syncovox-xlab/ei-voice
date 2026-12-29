from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    CapabilitiesSyncPayload,
    ControlAction,
    ControlCommandPayload,
    FaultInjectSpec,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    MotionModulation,
    SourcePath,
    SupportedFeatures,
    TaskSpec,
    ToolDefinition,
    parse_envelope,
)

from .arbiter import DualSourceArbiter
from .duplexa_adapter import JepaDuplexaAdapter
from .recorder import load_replay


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
        self.replays_dir = replays_dir
        self.console_clients: set[WebSocket] = set()
        self.voice_clients: set[WebSocket] = set()
        self.body_clients: set[WebSocket] = set()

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

    async def dispatch_result(self, to_body: list[MessageEnvelope], to_voice: list[MessageEnvelope], telemetry: list[MessageEnvelope]) -> None:
        for env in to_body:
            await self.broadcast(self.body_clients, env)
            await self.broadcast(self.console_clients, env)
        for env in to_voice:
            await self.broadcast(self.voice_clients, env)
            await self.broadcast(self.console_clients, env)
        for env in telemetry:
            await self.broadcast(self.console_clients, env)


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
        target = core_hub.replays_dir / session_id
        if not target.is_dir() or not (target / "manifest.json").exists():
            raise HTTPException(status_code=404, detail=f"Replay {session_id} not found")
        manifest, events = load_replay(target)
        return {
            "manifest": manifest.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
        }

    @app.websocket("/ws/console")
    async def ws_console(websocket: WebSocket) -> None:
        await websocket.accept()
        core_hub.console_clients.add(websocket)
        try:
            caps_env = MessageEnvelope.wrap(
                sender="ei_core",
                msg_type=MessageType.CAPABILITIES_SYNC,
                payload=default_capabilities(core_hub.body_backend),
                command_epoch=core_hub.arbiter.fsm.command_epoch,
                seq=core_hub.arbiter.fsm.next_seq(),
            )
            await websocket.send_text(caps_env.model_dump_json())
            while True:
                raw = await websocket.receive_text()
                env, payload = parse_envelope(raw)
                if isinstance(payload, ControlCommandPayload):
                    if payload.action == ControlAction.FAULT_INJECT:
                        await core_hub.broadcast(core_hub.body_clients, env)
                        await core_hub.broadcast(core_hub.console_clients, env)
                    elif payload.action == ControlAction.RESUME:
                        res = core_hub.arbiter.handle_resume(source_path=SourcePath.CONSOLE_UI, reason=payload.reason or "Console RESUME")
                        await core_hub.dispatch_result(res.to_body, res.to_voice, res.telemetry)
                    else:
                        level = payload.interrupt_level or (
                            InterruptLevel.L3
                            if payload.action == ControlAction.ESTOP
                            else InterruptLevel.L1
                            if payload.action == ControlAction.TASK_MODULATE
                            else InterruptLevel.L2
                        )
                        res = core_hub.arbiter.handle_user_command(
                            interrupt_level=level,
                            source_path=payload.source_path,
                            task=payload.task,
                            modulation=payload.modulation,
                            reason=payload.reason,
                            turn_id=env.turn_id,
                            meta=env.meta,
                        )
                        await core_hub.dispatch_result(res.to_body, res.to_voice, res.telemetry)
        except WebSocketDisconnect:
            core_hub.console_clients.discard(websocket)

    @app.websocket("/ws/body")
    async def ws_body(websocket: WebSocket) -> None:
        await websocket.accept()
        core_hub.body_clients.add(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                env, payload = parse_envelope(raw)
                if isinstance(payload, BodyEventPayload):
                    await core_hub.broadcast(core_hub.console_clients, env)
                    res = core_hub.arbiter.handle_body_event(env, payload, speech=core_hub.duplexa.speech)
                    await core_hub.dispatch_result(res.to_body, res.to_voice, res.telemetry)
        except WebSocketDisconnect:
            core_hub.body_clients.discard(websocket)

    return app
