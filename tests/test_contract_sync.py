import json
from pathlib import Path

from ei_core import DualSourceArbiter, load_replay_bundle_json
from ei_protocol import BodyEventCode, BodyEventPayload, FsmState, InterruptLevel, RetractMode, TaskSpec
from ei_protocol.export_schema import build_schema_bundle
from ei_sim_mock import MockArmEngine
from ei_sim_mock.policy_adapter import ScriptedKinematicPolicy

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_exported_protocol_schema_is_in_sync() -> None:
    schema_path = REPO_ROOT / "docs" / "protocol.schema.json"
    expected = json.dumps(build_schema_bundle(), indent=2, ensure_ascii=False) + "\n"
    assert schema_path.read_text(encoding="utf-8") == expected


def test_web_static_replay_validates_against_backend_protocol() -> None:
    replay_path = REPO_ROOT / "web" / "public" / "replays" / "hero_b_slip_repair.json"
    manifest, events = load_replay_bundle_json(replay_path)
    assert manifest.session_id == "hero_b_slip_repair"
    assert len(events) >= 10


def test_holding_l2_preempt_puts_object_on_table_before_releasing() -> None:
    arb = DualSourceArbiter()
    sim = MockArmEngine(p2_emit_interval_steps=2)

    cup = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    med = TaskSpec(task_id="t_med", skill="pick_and_place", instruction="pick medicine box", target_hint="medicine_box")

    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup)
    for env in r1.to_body:
        for be_env in sim.apply_command(env, env.typed_payload()):  # type: ignore[arg-type]
            arb.handle_body_event(be_env, be_env.typed_payload())  # type: ignore[arg-type]

    # Step until holding cup at lifted height (z > 0.20)
    for _ in range(18):
        for be_env in sim.step():
            arb.handle_body_event(be_env, be_env.typed_payload())  # type: ignore[arg-type]
    assert sim.gripper_holding is True
    assert sim.ee_pos_xyz[2] > 0.18

    # L2 preempt -> inspect generated retract waypoints: gripper NEVER opens while z > TABLE_SAFE_Z + 1e-3
    r2 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=med)
    cmd = r2.to_body[0].typed_payload()
    assert cmd.preempt_policy.retract_mode == RetractMode.PUT_DOWN_AND_RELEASE  # type: ignore[union-attr]
    for env in r2.to_body:
        sim.apply_command(env, env.typed_payload())  # type: ignore[arg-type]

    saw_release_at_table = False
    while sim.fsm_phase in ("RETRACTING", "PUTTING_DOWN", "RELEASING"):
        if sim.fsm_phase == "RELEASING":
            assert abs(sim.ee_pos_xyz[2] - ScriptedKinematicPolicy.TABLE_SAFE_Z) < 1e-3
            assert sim.gripper_holding is False
            saw_release_at_table = True
        for be_env in sim.step():
            be = be_env.typed_payload()
            assert isinstance(be, BodyEventPayload)
            arb.handle_body_event(be_env, be)
            if be.code == BodyEventCode.RETRACT_DONE:
                break
        if arb.fsm.state != FsmState.RETRACTING:
            break

    assert saw_release_at_table
    assert arb.fsm.state in (FsmState.PLANNING, FsmState.EXECUTING)
