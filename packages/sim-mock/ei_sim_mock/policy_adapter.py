from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ei_protocol import RetractMode, TaskSpec

Vec3 = tuple[float, float, float]


@dataclass(slots=True)
class Waypoint:
    ee_pos_xyz: Vec3
    phase: str
    gripper_closed: bool


class PolicyAdapter(Protocol):
    """Black-box skill execution interface shared across sim-mock, geometric primitives, SmolVLA, and OpenVLA-OFT."""

    def generate_chunk(
        self,
        *,
        task: TaskSpec,
        current_ee: Vec3,
        scene_objects: dict[str, Vec3],
        chunk_len: int = 32,
    ) -> list[Waypoint]: ...


def _lerp3(a: Vec3, b: Vec3, t: float) -> Vec3:
    t = max(0.0, min(1.0, t))
    return (
        round(a[0] + (b[0] - a[0]) * t, 4),
        round(a[1] + (b[1] - a[1]) * t, 4),
        round(a[2] + (b[2] - a[2]) * t, 4),
    )


class ScriptedKinematicPolicy:
    """Zero-GPU deterministic kinematic trajectory generator for P0 closed-loop verification."""

    HOME_POSE: Vec3 = (0.25, 0.0, 0.35)
    HANDOVER_POSE: Vec3 = (0.48, 0.0, 0.32)
    TABLE_SAFE_Z: float = 0.10

    def _resolve_target(self, task: TaskSpec, scene_objects: dict[str, Vec3]) -> Vec3:
        if task.target_hint and task.target_hint in scene_objects:
            return scene_objects[task.target_hint]
        instr = task.instruction.lower()
        for name, pos in scene_objects.items():
            if name.replace("_", " ") in instr or name in instr:
                return pos
        return next(iter(scene_objects.values()), (0.40, 0.0, 0.12))

    def generate_chunk(
        self,
        *,
        task: TaskSpec,
        current_ee: Vec3,
        scene_objects: dict[str, Vec3],
        chunk_len: int = 32,
    ) -> list[Waypoint]:
        target = self._resolve_target(task, scene_objects)
        above_target: Vec3 = (target[0], target[1], target[2] + 0.14)
        lifted: Vec3 = (target[0], target[1], target[2] + 0.18)

        n_reach = max(4, chunk_len // 3)
        n_grasp = max(3, chunk_len // 6)
        n_lift = max(4, chunk_len // 4)
        n_handover = max(4, chunk_len - n_reach - n_grasp - n_lift)

        waypoints: list[Waypoint] = []
        for i in range(1, n_reach + 1):
            frac = i / n_reach
            pos = _lerp3(current_ee, above_target, frac * 2.0) if frac < 0.5 else _lerp3(above_target, target, (frac - 0.5) * 2.0)
            waypoints.append(Waypoint(ee_pos_xyz=pos, phase="REACHING", gripper_closed=False))
        for _ in range(n_grasp):
            waypoints.append(Waypoint(ee_pos_xyz=target, phase="GRASPING", gripper_closed=True))
        for i in range(1, n_lift + 1):
            waypoints.append(Waypoint(ee_pos_xyz=_lerp3(target, lifted, i / n_lift), phase="LIFTING", gripper_closed=True))
        for i in range(1, n_handover + 1):
            waypoints.append(
                Waypoint(
                    ee_pos_xyz=_lerp3(lifted, self.HANDOVER_POSE, i / n_handover),
                    phase="HANDING_OVER",
                    gripper_closed=True,
                )
            )
        return waypoints

    def generate_retract_chunk(
        self,
        *,
        current_ee: Vec3,
        retract_mode: RetractMode,
        gripper_holding: bool,
        retract_height_m: float = 0.15,
        steps: int = 9,
    ) -> list[Waypoint]:
        effective_mode = retract_mode
        if effective_mode == RetractMode.AUTO_SAFE:
            effective_mode = RetractMode.PUT_DOWN_AND_RELEASE if gripper_holding else RetractMode.RETRACT_TO_HOME

        if effective_mode in (RetractMode.PUT_DOWN_AND_RELEASE, RetractMode.RELEASE_FIRST) and gripper_holding:
            place_pose: Vec3 = (current_ee[0], current_ee[1], self.TABLE_SAFE_Z)
            n_down = max(3, steps // 3)
            n_up = max(3, steps - n_down - 2)
            wps: list[Waypoint] = []
            # 1. Lower held object gently to safe table height
            for i in range(1, n_down + 1):
                wps.append(Waypoint(ee_pos_xyz=_lerp3(current_ee, place_pose, i / n_down), phase="PUTTING_DOWN", gripper_closed=True))
            # 2. Release gripper on table (zero mid-air drop!)
            for _ in range(2):
                wps.append(Waypoint(ee_pos_xyz=place_pose, phase="RELEASING", gripper_closed=False))
            # 3. Retract empty gripper back to HOME_POSE
            for i in range(1, n_up + 1):
                wps.append(Waypoint(ee_pos_xyz=_lerp3(place_pose, self.HOME_POSE, i / n_up), phase="RETRACTING", gripper_closed=False))
            return wps

        if effective_mode == RetractMode.HOLD_AND_LIFT and gripper_holding:
            safe_pose: Vec3 = (current_ee[0], current_ee[1], min(0.45, current_ee[2] + retract_height_m))
            return [
                Waypoint(ee_pos_xyz=_lerp3(current_ee, safe_pose, i / steps), phase="RETRACTING", gripper_closed=True)
                for i in range(1, steps + 1)
            ]

        return [
            Waypoint(ee_pos_xyz=_lerp3(current_ee, self.HOME_POSE, i / steps), phase="RETRACTING", gripper_closed=False)
            for i in range(1, steps + 1)
        ]
