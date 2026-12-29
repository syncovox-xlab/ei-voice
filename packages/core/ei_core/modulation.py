from __future__ import annotations

from ei_protocol import AffectSignal, ComplianceLevel, MotionModulation

from .config import CoreConfig


class ModulationMapper:
    """Maps user emotion / paralinguistic cues into safe robot motion modulation without retraining VLA."""

    _AFFECT_PRESETS: dict[str, tuple[float, ComplianceLevel, int]] = {
        "anxious": (0.60, ComplianceLevel.SOFT, 250),
        "fearful": (0.50, ComplianceLevel.SOFT, 300),
        "sad": (0.70, ComplianceLevel.SOFT, 150),
        "hesitant": (0.65, ComplianceLevel.SOFT, 200),
        "angry": (0.55, ComplianceLevel.SOFT, 250),
        "happy": (1.05, ComplianceLevel.NORMAL, 0),
        "calm": (0.95, ComplianceLevel.NORMAL, 0),
        "neutral": (1.00, ComplianceLevel.NORMAL, 0),
    }

    def __init__(self, config: CoreConfig | None = None) -> None:
        self._config = config or CoreConfig()

    def clamp_speed(self, speed: float) -> float:
        return round(max(self._config.min_speed_scale, min(self._config.max_speed_scale, speed)), 3)

    def from_affect(self, affect: AffectSignal, *, current_speed: float = 1.0) -> MotionModulation:
        label = affect.label.lower().strip()
        target_speed, compliance, pause_ms = self._AFFECT_PRESETS.get(
            label, (1.0, ComplianceLevel.NORMAL, 0)
        )
        # Blend toward target_speed weighted by confidence to avoid jerky jumps
        blended = current_speed + (target_speed - current_speed) * affect.confidence
        return MotionModulation(
            speed_scale=self.clamp_speed(blended),
            compliance=compliance,
            pause_before_contact_ms=pause_ms if affect.confidence >= 0.5 else 0,
            source_affect=affect,
        )

    def from_user_tweak(
        self,
        *,
        current_speed: float = 1.0,
        speed_scale: float | None = None,
        speed_delta: float | None = None,
        compliance: ComplianceLevel = ComplianceLevel.SOFT,
        delta_hint: str | None = None,
    ) -> MotionModulation:
        if speed_scale is not None:
            new_speed = speed_scale
        elif speed_delta is not None:
            new_speed = current_speed + speed_delta
        else:
            new_speed = current_speed
        return MotionModulation(
            speed_scale=self.clamp_speed(new_speed),
            compliance=compliance,
            delta_hint=delta_hint,
        )
