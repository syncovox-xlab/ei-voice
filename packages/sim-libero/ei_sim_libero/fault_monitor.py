from __future__ import annotations

from dataclasses import dataclass

from ei_protocol import BodyEventCode, EventPriority, now_mono_ms

from .config import LiberoSimConfig
from .policy_adapter import LiberoObservation


@dataclass(slots=True)
class DetectedFault:
    priority: EventPriority
    code: BodyEventCode
    recoverable: bool
    injected: bool
    human_readable: str


class PhysicalFaultMonitor:
    """Downsamples 20Hz MuJoCo/LIBERO physical signals into edge-triggered, debounced BODY_EVENTs.

    Also supports manual fault injection for Hero-B console demonstrations.
    """

    def __init__(self, config: LiberoSimConfig | None = None) -> None:
        self._config = config or LiberoSimConfig()
        self._was_holding: bool = False
        self._last_fault_ms: dict[BodyEventCode, float] = {}

    def reset(self) -> None:
        self._was_holding = False

    def _allow_emit(self, code: BodyEventCode, now_ms: float) -> bool:
        last = self._last_fault_ms.get(code)
        if last is not None and (now_ms - last) < self._config.fault_debounce_ms:
            return False
        self._last_fault_ms[code] = now_ms
        return True

    def inspect(
        self,
        obs: LiberoObservation,
        *,
        phase: str,
        now_ms: float | None = None,
    ) -> DetectedFault | None:
        t = now_ms if now_ms is not None else now_mono_ms()

        # 1. Collision detection (unrecoverable P0 safety lock)
        if obs.contact_force_n >= self._config.collision_force_threshold_n:
            if self._allow_emit(BodyEventCode.COLLISION_DETECTED, t):
                return DetectedFault(
                    priority=EventPriority.P0,
                    code=BodyEventCode.COLLISION_DETECTED,
                    recoverable=False,
                    injected=False,
                    human_readable=f"检测到碰撞接触力超限（{obs.contact_force_n:.1f}N），已触发安全急停。",
                )

        # 2. Slip detection: was holding during LIFTING/HANDING_OVER and suddenly lost object
        if phase in ("LIFTING", "HANDING_OVER") and self._was_holding and not obs.gripper_holding:
            self._was_holding = False
            if self._allow_emit(BodyEventCode.OBJECT_SLIP, t):
                return DetectedFault(
                    priority=EventPriority.P0,
                    code=BodyEventCode.OBJECT_SLIP,
                    recoverable=True,
                    injected=False,
                    human_readable="夹爪在抬升/递送过程中检测到物体滑脱，已安全悬停。",
                )

        self._was_holding = obs.gripper_holding
        return None

    def inject(
        self,
        code: BodyEventCode,
        *,
        detail: str | None = None,
        now_ms: float | None = None,
    ) -> DetectedFault | None:
        t = now_ms if now_ms is not None else now_mono_ms()
        if not self._allow_emit(code, t):
            return None

        if code == BodyEventCode.TARGET_OCCLUDED:
            return DetectedFault(
                priority=EventPriority.P1,
                code=code,
                recoverable=True,
                injected=True,
                human_readable=detail or "目标物体暂时被遮挡。",
            )

        recoverable = code not in (BodyEventCode.COLLISION_DETECTED, BodyEventCode.SAFETY_LIMIT)
        messages = {
            BodyEventCode.OBJECT_SLIP: "目标物体从夹爪滑脱，机械臂已安全悬停。",
            BodyEventCode.COLLISION_DETECTED: "检测到碰撞接触力异常，已触发安全悬停。",
            BodyEventCode.GRASP_MISS: "夹爪闭合后未检测到目标物体（抓空）。",
            BodyEventCode.SAFETY_LIMIT: "机械臂触及工作空间安全限位。",
        }
        return DetectedFault(
            priority=EventPriority.P0,
            code=code,
            recoverable=recoverable,
            injected=True,
            human_readable=detail or messages.get(code, f"触发物理异常：{code.value}"),
        )
