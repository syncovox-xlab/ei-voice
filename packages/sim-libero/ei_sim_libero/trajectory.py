from __future__ import annotations

from ei_protocol import RetractMode

from .policy_adapter import ActionStep, Vec3, _clamp, _lerp3


class TrajectorySmoother:
    """Manages Action Chunk execution, L1 speed_scale delta modulation, L2 safe retract, and L3 damping hold."""

    def __init__(
        self,
        *,
        home_pose_xyz: Vec3 = (0.0, 0.0, 0.35),
        table_safe_z: float = 0.08,
        max_step_delta_m: float = 0.04,
    ) -> None:
        self._home_pose = home_pose_xyz
        self._table_safe_z = table_safe_z
        self._max_delta = max_step_delta_m

        self._chunk: list[ActionStep] = []
        self._cursor: float = 0.0
        self._speed_scale: float = 1.0
        self._halted: bool = False
        self._retracting: bool = False

    @property
    def speed_scale(self) -> float:
        return self._speed_scale

    @property
    def is_retracting(self) -> bool:
        return self._retracting

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def chunk_total(self) -> int:
        return len(self._chunk)

    @property
    def chunk_index(self) -> int:
        return min(len(self._chunk), int(self._cursor))

    @property
    def active(self) -> bool:
        return (not self._halted) and len(self._chunk) > 0

    def set_speed_scale(self, speed_scale: float) -> None:
        self._speed_scale = _clamp(speed_scale, 0.2, 1.5)

    def load_chunk(self, chunk: list[ActionStep], *, retracting: bool = False) -> None:
        self._chunk = list(chunk)
        self._cursor = 0.0
        self._halted = False
        self._retracting = retracting

    def halt(self) -> tuple[float, float, float, float, float, float, float]:
        """L3 ESTOP or P0 safety lock -> zero velocity, hold current gripper state."""
        self._halted = True
        self._retracting = False
        self._chunk = []
        self._cursor = 0.0
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    def build_retract_chunk(
        self,
        *,
        current_ee: Vec3,
        retract_mode: RetractMode,
        gripper_holding: bool,
        retract_height_m: float = 0.15,
        steps: int = 9,
    ) -> list[ActionStep]:
        effective = retract_mode
        if effective == RetractMode.AUTO_SAFE:
            effective = RetractMode.PUT_DOWN_AND_RELEASE if gripper_holding else RetractMode.RETRACT_TO_HOME

        waypoints: list[tuple[Vec3, str, bool]] = []
        if effective in (RetractMode.PUT_DOWN_AND_RELEASE, RetractMode.RELEASE_FIRST) and gripper_holding:
            place_pose: Vec3 = (current_ee[0], current_ee[1], self._table_safe_z)
            n_down = max(3, steps // 3)
            n_up = max(3, steps - n_down - 2)
            for i in range(1, n_down + 1):
                waypoints.append((_lerp3(current_ee, place_pose, i / n_down), "PUTTING_DOWN", True))
            for _ in range(2):
                waypoints.append((place_pose, "RELEASING", False))
            for i in range(1, n_up + 1):
                waypoints.append((_lerp3(place_pose, self._home_pose, i / n_up), "RETRACTING", False))
        elif effective == RetractMode.HOLD_AND_LIFT and gripper_holding:
            lift_pose: Vec3 = (current_ee[0], current_ee[1], min(0.45, current_ee[2] + retract_height_m))
            for i in range(1, steps + 1):
                waypoints.append((_lerp3(current_ee, lift_pose, i / steps), "RETRACTING", True))
        else:
            for i in range(1, steps + 1):
                waypoints.append((_lerp3(current_ee, self._home_pose, i / steps), "RETRACTING", False))

        out: list[ActionStep] = []
        prev = current_ee
        for pos, phase, closed in waypoints:
            dx = _clamp((pos[0] - prev[0]) / max(1e-4, self._max_delta), -1.0, 1.0)
            dy = _clamp((pos[1] - prev[1]) / max(1e-4, self._max_delta), -1.0, 1.0)
            dz = _clamp((pos[2] - prev[2]) / max(1e-4, self._max_delta), -1.0, 1.0)
            out.append(
                ActionStep(
                    action_7d=(round(dx, 4), round(dy, 4), round(dz, 4), 0.0, 0.0, 0.0, 1.0 if closed else -1.0),
                    target_ee_xyz=pos,
                    phase=phase,
                    gripper_closed=closed,
                )
            )
            prev = pos
        return out

    def next_step(self) -> tuple[ActionStep | None, bool]:
        """Advance chunk cursor by speed_scale and scale 6-DoF deltas proportionally.

        Returns `(scaled_step, chunk_completed)`.
        """
        if self._halted or not self._chunk:
            return None, False

        self._cursor += self._speed_scale
        idx = min(len(self._chunk) - 1, int(self._cursor))
        raw = self._chunk[idx]
        s = self._speed_scale
        ax = raw.action_7d
        scaled_7d = (
            round(_clamp(ax[0] * s, -1.0, 1.0), 4),
            round(_clamp(ax[1] * s, -1.0, 1.0), 4),
            round(_clamp(ax[2] * s, -1.0, 1.0), 4),
            round(_clamp(ax[3] * s, -1.0, 1.0), 4),
            round(_clamp(ax[4] * s, -1.0, 1.0), 4),
            round(_clamp(ax[5] * s, -1.0, 1.0), 4),
            ax[6],  # gripper command is not scaled
        )
        completed = self._cursor >= len(self._chunk)
        step = ActionStep(
            action_7d=scaled_7d,
            target_ee_xyz=raw.target_ee_xyz,
            phase=raw.phase,
            gripper_closed=raw.gripper_closed,
        )
        if completed:
            self._chunk = []
            self._cursor = 0.0
        return step, completed
