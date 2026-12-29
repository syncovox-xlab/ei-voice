from ei_core import ActiveSpeechState, DualSourceArbiter
from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ComplianceLevel,
    ControlCommandPayload,
    EventPriority,
    FsmState,
    InterruptLevel,
    MotionModulation,
    RecoveryAction,
    RepairInjectionPayload,
    TaskSpec,
    WatermarkSource,
)

from ei_sim_mock import MockArmEngine


def _deliver_to_sim(sim: MockArmEngine, arbiter: DualSourceArbiter, envelopes: list, speech: ActiveSpeechState | None = None):
    voice_out = []
    for env in envelopes:
        cmd = env.typed_payload()
        assert isinstance(cmd, ControlCommandPayload)
        body_events = sim.apply_command(env, cmd)
        for be_env in body_events:
            be = be_env.typed_payload()
            assert isinstance(be, BodyEventPayload)
            res = arbiter.handle_body_event(be_env, be, speech=speech)
            voice_out.extend(res.to_voice)
    return voice_out


def test_e2e_hero_a_l2_preempt_and_complete_new_target() -> None:
    arb = DualSourceArbiter()
    sim = MockArmEngine(p2_emit_interval_steps=2)

    cup = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    med = TaskSpec(task_id="t_med", skill="pick_and_place", instruction="pick medicine box", target_hint="medicine_box")

    # 1. Start cup task
    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup)
    _deliver_to_sim(sim, arb, r1.to_body)
    assert arb.fsm.state == FsmState.EXECUTING

    # 2. Step halfway until LIFTING (holding cup)
    for _ in range(18):
        for be_env in sim.step():
            arb.handle_body_event(be_env, be_env.typed_payload())
    assert sim.gripper_holding is True

    # 3. L2 interrupt -> switch to medicine_box
    r2 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=med)
    _deliver_to_sim(sim, arb, r2.to_body)
    assert arb.fsm.state == FsmState.RETRACTING
    assert sim.fsm_phase == "RETRACTING"

    # 4. Run ticks until retract completes and medicine_box finishes
    saw_retract_done = False
    saw_completed = False
    for _ in range(80):
        for be_env in sim.step():
            be = be_env.typed_payload()
            assert isinstance(be, BodyEventPayload)
            if be.code == BodyEventCode.RETRACT_DONE:
                saw_retract_done = True
            if be.code == BodyEventCode.TASK_COMPLETED:
                saw_completed = True
            arb.handle_body_event(be_env, be)
        if saw_completed:
            break

    assert saw_retract_done
    assert saw_completed
    assert arb.fsm.state == FsmState.IDLE


def test_e2e_hero_b_fault_inject_slip_self_barge_in() -> None:
    arb = DualSourceArbiter()
    sim = MockArmEngine(fault_debounce_ms=1500.0)

    cup = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup)
    _deliver_to_sim(sim, arb, r1.to_body)

    for _ in range(16):
        for be_env in sim.step():
            arb.handle_body_event(be_env, be_env.typed_payload())

    speech = ActiveSpeechState(
        planned_text="好的，我现在把红色水杯稳稳地递给您。",
        spoken_so_far="好的，我现在把红色水杯稳稳",
        spoken_watermark_ms=1180,
        watermark_source=WatermarkSource.CLIENT_PLAYER_EXACT,
        speaking=True,
    )
    fault_envs = sim.inject_fault(BodyEventCode.OBJECT_SLIP, now_ms=5000.0)
    assert len(fault_envs) == 1
    assert sim.gripper_holding is False

    # Debounce blocks immediate duplicate fault
    assert sim.inject_fault(BodyEventCode.OBJECT_SLIP, now_ms=5100.0) == []

    # Feed P0 slip to arbiter -> triggers Self-Barge-in REPAIR_INJECTION
    be = fault_envs[0].typed_payload()
    assert isinstance(be, BodyEventPayload) and be.priority == EventPriority.P0
    res = arb.handle_body_event(fault_envs[0], be, speech=speech, now_ms=5000.0)
    assert res.accepted
    assert arb.fsm.state == FsmState.REPAIRING
    repair = res.to_voice[0].typed_payload()
    assert isinstance(repair, RepairInjectionPayload)
    assert repair.recovery_action_taken == RecoveryAction.HOVER_WAIT_CONFIRM
    assert "稳稳——" in repair.tts_abort.spoken_so_far


def test_e2e_hero_c_l1_speed_modulation_slows_chunk() -> None:
    arb = DualSourceArbiter()
    sim = MockArmEngine()

    cup = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup)
    _deliver_to_sim(sim, arb, r1.to_body)

    # Apply L1 speed_scale=0.5 -> takes ~64 ticks instead of 32
    r_mod = arb.handle_user_command(
        interrupt_level=InterruptLevel.L1,
        modulation=MotionModulation(speed_scale=0.5, compliance=ComplianceLevel.SOFT),
    )
    _deliver_to_sim(sim, arb, r_mod.to_body)
    assert sim.speed_scale == 0.5

    completed_at = None
    for tick in range(1, 80):
        for be_env in sim.step():
            be = be_env.typed_payload()
            if isinstance(be, BodyEventPayload) and be.code == BodyEventCode.TASK_COMPLETED:
                completed_at = tick
            arb.handle_body_event(be_env, be)
        if completed_at is not None:
            break

    assert completed_at is not None
    assert completed_at >= 60  # slowed down by ~2x
