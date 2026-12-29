import pytest
from pydantic import ValidationError

from ei_protocol import (
    AffectSignal,
    BodyEventCode,
    BodyEventPayload,
    CapabilitiesSyncPayload,
    ComplianceLevel,
    ControlAction,
    ControlCommandPayload,
    DuplexaStepPayload,
    EnvelopeMeta,
    EventPriority,
    ExternalInterruptFrame,
    FaultInjectSpec,
    FsmState,
    FsmTransitionPayload,
    InterruptLevel,
    MessageEnvelope,
    MessageType,
    MotionModulation,
    PreemptPolicy,
    RecoveryAction,
    RepairInjectionPayload,
    RetractMode,
    RobotStateSnapshot,
    SourcePath,
    TaskSpec,
    ToolDefinition,
    TtsAbortInfo,
    WatermarkSource,
    parse_envelope,
)
from ei_protocol.export_schema import build_schema_bundle


def test_control_command_preempt_roundtrip() -> None:
    cmd = ControlCommandPayload(
        action=ControlAction.TASK_PREEMPT,
        interrupt_level=InterruptLevel.L2,
        source_path=SourcePath.SEMANTIC_LLM,
        task=TaskSpec(
            task_id="task_pick_medicine_box",
            skill="pick_and_place",
            instruction="pick up the medicine box and hand it over gently",
            target_hint="medicine_box",
        ),
        preempt_policy=PreemptPolicy(retract_mode=RetractMode.AUTO_SAFE),
        modulation=MotionModulation(
            speed_scale=0.65,
            compliance=ComplianceLevel.SOFT,
            pause_before_contact_ms=200,
            source_affect=AffectSignal(label="anxious", confidence=0.84, arousal=0.72, valence=-0.45),
        ),
    )
    env = MessageEnvelope.wrap(
        sender="ei_core",
        msg_type=MessageType.CONTROL_COMMAND,
        payload=cmd,
        command_epoch=7,
        seq=42,
        turn_id="turn_0012",
        meta=EnvelopeMeta(llm_provider="qwen", llm_model="qwen-max"),
    )
    raw_json = env.model_dump_json()
    parsed_env, parsed_payload = parse_envelope(raw_json)
    assert parsed_env.command_epoch == 7
    assert parsed_env.meta is not None and parsed_env.meta.llm_model == "qwen-max"
    assert isinstance(parsed_payload, ControlCommandPayload)
    assert parsed_payload.task is not None
    assert parsed_payload.task.target_hint == "medicine_box"
    assert parsed_payload.modulation is not None
    assert parsed_payload.modulation.speed_scale == 0.65


def test_control_command_validation_errors() -> None:
    with pytest.raises(ValidationError):
        ControlCommandPayload(action=ControlAction.TASK_START)  # missing task
    with pytest.raises(ValidationError):
        ControlCommandPayload(action=ControlAction.TASK_MODULATE)  # missing modulation
    with pytest.raises(ValidationError):
        ControlCommandPayload(action=ControlAction.FAULT_INJECT)  # missing fault_inject
    with pytest.raises(ValidationError):
        MotionModulation(speed_scale=3.0)  # out of [0.2, 1.5]


def test_body_event_p0_and_repair_injection_roundtrip() -> None:
    evt = BodyEventPayload(
        event_id="evt_0089",
        priority=EventPriority.P0,
        code=BodyEventCode.OBJECT_SLIP,
        task_id="task_pick_red_cup",
        recoverable=True,
        injected=True,
        robot_state=RobotStateSnapshot(
            fsm_phase="LIFTING",
            chunk_index=14,
            chunk_total=32,
            gripper_holding=False,
            ee_pos_xyz=(0.42, -0.11, 0.28),
            contact_force_n=1.2,
        ),
        human_readable="红色水杯滑脱，已安全悬停。",
    )
    env = MessageEnvelope.wrap(
        sender="sim-mock",
        msg_type=MessageType.BODY_EVENT,
        payload=evt,
        command_epoch=7,
    )
    _, parsed = parse_envelope(env.model_dump_json())
    assert isinstance(parsed, BodyEventPayload)
    assert parsed.priority == EventPriority.P0
    assert parsed.robot_state.ee_pos_xyz == (0.42, -0.11, 0.28)

    repair = RepairInjectionPayload(
        trigger_event_id=evt.event_id,
        trigger_code=evt.code,
        recoverable=True,
        recovery_action_taken=RecoveryAction.HOVER_WAIT_CONFIRM,
        tts_abort=TtsAbortInfo(
            planned_text="好的，我现在把红色水杯稳稳地递给您。",
            spoken_so_far="好的，我现在把红色水杯稳稳——",
            unspoken_text="地递给您。",
            spoken_watermark_ms=1180,
            watermark_source=WatermarkSource.CLIENT_PLAYER_EXACT,
        ),
    )
    frame = ExternalInterruptFrame(spoken_so_far=repair.tts_abort.spoken_so_far, repair_injection=repair)
    assert frame.type == "external_interrupt"
    assert frame.repair_injection.tts_abort.watermark_source == WatermarkSource.CLIENT_PLAYER_EXACT


def test_duplexa_step_forward_compat_and_capabilities() -> None:
    step = DuplexaStepPayload.model_validate(
        {
            "text_delta": "慢",
            "asr_partial": "慢一点",
            "action": "barge_in",
            "scores": {"barge_in": 0.88, "backchannel": 0.05},
            "emotion": {"label": "anxious", "scores": {"anxious": 0.82}},
            "latency_ms": 18.4,
            "played_audio_ms": 940,  # future v2.0 field allowed
        }
    )
    assert step.action == "barge_in"
    assert step.emotion.label == "anxious"

    caps = CapabilitiesSyncPayload(
        body_backend="sim-mock",
        scene_objects=["red_cup", "medicine_box"],
        tools=[ToolDefinition(name="arm_estop", description="Emergency stop")],
    )
    env = MessageEnvelope.wrap(sender="ei_core", msg_type=MessageType.CAPABILITIES_SYNC, payload=caps)
    _, parsed_caps = parse_envelope(env.model_dump())
    assert isinstance(parsed_caps, CapabilitiesSyncPayload)
    assert len(parsed_caps.tools) == 1


def test_fault_inject_and_fsm_transition_and_schema_bundle() -> None:
    cmd = ControlCommandPayload(
        action=ControlAction.FAULT_INJECT,
        source_path=SourcePath.CONSOLE_UI,
        fault_inject=FaultInjectSpec(fault_code=BodyEventCode.OBJECT_SLIP),
    )
    assert cmd.fault_inject is not None and cmd.fault_inject.fault_code == BodyEventCode.OBJECT_SLIP

    tr = FsmTransitionPayload(from_state=FsmState.EXECUTING, to_state=FsmState.REPAIRING, reason="P0 OBJECT_SLIP")
    env = MessageEnvelope.wrap(sender="ei_core", msg_type=MessageType.FSM_TRANSITION, payload=tr, command_epoch=3)
    _, parsed_tr = parse_envelope(env.model_dump_json())
    assert isinstance(parsed_tr, FsmTransitionPayload)
    assert parsed_tr.to_state == FsmState.REPAIRING

    bundle = build_schema_bundle()
    assert bundle["protocol_version"] == "0.1.0"
    assert "ControlCommandPayload" in bundle["definitions"]
    assert "RepairInjectionPayload" in bundle["definitions"]
