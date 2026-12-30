from __future__ import annotations

import io
from typing import Any, Protocol
from uuid import uuid4

from ei_protocol import (
    BodyEventCode,
    BodyEventMetrics,
    BodyEventPayload,
    ControlAction,
    ControlCommandPayload,
    EventPriority,
    MessageEnvelope,
    MessageType,
    RetractMode,
    RobotStateSnapshot,
    TaskSpec,
    now_mono_ms,
)

from .config import LiberoSimConfig
from .fault_monitor import DetectedFault, PhysicalFaultMonitor
from .policy_adapter import ActionStep, GeometricPrimitivePolicy, LiberoObservation, LiberoPolicyAdapter, SmolVLAPolicyAdapter, Vec3
from .trajectory import TrajectorySmoother


class EnvBackend(Protocol):
    """Abstract physics environment backend (RealLiberoBackend on GPU vs DryRunLiberoBackend on CPU)."""

    def reset(self) -> LiberoObservation: ...
    def step(self, step: ActionStep) -> LiberoObservation: ...
    def force_release_object(self) -> None: ...
    def render_stream_jpeg(self) -> bytes | None: ...
    def close(self) -> None: ...


class DryRunLiberoBackend:
    """Zero-GPU backend mirroring LIBERO's 7-DoF OSC_POSE observation contract for CI & non-GPU debugging."""

    DEFAULT_OBJECTS: dict[str, Vec3] = {
        "red_cup": (0.14, -0.10, 0.08),
        "medicine_box": (0.14, 0.12, 0.08),
        "blue_bowl": (0.08, 0.02, 0.08),
    }

    def __init__(self, config: LiberoSimConfig | None = None) -> None:
        self._config = config or LiberoSimConfig()
        self._ee: Vec3 = self._config.home_pose_xyz
        self._holding: bool = False
        self._contact_force: float = 0.0
        self._objects: dict[str, Vec3] = dict(self.DEFAULT_OBJECTS)

    def reset(self) -> LiberoObservation:
        self._ee = self._config.home_pose_xyz
        self._holding = False
        self._contact_force = 0.0
        return self._obs()

    def step(self, step: ActionStep) -> LiberoObservation:
        self._ee = step.target_ee_xyz
        self._holding = step.gripper_closed
        return self._obs()

    def force_release_object(self) -> None:
        self._holding = False

    def render_stream_jpeg(self) -> bytes | None:
        return None

    def close(self) -> None:
        pass

    def _obs(self) -> LiberoObservation:
        return LiberoObservation(
            ee_pos_xyz=self._ee,
            gripper_qpos=0.015 if self._holding else 0.04,
            gripper_holding=self._holding,
            contact_force_n=self._contact_force,
            scene_objects=dict(self._objects),
        )


class RealLiberoBackend:
    """Headless MuJoCo / LIBERO (`MUJOCO_GL=egl`) backend with dual-resolution rendering."""

    def __init__(self, config: LiberoSimConfig) -> None:
        self._config = config
        self._env: Any = None
        self._last_obs_dict: dict[str, Any] = {}
        self._init_env()

    def _init_env(self) -> None:
        import os

        os.environ.setdefault("MUJOCO_GL", "egl")
        os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
        try:
            from libero.libero import benchmark, get_libero_path  # type: ignore[import-not-found]
            from libero.libero.envs import OffScreenRenderEnv  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "RealLiberoBackend requires `libero` and `mujoco` installed on a GPU host. "
                "See packages/sim-libero/README.md or run with `--backend dry-run`."
            ) from exc

        suite_dict = benchmark.get_benchmark_dict()
        suite = suite_dict[self._config.task_suite]()
        task = suite.get_task(self._config.task_id)
        bddl_path = os.path.join(get_libero_path("bddl_files"), task.problem_folder, task.bddl_file)

        self._env = OffScreenRenderEnv(
            bddl_file_name=bddl_path,
            camera_heights=self._config.policy_camera_height,
            camera_widths=self._config.policy_camera_width,
        )
        self._env.seed(0)

    def reset(self) -> LiberoObservation:
        self._last_obs_dict = self._env.reset()
        return self._to_obs(self._last_obs_dict)

    def step(self, step: ActionStep) -> LiberoObservation:
        self._last_obs_dict, _reward, _done, _info = self._env.step(list(step.action_7d))
        return self._to_obs(self._last_obs_dict)

    def force_release_object(self) -> None:
        # Open gripper immediately on injected slip
        if self._env is not None:
            self._last_obs_dict, _, _, _ = self._env.step([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0])

    def render_stream_jpeg(self) -> bytes | None:
        if self._env is None:
            return None
        try:
            from PIL import Image  # type: ignore[import-not-found]

            frame = self._env.sim.render(
                camera_name="agentview",
                width=self._config.stream_camera_width,
                height=self._config.stream_camera_height,
            )
            # MuJoCo EGL frames are vertically flipped
            img = Image.fromarray(frame[::-1])
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=self._config.stream_jpeg_quality)
            return buf.getvalue()
        except Exception:
            return None

    def close(self) -> None:
        if self._env is not None:
            self._env.close()

    def _to_obs(self, raw: dict[str, Any]) -> LiberoObservation:
        eef = raw.get("robot0_eef_pos", (0.0, 0.0, 0.35))
        ee_xyz: Vec3 = (round(float(eef[0]), 4), round(float(eef[1]), 4), round(float(eef[2]), 4))
        gq = raw.get("robot0_gripper_qpos", [0.04, -0.04])
        grip_width = float(abs(gq[0]) + abs(gq[1])) if len(gq) >= 2 else 0.04
        holding = 0.008 < grip_width < 0.065

        # Estimate contact force magnitude from MuJoCo sim contacts when available
        contact_force = 0.0
        try:
            sim = self._env.sim
            contact_force = float(min(30.0, sim.data.ncon * 0.8))
        except Exception:
            pass

        return LiberoObservation(
            ee_pos_xyz=ee_xyz,
            gripper_qpos=grip_width,
            gripper_holding=holding,
            contact_force_n=contact_force,
            scene_objects=DryRunLiberoBackend.DEFAULT_OBJECTS,
            policy_rgb=raw.get("agentview_image"),
        )


class HeadlessLiberoRunner:
    """20Hz control loop connecting EnvBackend + PolicyAdapter + TrajectorySmoother + PhysicalFaultMonitor."""

    def __init__(
        self,
        config: LiberoSimConfig | None = None,
        *,
        backend: EnvBackend | None = None,
        policy: LiberoPolicyAdapter | None = None,
        sender: str = "sim-libero",
    ) -> None:
        self.config = config or LiberoSimConfig()
        self._sender = sender
        self.backend: EnvBackend = backend or (
            RealLiberoBackend(self.config) if self.config.backend == "libero" else DryRunLiberoBackend(self.config)
        )
        if policy is not None:
            self.policy = policy
        elif self.config.policy == "smolvla":
            self.policy = SmolVLAPolicyAdapter()
        else:
            self.policy = GeometricPrimitivePolicy(
                handover_pose_xyz=self.config.handover_pose_xyz,
                max_step_delta_m=self.config.max_step_delta_m,
            )

        self.smoother = TrajectorySmoother(
            home_pose_xyz=self.config.home_pose_xyz,
            table_safe_z=self.config.table_safe_z,
            max_step_delta_m=self.config.max_step_delta_m,
        )
        self.fault_monitor = PhysicalFaultMonitor(self.config)

        self.obs: LiberoObservation = self.backend.reset()
        self.fsm_phase: str = "IDLE"
        self.command_epoch: int = 0
        self.sim_step: int = 0
        self._seq: int = 0
        self._active_task: TaskSpec | None = None
        self._pending_task: TaskSpec | None = None
        self._grasp_emitted: bool = False

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _emit_event(
        self,
        *,
        priority: EventPriority,
        code: BodyEventCode,
        recoverable: bool = True,
        injected: bool = False,
        human_readable: str = "",
        detect_latency_ms: float = 12.0,
    ) -> MessageEnvelope:
        payload = BodyEventPayload(
            event_id=f"evt_{uuid4().hex[:8]}",
            priority=priority,
            code=code,
            task_id=self._active_task.task_id if self._active_task else None,
            recoverable=recoverable,
            injected=injected,
            robot_state=RobotStateSnapshot(
                fsm_phase=self.fsm_phase,
                chunk_index=self.smoother.chunk_index,
                chunk_total=self.smoother.chunk_total,
                gripper_holding=self.obs.gripper_holding,
                ee_pos_xyz=self.obs.ee_pos_xyz,
                contact_force_n=self.obs.contact_force_n,
                speed_scale=self.smoother.speed_scale,
            ),
            human_readable=human_readable,
            metrics=BodyEventMetrics(sim_step=self.sim_step, detect_latency_ms=detect_latency_ms),
        )
        return MessageEnvelope.wrap(
            sender=self._sender,
            msg_type=MessageType.BODY_EVENT,
            payload=payload,
            command_epoch=self.command_epoch,
            seq=self._next_seq(),
        )

    def _emit_fault(self, fault: DetectedFault) -> MessageEnvelope:
        if fault.priority == EventPriority.P0:
            self.smoother.halt()
            if fault.code == BodyEventCode.OBJECT_SLIP:
                self.backend.force_release_object()
                self.obs.gripper_holding = False
                self.fsm_phase = "HOVER_AFTER_SLIP"
            elif fault.code == BodyEventCode.COLLISION_DETECTED:
                self.fsm_phase = "COLLISION_HOLD"
            else:
                self.fsm_phase = "SAFETY_HOLD"
        return self._emit_event(
            priority=fault.priority,
            code=fault.code,
            recoverable=fault.recoverable,
            injected=fault.injected,
            human_readable=fault.human_readable,
            detect_latency_ms=14.0,
        )

    def _start_task(self, task: TaskSpec) -> None:
        self._active_task = task
        self._pending_task = None
        self._grasp_emitted = False
        self.fault_monitor.reset()
        chunk = self.policy.predict_chunk(task=task, obs=self.obs)
        self.smoother.load_chunk(chunk, retracting=False)
        self.fsm_phase = chunk[0].phase if chunk else "IDLE"

    def apply_command(
        self,
        envelope: MessageEnvelope,
        cmd: ControlCommandPayload,
        *,
        now_ms: float | None = None,
    ) -> list[MessageEnvelope]:
        if cmd.action == ControlAction.FAULT_INJECT and cmd.fault_inject is not None:
            fault = self.fault_monitor.inject(cmd.fault_inject.fault_code, detail=cmd.fault_inject.detail, now_ms=now_ms)
            return [self._emit_fault(fault)] if fault is not None else []

        self.command_epoch = envelope.command_epoch
        if cmd.modulation is not None:
            self.smoother.set_speed_scale(cmd.modulation.speed_scale)

        if cmd.action == ControlAction.ESTOP:
            self.smoother.halt()
            self.fsm_phase = "ESTOP_HOLD"
            return []

        if cmd.action == ControlAction.RESUME:
            self.smoother.halt()
            self._active_task = None
            self._pending_task = None
            self.fsm_phase = "IDLE"
            return [self._emit_event(priority=EventPriority.P2, code=BodyEventCode.PROGRESS_SNAPSHOT, human_readable="LIBERO 机械臂已解除锁定并回到空闲态。")]

        if cmd.action == ControlAction.TASK_MODULATE:
            return [
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"LIBERO 速度系数已调制为 {self.smoother.speed_scale:.2f}x。",
                )
            ]

        if cmd.action == ControlAction.TASK_START and cmd.task is not None:
            self._start_task(cmd.task)
            return [
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"LIBERO 开始执行：{cmd.task.instruction}",
                )
            ]

        if cmd.action == ControlAction.TASK_PREEMPT and cmd.task is not None:
            self._pending_task = cmd.task
            retract_mode = cmd.preempt_policy.retract_mode if cmd.preempt_policy else RetractMode.AUTO_SAFE
            retract_h = cmd.preempt_policy.retract_height_m if cmd.preempt_policy else 0.15
            retract_chunk = self.smoother.build_retract_chunk(
                current_ee=self.obs.ee_pos_xyz,
                retract_mode=retract_mode,
                gripper_holding=self.obs.gripper_holding,
                retract_height_m=retract_h,
            )
            self.smoother.load_chunk(retract_chunk, retracting=True)
            self.fsm_phase = retract_chunk[0].phase if retract_chunk else "RETRACTING"
            return [
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable="正在平滑截断原轨迹并安全回退。",
                )
            ]

        return []

    def step(self, *, now_ms: float | None = None) -> list[MessageEnvelope]:
        self.sim_step += 1
        if not self.smoother.active:
            return []

        step, completed = self.smoother.next_step()
        if step is None:
            return []

        self.obs = self.backend.step(step)
        self.fsm_phase = step.phase

        # Physical anomaly inspection on every 20Hz step
        fault = self.fault_monitor.inspect(self.obs, phase=self.fsm_phase, now_ms=now_ms)
        if fault is not None:
            return [self._emit_fault(fault)]

        events: list[MessageEnvelope] = []
        if not self.smoother.is_retracting and step.phase == "LIFTING" and not self._grasp_emitted:
            self._grasp_emitted = True
            events.append(
                self._emit_event(
                    priority=EventPriority.P1,
                    code=BodyEventCode.GRASP_SUCCESS,
                    human_readable="LIBERO 夹爪已抓稳目标，开始抬升。",
                )
            )

        if completed:
            if self.smoother.is_retracting:
                events.append(
                    self._emit_event(
                        priority=EventPriority.P1,
                        code=BodyEventCode.RETRACT_DONE,
                        human_readable="安全回退完成，准备切换新目标。",
                    )
                )
                if self._pending_task is not None:
                    self._start_task(self._pending_task)
                    events.append(
                        self._emit_event(
                            priority=EventPriority.P2,
                            code=BodyEventCode.PROGRESS_SNAPSHOT,
                            human_readable=f"开始执行新任务：{self._active_task.instruction if self._active_task else ''}",
                        )
                    )
                else:
                    self.fsm_phase = "IDLE"
            else:
                events.append(
                    self._emit_event(
                        priority=EventPriority.P1,
                        code=BodyEventCode.TASK_COMPLETED,
                        human_readable="LIBERO 任务已完成。",
                    )
                )
                self._active_task = None
                self.fsm_phase = "IDLE"
        elif self.sim_step % self.config.p2_emit_interval_steps == 0:
            events.append(
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"执行中：{self.fsm_phase} ({self.smoother.chunk_index}/{self.smoother.chunk_total})",
                )
            )

        return events
