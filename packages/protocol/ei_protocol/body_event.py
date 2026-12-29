from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .enums import BodyEventCode, EventPriority


class RobotStateSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fsm_phase: str = Field(min_length=1, description="Underlying controller phase e.g. REACHING, GRASPING, LIFTING")
    chunk_index: int = Field(default=0, ge=0)
    chunk_total: int = Field(default=0, ge=0)
    gripper_holding: bool = False
    ee_pos_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
    contact_force_n: float = Field(default=0.0, ge=0.0)
    speed_scale: float = Field(default=1.0, ge=0.2, le=1.5)


class BodyEventMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sim_step: int = Field(default=0, ge=0)
    detect_latency_ms: float = Field(default=0.0, ge=0.0)


class BodyEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1)
    priority: EventPriority
    code: BodyEventCode
    task_id: str | None = None
    recoverable: bool = True
    injected: bool = False
    robot_state: RobotStateSnapshot
    human_readable: str = ""
    metrics: BodyEventMetrics = Field(default_factory=BodyEventMetrics)
