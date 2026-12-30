from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ei_protocol import TaskSpec

Vec3 = tuple[float, float, float]


@dataclass(slots=True)
class ActionStep:
    """Single 7-DoF OSC_POSE action step compatible with LIBERO / robosuite.

    action_7d = (dx, dy, dz, droll, dpitch, dyaw, gripper)
    where gripper = -1.0 (open) and +1.0 (close).
    """

    action_7d: tuple[float, float, float, float, float, float, float]
    target_ee_xyz: Vec3
    phase: str
    gripper_closed: bool


@dataclass(slots=True)
class LiberoObservation:
    """Backend-agnostic observation snapshot consumed by PolicyAdapter and FaultMonitor."""

    ee_pos_xyz: Vec3
    gripper_qpos: float = 0.04  # ~0.04 open, <0.02 holding/closed
    gripper_holding: bool = False
    contact_force_n: float = 0.0
    scene_objects: dict[str, Vec3] | None = None
    policy_rgb: Any = None  # 224x224 uint8 RGB array when backend="libero"
    stream_rgb: Any = None  # 1280x720 uint8 RGB array when backend="libero"


class LiberoPolicyAdapter(Protocol):
    """Black-box skill execution interface for LIBERO (Geometric Primitives / SmolVLA / OpenVLA-OFT)."""

    name: str

    def predict_chunk(
        self,
        *,
        task: TaskSpec,
        obs: LiberoObservation,
        chunk_len: int = 32,
    ) -> list[ActionStep]: ...


def _lerp3(a: Vec3, b: Vec3, t: float) -> Vec3:
    t = max(0.0, min(1.0, t))
    return (
        round(a[0] + (b[0] - a[0]) * t, 4),
        round(a[1] + (b[1] - a[1]) * t, 4),
        round(a[2] + (b[2] - a[2]) * t, 4),
    )


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class GeometricPrimitivePolicy:
    """Stage-2 deterministic geometric grasping primitive generating 7-DoF OSC_POSE Action Chunks.

    Guarantees 100% controllable Hero-A/B/C demos on headless MuJoCo/LIBERO before swapping in SmolVLA.
    """

    name: str = "sim-libero-primitive"

    def __init__(
        self,
        *,
        handover_pose_xyz: Vec3 = (0.20, 0.0, 0.32),
        max_step_delta_m: float = 0.04,
    ) -> None:
        self._handover_pose = handover_pose_xyz
        self._max_delta = max_step_delta_m

    def _resolve_target(self, task: TaskSpec, scene_objects: dict[str, Vec3]) -> Vec3:
        if task.target_hint and task.target_hint in scene_objects:
            return scene_objects[task.target_hint]
        instr = task.instruction.lower()
        for obj_name, pos in scene_objects.items():
            if obj_name.replace("_", " ") in instr or obj_name in instr:
                return pos
        return next(iter(scene_objects.values()), (0.12, -0.08, 0.08))

    def _delta_action(self, prev_ee: Vec3, next_ee: Vec3, gripper_closed: bool) -> tuple[float, float, float, float, float, float, float]:
        dx = _clamp((next_ee[0] - prev_ee[0]) / max(1e-4, self._max_delta), -1.0, 1.0)
        dy = _clamp((next_ee[1] - prev_ee[1]) / max(1e-4, self._max_delta), -1.0, 1.0)
        dz = _clamp((next_ee[2] - prev_ee[2]) / max(1e-4, self._max_delta), -1.0, 1.0)
        grip = 1.0 if gripper_closed else -1.0
        return (round(dx, 4), round(dy, 4), round(dz, 4), 0.0, 0.0, 0.0, grip)

    def predict_chunk(
        self,
        *,
        task: TaskSpec,
        obs: LiberoObservation,
        chunk_len: int = 32,
    ) -> list[ActionStep]:
        scene_objects = obs.scene_objects or {}
        target = self._resolve_target(task, scene_objects)
        above_target: Vec3 = (target[0], target[1], target[2] + 0.14)
        lifted: Vec3 = (target[0], target[1], target[2] + 0.18)

        n_reach = max(4, chunk_len // 3)
        n_grasp = max(3, chunk_len // 6)
        n_lift = max(4, chunk_len // 4)
        n_handover = max(4, chunk_len - n_reach - n_grasp - n_lift)

        steps: list[ActionStep] = []
        prev = obs.ee_pos_xyz

        def push(pos: Vec3, phase: str, closed: bool) -> None:
            nonlocal prev
            steps.append(
                ActionStep(
                    action_7d=self._delta_action(prev, pos, closed),
                    target_ee_xyz=pos,
                    phase=phase,
                    gripper_closed=closed,
                )
            )
            prev = pos

        for i in range(1, n_reach + 1):
            frac = i / n_reach
            pos = _lerp3(obs.ee_pos_xyz, above_target, frac * 2.0) if frac < 0.5 else _lerp3(above_target, target, (frac - 0.5) * 2.0)
            push(pos, "REACHING", False)
        for _ in range(n_grasp):
            push(target, "GRASPING", True)
        for i in range(1, n_lift + 1):
            push(_lerp3(target, lifted, i / n_lift), "LIFTING", True)
        for i in range(1, n_handover + 1):
            push(_lerp3(lifted, self._handover_pose, i / n_handover), "HANDING_OVER", True)

        return steps


class SmolVLAPolicyAdapter:
    """Stage-3 LeRobot SmolVLA (~450M) black-box PolicyAdapter slot.

    Loads a frozen SmolVLA checkpoint lazily on GPU servers with `lerobot` installed.
    """

    name: str = "sim-libero-smolvla"

    def __init__(self, checkpoint_id: str = "lerobot/smolvla_base", device: str = "cuda") -> None:
        self.checkpoint_id = checkpoint_id
        self.device = device
        self._policy = None

    def _ensure_loaded(self) -> None:
        if self._policy is not None:
            return
        try:
            from lerobot.common.policies.smolvla.modeling_smolvla import SmolVLAPolicy  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "SmolVLAPolicyAdapter requires `lerobot` and `torch`. "
                "Install `pip install -e 'packages/sim-libero[smolvla]'` on your GPU server."
            ) from exc
        self._policy = SmolVLAPolicy.from_pretrained(self.checkpoint_id).to(self.device)
        self._policy.eval()

    def predict_chunk(
        self,
        *,
        task: TaskSpec,
        obs: LiberoObservation,
        chunk_len: int = 10,
    ) -> list[ActionStep]:
        self._ensure_loaded()
        raise NotImplementedError(
            "Stage-3 SmolVLA observation-to-action tensor binding will be finalized on GPU server with LIBERO dataset stats."
        )
