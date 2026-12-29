from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .enums import FsmState


class FsmTransitionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_state: FsmState
    to_state: FsmState
    reason: str = ""
    trigger_msg_id: str | None = None


class LatencySpanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    span_name: str = Field(min_length=1, description="e.g. asr_to_step, llm_ttft, dispatch_to_body, tts_first_chunk")
    duration_ms: float = Field(ge=0.0)
    start_mono_ms: float = Field(ge=0.0)
    end_mono_ms: float = Field(ge=0.0)
    turn_id: str | None = None


class HeartbeatPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = "ok"


class ReplayManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    title: str = ""
    scenario: str = ""
    body_backend: str = "sim-mock"
    llm_provider: str | None = None
    llm_model: str | None = None
    created_at_iso: str = ""
    duration_ms: float = Field(default=0.0, ge=0.0)
    events_file: str = "events.jsonl"
    video_file: str | None = None
    audio_file: str | None = None
