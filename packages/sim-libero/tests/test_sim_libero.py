from ei_core import ActiveSpeechState, DualSourceArbiter
from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ComplianceLevel,
    ControlAction,
    ControlCommandPayload,
    EventPriority,
    FaultInjectSpec,
    FsmState,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    MotionModulation,
    RecoveryAction,
    RepairInjectionPayload,
    RetractMode,
    SourcePath,
    TaskSpec,
    WatermarkSource,
)

from ei_sim_libero import (
    HeadlessLiberoRunner,
    LiberoObservation,
    LiberoSimConfig,
    PhysicalFaultMonitor,
    TrajectorySmoother,
)


def _deliver(runner: HeadlessLiberoRunner, arb: DualSourceArbiter, envelopes: list[MessageEnvelope], speech=None):
    voice_out = []
    for env in envelopes:
        cmd = env.typed_payload()
        assert isinstance(cmd, ControlCommandPayload)
        for be_env in runner.apply_command(env, cmd):
            be = be_env.typed_payload()
            assert isinstance(be, BodyEventPayload)
            res = arb.handle_body_event(be_env, be, speech=speech)
            voice_out.extend(res.to_voice)
    return voice_out


def test_trajectory_smoother_speed_scaling_and_safe_put_down() -> None:
    smoother = TrajectorySmoother(table_safe_z=0.08)
    retract = smoother.build_retract_chunk(
        current_ee=(0.14, -0.10, 0.26),
        retract_mode=RetractMode.PUT_DOWN_AND_RELEASE,
        gripper_holding=True,
    )
    smoother.load_chunk(retract, retracting=True)
    smoother.set_speed_scale(0.5)

    saw_release_at_table = False
    for _ in range(30):
        step, done = smoother.next_step()
        assert step is not None
        if step.phase == "RELEASING":
            assert abs(step.target_ee_xyz[2] - 0.08) < 1e-3
            assert not step.gripper_closed
            saw_release_at_table = True
        if done:
            break
    assert saw_release_at_table


def test_physical_fault_monitor_collision_slip_and_debounce() -> None:
    mon = PhysicalFaultMonitor(LiberoSimConfig(collision_force_threshold_n=15.0, fault_debounce_ms=1500.0))

    # 1. Establish holding state during LIFTING
    assert mon.inspect(LiberoObservation(ee_pos_xyz=(0.1, 0.0, 0.2), gripper_holding=True), phase="LIFTING", now_ms=100.0) is None
    # 2. Sudden loss of holding -> P0 OBJECT_SLIP
    slip = mon.inspect(LiberoObservation(ee_pos_xyz=(0.1, 0.0, 0.22), gripper_holding=False), phase="LIFTING", now_ms=150.0)
    assert slip is not None and slip.code == BodyEventCode.OBJECT_SLIP and slip.priority == EventPriority.P0
    # 3. Collision spike -> P0 COLLISION_DETECTED (unrecoverable)
    col = mon.inspect(LiberoObservation(ee_pos_xyz=(0.1, 0.0, 0.22), contact_force_n=18.2), phase="LIFTING", now_ms=200.0)
    assert col is not None and col.code == BodyEventCode.COLLISION_DETECTED and not col.recoverable
    # 4. Duplicate collision within 1500ms cooldown -> debounced
    assert mon.inspect(LiberoObservation(ee_pos_xyz=(0.1, 0.0, 0.22), contact_force_n=19.0), phase="LIFTING", now_ms=400.0) is None


def test_libero_runner_e2e_hero_a_b_c_with_arbiter() -> None:
    arb = DualSourceArbiter()
    runner = HeadlessLiberoRunner(LiberoSimConfig(backend="dry-run", policy="primitive", p2_emit_interval_steps=2))

    cup = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    med = TaskSpec(task_id="t_med", skill="pick_and_place", instruction="pick medicine box", target_hint="medicine_box")

    # Hero-C + Hero-A: Start cup, slow down (L1), lift cup, then L2 preempt -> put down safely -> grab medicine_box
    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup)
    _deliver(runner, arb, r1.to_body)
    assert arb.fsm.state == FsmState.EXECUTING

    r_l1 = arb.handle_user_command(
        interrupt_level=InterruptLevel.L1,
        modulation=MotionModulation(speed_scale=0.6, compliance=ComplianceLevel.SOFT),
    )
    _deliver(runner, arb, r_l1.to_body)
    assert runner.smoother.speed_scale == 0.6

    for _ in range(30):
        for be_env in runner.step():
            arb.handle_body_event(be_env, be_env.typed_payload())  # type: ignore[arg-type]
        if runner.obs.gripper_holding and runner.fsm_phase == "LIFTING":
            break
    assert runner.obs.gripper_holding is True

    # L2 preempt while holding -> PUT_DOWN_AND_RELEASE -> medicine_box
    r2 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=med)
    _deliver(runner, arb, r2.to_body)
    assert arb.fsm.state == FsmState.RETRACTING

    # Step until retract completes and medicine_box enters LIFTING
    for _ in range(60):
        for be_env in runner.step():
            arb.handle_body_event(be_env, be_env.typed_payload())  # type: ignore[arg-type]
        if arb.fsm.state == FsmState.EXECUTING and runner.fsm_phase == "LIFTING":
            break
    assert arb.fsm.state == FsmState.EXECUTING

    # Hero-B: Inject P0 OBJECT_SLIP -> triggers Self-Barge-in REPAIR_INJECTION
    speech = ActiveSpeechState(
        planned_text="好的，我把药盒稳稳地递给您。",
        spoken_so_far="好的，我把药盒稳稳",
        spoken_watermark_ms=920,
        watermark_source=WatermarkSource.CLIENT_PLAYER_EXACT,
        speaking=True,
    )
    fault_cmd = MessageEnvelope.wrap(
        sender="console_ui",
        msg_type=MessageType.CONTROL_COMMAND,
        payload=ControlCommandPayload(
            action=ControlAction.FAULT_INJECT,
            source_path=SourcePath.CONSOLE_UI,
            fault_inject=FaultInjectSpec(fault_code=BodyEventCode.OBJECT_SLIP),
        ),
        command_epoch=arb.fsm.command_epoch,
    )
    voice_out = _deliver(runner, arb, [fault_cmd], speech=speech)
    assert arb.fsm.state == FsmState.REPAIRING
    assert len(voice_out) == 1
    repair = voice_out[0].typed_payload()
    assert isinstance(repair, RepairInjectionPayload)
    assert repair.recovery_action_taken == RecoveryAction.HOVER_WAIT_CONFIRM
    assert "稳稳——" in repair.tts_abort.spoken_so_far
