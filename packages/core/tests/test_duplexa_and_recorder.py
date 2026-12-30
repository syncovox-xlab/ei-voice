from pathlib import Path

from ei_protocol import (
    MessageType,
    BodyEventCode,
    DuplexaStepPayload,
    FsmState,
    InterruptLevel,
    RecoveryAction,
    RepairInjectionPayload,
    TaskSpec,
    TtsAbortInfo,
    WatermarkSource,
)

from ei_core import DualSourceArbiter, JepaDuplexaAdapter, SessionRecorder, load_replay


def test_duplexa_fast_path_l0_l3_and_emotion_modulation() -> None:
    arb = DualSourceArbiter()
    adapter = JepaDuplexaAdapter(arb)

    # Start a task so emotion modulation applies
    arb.handle_user_command(
        interrupt_level=InterruptLevel.L2,
        task=TaskSpec(task_id="t1", skill="pick_and_place", instruction="pick red cup"),
    )

    # 1. Backchannel -> L0 (does not interrupt)
    step_l0 = DuplexaStepPayload(action="ignore", scores={"backchannel": 0.85}, asr_partial="嗯嗯")
    r_l0 = adapter.handle_duplex_step(step_l0)
    assert r_l0 is not None and r_l0.accepted and arb.fsm.state == FsmState.PLANNING

    # 2. Anxious emotion -> fast-path L1 speed_scale slowdown
    step_anx = DuplexaStepPayload(
        action="hold",
        emotion={"label": "anxious", "scores": {"anxious": 0.9}},
    )
    r_mod = adapter.handle_duplex_step(step_anx)
    assert r_mod is not None and r_mod.accepted
    assert arb.current_speed_scale < 0.8

    # 3. Fast-path L3 keyword -> immediate ESTOP bypassing LLM
    step_estop = DuplexaStepPayload(action="barge_in", asr_partial="停！别动！")
    r_estop = adapter.handle_duplex_step(step_estop)
    assert r_estop is not None and r_estop.accepted
    assert arb.fsm.state == FsmState.ESTOP


def test_duplexa_watermark_upgrade_and_external_interrupt() -> None:
    arb = DualSourceArbiter()
    adapter = JepaDuplexaAdapter(arb)
    adapter.on_ai_start()
    adapter.on_ai_token("好的，")
    adapter.on_ai_token("马上递给您。")
    assert adapter.speech.watermark_source == WatermarkSource.SERVER_TOKEN_ESTIMATE

    # v2.0 client playback_ack upgrades to exact watermark
    adapter.on_playback_ack(played_audio_ms=640, spoken_text_prefix="好的，马上")
    assert adapter.speech.watermark_source == WatermarkSource.CLIENT_PLAYER_EXACT
    assert adapter.speech.spoken_so_far == "好的，马上"

    repair = RepairInjectionPayload(
        trigger_event_id="evt_1",
        trigger_code=BodyEventCode.OBJECT_SLIP,
        recoverable=True,
        recovery_action_taken=RecoveryAction.HOVER_WAIT_CONFIRM,
        tts_abort=TtsAbortInfo(
            planned_text="好的，马上递给您。",
            spoken_so_far="好的，马上——",
            unspoken_text="递给您。",
            spoken_watermark_ms=640,
            watermark_source=WatermarkSource.CLIENT_PLAYER_EXACT,
        ),
    )
    frame = adapter.build_external_interrupt(repair)
    assert frame.type == "external_interrupt"
    assert frame.spoken_so_far == "好的，马上——"
    assert not adapter.speech.speaking


def test_session_recorder_and_replay_loader(tmp_path: Path) -> None:
    arb = DualSourceArbiter()
    rec = SessionRecorder(
        tmp_path / "demo_hero_a",
        session_id="demo_hero_a",
        scenario="Hero-A L2 Preempt",
        llm_provider="qwen",
        llm_model="qwen-max",
    )
    r = arb.handle_user_command(
        interrupt_level=InterruptLevel.L2,
        task=TaskSpec(task_id="t1", skill="pick_and_place", instruction="pick cup"),
    )
    for env in [*r.telemetry, *r.to_body]:
        rec.record(env)
    rec.finalize()

    manifest, events = load_replay(tmp_path / "demo_hero_a")
    assert manifest.session_id == "demo_hero_a"
    assert manifest.llm_model == "qwen-max"
    assert {e.type for e in events} == {MessageType.FSM_TRANSITION, MessageType.LATENCY_SPAN, MessageType.CONTROL_COMMAND}
