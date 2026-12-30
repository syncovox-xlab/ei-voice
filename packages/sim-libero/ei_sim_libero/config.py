from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class LiberoSimConfig:
    """Configuration for the headless MuJoCo/LIBERO microservice."""

    backend: str = "dry-run"  # "dry-run" | "libero"
    policy: str = "primitive"  # "primitive" | "smolvla"
    task_suite: str = "libero_object"
    task_id: int = 0

    control_hz: float = 20.0
    p2_emit_interval_steps: int = 4  # ~5Hz progress updates at 20Hz sim

    # Dual-resolution rendering (low-res for VLA policy, 720p for web media plane)
    policy_camera_width: int = 224
    policy_camera_height: int = 224
    stream_camera_width: int = 1280
    stream_camera_height: int = 720
    stream_jpeg_quality: int = 75

    # Physical safety & fault detection thresholds
    collision_force_threshold_n: float = 15.0
    slip_force_drop_threshold_n: float = 0.25
    fault_debounce_ms: float = 1500.0

    # Workspace safety poses (robot0 OSC_POSE frame in meters)
    home_pose_xyz: tuple[float, float, float] = (0.0, 0.0, 0.35)
    handover_pose_xyz: tuple[float, float, float] = (0.20, 0.0, 0.32)
    table_safe_z: float = 0.08
    max_step_delta_m: float = 0.04
