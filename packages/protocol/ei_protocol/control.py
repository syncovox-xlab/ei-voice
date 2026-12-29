from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import (
    BodyEventCode,
    ComplianceLevel,
    ControlAction,
    InterruptLevel,
    RetractMode,
    SourcePath,
    TruncateMode,
)


class AffectSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="neutral", min_length=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    arousal: float | None = Field(default=None, ge=-1.0, le=1.0)
    valence: float | None = Field(default=None, ge=-1.0, le=1.0)


class MotionModulation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speed_scale: float = Field(default=1.0, ge=0.2, le=1.5)
    compliance: ComplianceLevel = ComplianceLevel.NORMAL
    pause_before_contact_ms: int = Field(default=0, ge=0, le=5000)
    delta_hint: str | None = None
    source_affect: AffectSignal | None = None


class TaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1)
    skill: str = Field(min_length=1, description="e.g. pick_and_place, hand_over, put_down")
    instruction: str = Field(min_length=1)
    target_hint: str | None = None


class PreemptPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    truncate_mode: TruncateMode = TruncateMode.SMOOTH_DECEL
    retract_mode: RetractMode = RetractMode.AUTO_SAFE
    retract_height_m: float = Field(default=0.15, ge=0.0, le=0.5)


class FaultInjectSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fault_code: BodyEventCode
    detail: str | None = None


class ControlCommandPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ControlAction
    interrupt_level: InterruptLevel | None = None
    source_path: SourcePath = SourcePath.SEMANTIC_LLM
    task: TaskSpec | None = None
    preempt_policy: PreemptPolicy | None = None
    modulation: MotionModulation | None = None
    fault_inject: FaultInjectSpec | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def _validate_action_requirements(self) -> ControlCommandPayload:
        if self.action in (ControlAction.TASK_START, ControlAction.TASK_PREEMPT) and self.task is None:
            raise ValueError(f"action={self.action} requires `task` payload")
        if self.action == ControlAction.TASK_MODULATE and self.modulation is None:
            raise ValueError("action=TASK_MODULATE requires `modulation` payload")
        if self.action == ControlAction.FAULT_INJECT and self.fault_inject is None:
            raise ValueError("action=FAULT_INJECT requires `fault_inject` payload")
        return self
