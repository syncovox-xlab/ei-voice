from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .enums import BodyEventCode, RecoveryAction, WatermarkSource


class TtsAbortInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planned_text: str
    spoken_so_far: str
    unspoken_text: str = ""
    spoken_watermark_ms: int = Field(default=0, ge=0)
    watermark_source: WatermarkSource = WatermarkSource.SERVER_TOKEN_ESTIMATE


class TtsEmotionOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    style: str = Field(default="gentle_reassuring", min_length=1)
    speech_rate: float = Field(default=0.92, ge=0.5, le=1.5)
    urgency: str = Field(default="immediate", min_length=1)


class RepairInjectionPayload(BaseModel):
    """Model-agnostic structured repair facts sent to the Voice Brain on P0 Self-Barge-in."""

    model_config = ConfigDict(extra="forbid")

    trigger_event_id: str = Field(min_length=1)
    trigger_code: BodyEventCode
    recoverable: bool
    recovery_action_taken: RecoveryAction
    tts_abort: TtsAbortInfo
    tts_emotion_override: TtsEmotionOverride = Field(default_factory=TtsEmotionOverride)
    default_prompt_hint: str = ""
