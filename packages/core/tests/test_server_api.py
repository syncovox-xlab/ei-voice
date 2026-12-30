import asyncio
import socket
from pathlib import Path

import httpx
import uvicorn
import websockets
from ei_core import CoreHub, create_app
from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ControlAction,
    ControlCommandPayload,
    ErrorPayload,
    EventPriority,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    RepairInjectionPayload,
    RobotStateSnapshot,
    SpeechEventPayload,
    TaskSpec,
    parse_envelope,
)
from fastapi.testclient import TestClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_rest_health_state_and_capabilities() -> None:
    app = create_app(CoreHub(body_backend="sim-mock"))
    client = TestClient(app)

    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/state").json()["state"] == "IDLE"
    assert len(client.get("/api/capabilities").json()["tools"]) == 3


def test_ws_malformed_frame_returns_error_without_dropping_connection() -> None:
    app = create_app(CoreHub(body_backend="sim-mock"))
    client = TestClient(app)

    with client.websocket_connect("/ws/console") as ws:
        caps_env, _ = parse_envelope(ws.receive_text())
        assert caps_env.type == MessageType.CAPABILITIES_SYNC

        ws.send_text("not-valid-json{{{")
        err1_env, err1 = parse_envelope(ws.receive_text())
        assert err1_env.type == MessageType.ERROR
        assert isinstance(err1, ErrorPayload) and err1.code == "INVALID_ENVELOPE"

        ws.send_text('{"bad": 1}')
        err2_env, err2 = parse_envelope(ws.receive_text())
        assert err2_env.type == MessageType.ERROR
        assert isinstance(err2, ErrorPayload)

        cmd = ControlCommandPayload(
            action=ControlAction.TASK_START,
            interrupt_level=InterruptLevel.L2,
            task=TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup"),
        )
        ws.send_text(MessageEnvelope.wrap(sender="console", msg_type=MessageType.CONTROL_COMMAND, payload=cmd).model_dump_json())

        received_types = set()
        for _ in range(3):
            m, _ = parse_envelope(ws.receive_text())
            received_types.add(m.type)
        assert MessageType.CONTROL_COMMAND in received_types
        assert MessageType.FSM_TRANSITION in received_types
        assert MessageType.LATENCY_SPAN in received_types


def test_ws_voice_receives_repair_injection_and_runtime_recorder(tmp_path: Path) -> None:
    asyncio.run(_run_ws_voice_and_recorder(tmp_path))


async def _run_ws_voice_and_recorder(tmp_path: Path) -> None:
    port = _free_port()
    hub = CoreHub(body_backend="sim-mock", replays_dir=tmp_path)
    config = uvicorn.Config(create_app(hub), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)

    base_http = f"http://127.0.0.1:{port}"
    base_ws = f"ws://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(base_url=base_http) as http:
            r_start = await http.post(
                "/api/recorder/start",
                json={"session_id": "live_rec_01", "title": "Live Test", "scenario": "Hero-B"},
            )
            assert r_start.status_code == 200

            async with (
                websockets.connect(f"{base_ws}/ws/voice") as ws_voice,
                websockets.connect(f"{base_ws}/ws/body") as ws_body,
            ):
                caps_env, _ = parse_envelope(await asyncio.wait_for(ws_voice.recv(), timeout=3.0))
                assert caps_env.type == MessageType.CAPABILITIES_SYNC

                start_cmd = ControlCommandPayload(
                    action=ControlAction.TASK_START,
                    interrupt_level=InterruptLevel.L2,
                    task=TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup"),
                )
                await ws_voice.send(
                    MessageEnvelope.wrap(sender="voice", msg_type=MessageType.CONTROL_COMMAND, payload=start_cmd).model_dump_json()
                )
                body_cmd_env, _ = parse_envelope(await asyncio.wait_for(ws_body.recv(), timeout=3.0))
                assert body_cmd_env.command_epoch == 1

                speech_env = MessageEnvelope.wrap(
                    sender="voice",
                    msg_type=MessageType.SPEECH_EVENT,
                    payload=SpeechEventPayload(speaker="ai", text="好的，我现在把红色水杯稳稳", is_final=False),
                    command_epoch=1,
                )
                await ws_voice.send(speech_env.model_dump_json())
                await asyncio.sleep(0.02)

                slip_evt = BodyEventPayload(
                    event_id="evt_slip_live",
                    priority=EventPriority.P0,
                    code=BodyEventCode.OBJECT_SLIP,
                    recoverable=True,
                    robot_state=RobotStateSnapshot(
                        fsm_phase="HOVER_AFTER_SLIP",
                        chunk_index=12,
                        chunk_total=32,
                        gripper_holding=False,
                    ),
                )
                await ws_body.send(
                    MessageEnvelope.wrap(
                        sender="sim-mock",
                        msg_type=MessageType.BODY_EVENT,
                        payload=slip_evt,
                        command_epoch=1,
                    ).model_dump_json()
                )

                repair_env, repair_payload = parse_envelope(await asyncio.wait_for(ws_voice.recv(), timeout=3.0))
                assert repair_env.type == MessageType.REPAIR_INJECTION
                assert isinstance(repair_payload, RepairInjectionPayload)
                assert "稳稳" in repair_payload.tts_abort.spoken_so_far

            r_stop = await http.post("/api/recorder/stop")
            assert r_stop.status_code == 200
            r_bundle = await http.get("/api/replays/live_rec_01")
            assert r_bundle.status_code == 200
            bundle = r_bundle.json()
            assert bundle["manifest"]["session_id"] == "live_rec_01"
            assert len(bundle["events"]) >= 4
    finally:
        server.should_exit = True
        await server_task


def test_replay_path_traversal_rejected(tmp_path: Path) -> None:
    hub = CoreHub(body_backend="sim-mock", replays_dir=tmp_path)
    client = TestClient(create_app(hub))

    for bad_id in ("..%2Fetc", "..", ".hidden", "foo..bar"):
        resp = client.get(f"/api/replays/{bad_id}")
        assert resp.status_code in (400, 404)
