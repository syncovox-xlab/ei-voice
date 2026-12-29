from fastapi.testclient import TestClient

from ei_protocol import (
    ControlAction,
    ControlCommandPayload,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    TaskSpec,
    parse_envelope,
)

from ei_core import CoreHub, create_app


def test_rest_health_state_and_capabilities() -> None:
    app = create_app(CoreHub(body_backend="sim-mock"))
    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    assert r_state.json()["state"] == "IDLE"

    r_caps = client.get("/api/capabilities")
    assert r_caps.status_code == 200
    assert len(r_caps.json()["tools"]) == 3


def test_ws_console_receives_capabilities_and_dispatches_task() -> None:
    app = create_app(CoreHub(body_backend="sim-mock"))
    client = TestClient(app)

    with client.websocket_connect("/ws/console") as ws:
        # Initial handshake: CAPABILITIES_SYNC
        raw_caps = ws.receive_text()
        env_caps, _ = parse_envelope(raw_caps)
        assert env_caps.type == MessageType.CAPABILITIES_SYNC

        # Send L2 TASK_START from console
        cmd = ControlCommandPayload(
            action=ControlAction.TASK_START,
            interrupt_level=InterruptLevel.L2,
            task=TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup"),
        )
        env = MessageEnvelope.wrap(sender="console", msg_type=MessageType.CONTROL_COMMAND, payload=cmd)
        ws.send_text(env.model_dump_json())

        # Console receives echoed CONTROL_COMMAND + FSM_TRANSITION
        msg1, _ = parse_envelope(ws.receive_text())
        msg2, _ = parse_envelope(ws.receive_text())
        types = {msg1.type, msg2.type}
        assert types == {MessageType.CONTROL_COMMAND, MessageType.FSM_TRANSITION}
