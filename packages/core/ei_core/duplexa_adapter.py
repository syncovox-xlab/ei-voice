from __future__ import annotations

from ei_protocol import (
    AffectSignal,
    DuplexaStepPayload,
    ExternalInterruptFrame,
    InterruptLevel,
    MessageType,
    RepairInjectionPayload,
    SourcePath,
    WatermarkSource,
)

from .arbiter import ArbitrationResult, DualSourceArbiter
from .config import CoreConfig
from .modulation import ModulationMapper
from .repair import ActiveSpeechState


class JepaDuplexaAdapter:
    """Bridges JEPA-Duplexa-Preview (/ws/duplex or Python SDK) with ei-core DualSourceArbiter.

    - Fast Path: maps `duplex_step` ignore/backchannel -> L0, estop keyword -> L3, emotion -> L1 modulation.
    - Speech Watermark: tracks Preview token estimates and upgrades seamlessly to v2.0 `playback_ack` exact cursors.
    - Self-Barge-in: wraps `RepairInjectionPayload` into `ExternalInterruptFrame` for `/ws/duplex`.
    """

    def __init__(
        self,
        arbiter: DualSourceArbiter,
        config: CoreConfig | None = None,
        modulation_mapper: ModulationMapper | None = None,
    ) -> None:
        self.arbiter = arbiter
        self.config = config or arbiter.config
        self.modulation_mapper = modulation_mapper or ModulationMapper(self.config)
        self.speech = ActiveSpeechState()

    def on_ai_start(self, planned_text: str = "") -> None:
        self.speech = ActiveSpeechState(
            planned_text=planned_text,
            spoken_so_far="",
            spoken_watermark_ms=0,
            watermark_source=WatermarkSource.SERVER_TOKEN_ESTIMATE,
            speaking=True,
        )

    def on_ai_token(self, token: str) -> None:
        self.speech.speaking = True
        self.speech.planned_text += token
        if self.speech.watermark_source == WatermarkSource.SERVER_TOKEN_ESTIMATE:
            # Conservative estimate in Preview mode until v2.0 playback_ack overrides it
            self.speech.spoken_so_far = self.speech.planned_text

    def on_playback_ack(self, *, played_audio_ms: int, spoken_text_prefix: str | None = None) -> None:
        """v2.0 / x2-infer exact client player watermark callback."""
        self.speech.spoken_watermark_ms = max(0, played_audio_ms)
        self.speech.watermark_source = WatermarkSource.CLIENT_PLAYER_EXACT
        if spoken_text_prefix is not None:
            self.speech.spoken_so_far = spoken_text_prefix

    def on_ai_end(self) -> None:
        self.speech.speaking = False

    def _matches_estop_keyword(self, text: str) -> bool:
        normalized = text.strip().lower()
        if not normalized:
            return False
        return any(kw in normalized for kw in self.config.estop_keywords)

    def handle_duplex_step(self, step: DuplexaStepPayload, *, turn_id: str | None = None) -> ArbitrationResult | None:
        # 1. Fast-path L3 ESTOP (bypasses LLM completely)
        if step.action in ("barge_in", "reply") and self._matches_estop_keyword(step.asr_partial or step.text_delta):
            return self.arbiter.handle_user_command(
                interrupt_level=InterruptLevel.L3,
                source_path=SourcePath.FAST_PATH,
                reason=f"Fast-path estop keyword in asr_partial={step.asr_partial!r}",
                turn_id=turn_id,
            )

        # 2. L0 backchannel / ignore -> never interrupt robot
        backchannel_score = float(step.scores.get("backchannel", 0.0) or 0.0)
        if step.action == "ignore" or backchannel_score >= self.config.backchannel_threshold:
            return self.arbiter.handle_user_command(
                interrupt_level=InterruptLevel.L0,
                source_path=SourcePath.FAST_PATH,
                reason="Duplexa ignore/backchannel",
                turn_id=turn_id,
            )

        # 3. Fast-path emotion modulation (only when non-neutral with sufficient confidence)
        label = step.emotion.label.lower().strip()
        conf = float(step.emotion.scores.get(label, 0.0))
        if label != "neutral" and conf >= 0.6:
            affect = AffectSignal(label=label, confidence=min(1.0, max(0.0, conf)))
            mod = self.modulation_mapper.from_affect(
                affect, current_speed=self.arbiter.current_speed_scale
            )
            return self.arbiter.handle_user_command(
                interrupt_level=InterruptLevel.L1,
                source_path=SourcePath.FAST_PATH,
                modulation=mod,
                reason=f"Fast-path emotion modulation ({label}={conf:.2f})",
                turn_id=turn_id,
            )

        return None

    def build_external_interrupt(self, repair: RepairInjectionPayload) -> ExternalInterruptFrame:
        self.speech.speaking = False
        return ExternalInterruptFrame(
            reason=f"BODY_EVENT:{repair.trigger_code.value}",
            spoken_so_far=repair.tts_abort.spoken_so_far,
            repair_injection=repair,
        )
