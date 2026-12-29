from __future__ import annotations

from dataclasses import dataclass, field

from ei_protocol import BodyEventCode, RecoveryAction


@dataclass(slots=True)
class CoreConfig:
    """Runtime configuration for ei-core arbiter, FSM, and adapters."""

    # P0 debounce & cooldown window to prevent P0 storm / re-entrant Self-Barge-in
    p0_cooldown_ms: float = 1500.0
    max_auto_retries: int = 1

    # Default recovery policy per P0 BodyEventCode
    recovery_policies: dict[BodyEventCode, RecoveryAction] = field(
        default_factory=lambda: {
            BodyEventCode.COLLISION_DETECTED: RecoveryAction.ESTOP_LOCK,
            BodyEventCode.SAFETY_LIMIT: RecoveryAction.ESTOP_LOCK,
            BodyEventCode.OBJECT_SLIP: RecoveryAction.HOVER_WAIT_CONFIRM,
            BodyEventCode.GRASP_MISS: RecoveryAction.AUTO_RETRY_ONCE,
        }
    )

    # Fast-path L3 emergency stop keywords (bypasses LLM, <100ms)
    estop_keywords: tuple[str, ...] = (
        "停",
        "停下",
        "别动",
        "住手",
        "急停",
        "危险",
        "stop",
        "freeze",
        "halt",
        "emergency",
    )

    # Fast-path backchannel threshold for L0
    backchannel_threshold: float = 0.65

    # Speed modulation safety bounds
    min_speed_scale: float = 0.2
    max_speed_scale: float = 1.5
