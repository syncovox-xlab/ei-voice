from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .repair import RepairInjectionPayload


class DuplexaEmotion(BaseModel):
    model_config = ConfigDict(extra="allow")

    label: str = "neutral"
    scores: dict[str, float] = Field(default_factory=dict)


class DuplexaStepPayload(BaseModel):
    """Schema mirroring JEPA-Duplexa-Preview `step()` / `duplex_step` WS event.

    Uses extra="allow" for forward-compatibility with v2.0 / x2-infer fields
    (e.g., played_audio_ms, cos_ai_tts, speaker tracking).
    """

    model_config = ConfigDict(extra="allow")

    text_delta: str = ""
    asr_partial: str = ""
    action: Literal["reply", "hold", "barge_in", "ignore"] = "hold"
    scores: dict[str, Any] = Field(default_factory=dict)
    emotion: DuplexaEmotion = Field(default_factory=DuplexaEmotion)
    paralinguistic: dict[str, Any] = Field(default_factory=dict)
    speaker_profile: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = Field(default=0.0, ge=0.0)
    pb: int | None = None


class ExternalInterruptFrame(BaseModel):
    """Proposed upstream control frame for JEPA-Duplexa-Preview /ws/duplex."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["external_interrupt"] = "external_interrupt"
    reason: str = "BODY_EVENT"
    spoken_so_far: str = ""
    repair_injection: RepairInjectionPayload
