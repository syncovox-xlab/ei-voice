from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ComplianceLevel,
    ControlAction,
    ControlCommandPayload,
    EventPriority,
    FsmState,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    MotionModulation,
    RecoveryAction,
    RepairInjectionPayload,
    RetractMode,
    RobotStateSnapshot,
    SourcePath,
    TaskSpec,
    WatermarkSource,
)

from ei_core import ActiveSpeechState, CoreConfig, DualSourceArbiter


def _body_event(
    *,
    epoch: int,
    priority: EventPriority,
    code: BodyEventCode,
    holding: bool = False,
    recoverable: bool = True,
    chunk_total: int = 32,
) -> tuple[MessageEnvelope, BodyEventPayload]:
    payload = BodyEventPayload(
        event_id=f"evt_{code.value.lower()}",
        priority=priority,
        code=code,
        task_id="task_1",
        recoverable=recoverable,
        robot_state=RobotStateSnapshot(
            fsm_phase="LIFTING" if holding else "REACHING",
            chunk_index=10,
            chunk_total=chunk_total,
            gripper_holding=holding,
        ),
    )
    env = MessageEnvelope.wrap(
        sender="sim-mock",
        msg_type=MessageType.BODY_EVENT,
        payload=payload,
        command_epoch=epoch,
    )
    return env, payload


def test_hero_a_l2_mid_task_preempt_and_holding_safe_retract() -> None:
    arb = DualSourceArbiter()
    cup_task = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup", target_hint="red_cup")
    med_task = TaskSpec(task_id="t_med", skill="pick_and_place", instruction="pick medicine box", target_hint="medicine_box")

    # 1. Start cup task
    r1 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup_task)
    assert r1.accepted and arb.fsm.state == FsmState.PLANNING
    assert arb.fsm.command_epoch == 1

    # 2. Body reports P2 snapshot with gripper holding cup -> transitions to EXECUTING
    env_p2, evt_p2 = _body_event(epoch=1, priority=EventPriority.P2, code=BodyEventCode.PROGRESS_SNAPSHOT, holding=True)
    arb.handle_body_event(env_p2, evt_p2)
    assert arb.fsm.state == FsmState.EXECUTING
    assert arb.fsm.gripper_holding is True

    # 3. User interrupts mid-task (L2) to switch to medicine box -> MUST use HOLD_AND_LIFT since holding=True
    r2 = arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=med_task)
    assert r2.accepted and arb.fsm.state == FsmState.RETRACTING
    assert arb.fsm.command_epoch == 2
    cmd = r2.to_body[0].typed_payload()
    assert isinstance(cmd, ControlCommandPayload)
    assert cmd.action == ControlAction.TASK_PREEMPT
    assert cmd.preempt_policy is not None
    assert cmd.preempt_policy.retract_mode == RetractMode.HOLD_AND_LIFT

    # 4. Stale P0 event from old epoch=1 arrives -> MUST be dropped!
    stale_env, stale_evt = _body_event(epoch=1, priority=EventPriority.P0, code=BodyEventCode.OBJECT_SLIP)
    r_stale = arb.handle_body_event(stale_env, stale_evt)
    assert not r_stale.accepted
    assert arb.fsm.state == FsmState.RETRACTING

    # 5. Current epoch=2 RETRACT_DONE arrives -> transitions to PLANNING pending med_task
    done_env, done_evt = _body_event(epoch=2, priority=EventPriority.P1, code=BodyEventCode.RETRACT_DONE)
    r_done = arb.handle_body_event(done_env, done_evt)
    assert r_done.accepted and arb.fsm.state == FsmState.PLANNING
    assert arb.fsm.active_task is not None and arb.fsm.active_task.task_id == "t_med"


def test_hero_b_p0_slip_self_barge_in_and_reentrancy_suppression() -> None:
    arb = DualSourceArbiter(config=CoreConfig(p0_cooldown_ms=1500.0))
    cup_task = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick red cup")
    arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=cup_task)
    env_p2, evt_p2 = _body_event(epoch=1, priority=EventPriority.P2, code=BodyEventCode.PROGRESS_SNAPSHOT, holding=True)
    arb.handle_body_event(env_p2, evt_p2)

    speech = ActiveSpeechState(
        planned_text="好的，我现在把红色水杯稳稳地递给您。",
        spoken_so_far="好的，我现在把红色水杯稳稳",
        spoken_watermark_ms=1180,
        watermark_source=WatermarkSource.CLIENT_PLAYER_EXACT,
        speaking=True,
    )
    slip_env, slip_evt = _body_event(epoch=1, priority=EventPriority.P0, code=BodyEventCode.OBJECT_SLIP, recoverable=True)
    res = arb.handle_body_event(slip_env, slip_evt, speech=speech, now_ms=1000.0)
    assert res.accepted
    assert arb.fsm.state == FsmState.REPAIRING
    assert len(res.to_voice) == 1
    repair = res.to_voice[0].typed_payload()
    assert isinstance(repair, RepairInjectionPayload)
    assert repair.recovery_action_taken == RecoveryAction.HOVER_WAIT_CONFIRM
    assert repair.tts_abort.spoken_so_far == "好的，我现在把红色水杯稳稳——"
    assert repair.tts_abort.unspoken_text == "地递给您。"
    assert repair.tts_abort.watermark_source == WatermarkSource.CLIENT_PLAYER_EXACT

    # Duplicate P0 slip arriving 50ms later while REPAIRING -> suppressed!
    dup_res = arb.handle_body_event(slip_env, slip_evt, speech=speech, now_ms=1050.0)
    assert not dup_res.accepted
    assert len(dup_res.to_voice) == 0


def test_hero_c_l1_modulation_and_l3_estop_lock() -> None:
    arb = DualSourceArbiter()
    # L1 ignored when IDLE
    mod = MotionModulation(speed_scale=0.5, compliance=ComplianceLevel.SOFT)
    assert not arb.handle_user_command(interrupt_level=InterruptLevel.L1, modulation=mod).accepted

    # Start task -> L1 accepted
    task = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick cup")
    arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=task)
    r_l1 = arb.handle_user_command(interrupt_level=InterruptLevel.L1, modulation=mod)
    assert r_l1.accepted
    assert arb.current_speed_scale == 0.5

    # L3 ESTOP locks FSM; subsequent L2 rejected until explicit RESUME
    r_l3 = arb.handle_user_command(interrupt_level=InterruptLevel.L3, source_path=SourcePath.FAST_PATH)
    assert r_l3.accepted and arb.fsm.state == FsmState.ESTOP
    assert not arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=task).accepted

    # Explicit RESUME unlocks back to IDLE
    r_res = arb.handle_resume()
    assert r_res.accepted and arb.fsm.state == FsmState.IDLE


def test_p0_grasp_miss_auto_retry_once_then_wait_confirm() -> None:
    arb = DualSourceArbiter(config=CoreConfig(p0_cooldown_ms=0.0, max_auto_retries=1))
    task = TaskSpec(task_id="t_cup", skill="pick_and_place", instruction="pick cup")
    arb.handle_user_command(interrupt_level=InterruptLevel.L2, task=task)

    # First GRASP_MISS -> AUTO_RETRY_ONCE (bumps epoch to 2)
    env1, evt1 = _body_event(epoch=1, priority=EventPriority.P0, code=BodyEventCode.GRASP_MISS, recoverable=True)
    r1 = arb.handle_body_event(env1, evt1, now_ms=100.0)
    assert r1.accepted and arb.fsm.state == FsmState.PLANNING
    assert arb.fsm.retry_count == 1 and arb.fsm.command_epoch == 2
    assert r1.to_voice[0].typed_payload().recovery_action_taken == RecoveryAction.AUTO_RETRY_ONCE

    # Second GRASP_MISS on epoch=2 -> exceeds max_auto_retries -> falls back to HOVER_WAIT_CONFIRM
    env2, evt2 = _body_event(epoch=2, priority=EventPriority.P0, code=BodyEventCode.GRASP_MISS, recoverable=True)
    r2 = arb.handle_body_event(env2, evt2, now_ms=200.0)
    assert r2.accepted and arb.fsm.state == FsmState.REPAIRING
    assert r2.to_voice[0].typed_payload().recovery_action_taken == RecoveryAction.HOVER_WAIT_CONFIRM
