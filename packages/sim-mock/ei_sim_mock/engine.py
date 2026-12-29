from __future__ import annotations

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

from .policy_adapter import PolicyAdapter, ScriptedKinematicPolicy, Vec3, Waypoint


class MockArmEngine:
    """20Hz zero-GPU kinematic simulator implementing Action Chunks, L1 modulation, L2 safe retract, and fault injection."""

    DEFAULT_OBJECTS: dict[str, Vec3] = {
        "red_cup": (0.42, -0.14, 0.10),
        "medicine_box": (0.40, 0.15, 0.10),
        "blue_bowl": (0.34, 0.02, 0.08),
    }

    def __init__(
        self,
        policy: PolicyAdapter | None = None,
        *,
        sender: str = "sim-mock",
        p2_emit_interval_steps: int = 4,
        fault_debounce_ms: float = 1500.0,
    ) -> None:
        self._policy = policy or ScriptedKinematicPolicy()
        self._sender = sender
        self._p2_interval = max(1, p2_emit_interval_steps)
        self._fault_debounce_ms = fault_debounce_ms

        self.scene_objects: dict[str, Vec3] = dict(self.DEFAULT_OBJECTS)
        self.ee_pos_xyz: Vec3 = ScriptedKinematicPolicy.HOME_POSE
        self.fsm_phase: str = "IDLE"
        self.gripper_holding: bool = False
        self.contact_force_n: float = 0.0
        self.speed_scale: float = 1.0
        self.command_epoch: int = 0
        self.sim_step: int = 0
        self._seq: int = 0

        self._active_task: TaskSpec | None = None
        self._pending_task: TaskSpec | None = None
        self._chunk: list[Waypoint] = []
        self._chunk_cursor: float = 0.0
        self._grasp_emitted: bool = False
        self._retracting: bool = False
        self._halted: bool = False
        self._last_fault_ms: dict[BodyEventCode, float] = {}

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
        chunk_total = len(self._chunk)
        chunk_index = min(chunk_total, int(self._chunk_cursor))
        payload = BodyEventPayload(
            event_id=f"evt_{uuid4().hex[:8]}",
            priority=priority,
            code=code,
            task_id=self._active_task.task_id if self._active_task else None,
            recoverable=recoverable,
            injected=injected,
            robot_state=RobotStateSnapshot(
                fsm_phase=self.fsm_phase,
                chunk_index=chunk_index,
                chunk_total=chunk_total,
                gripper_holding=self.gripper_holding,
                ee_pos_xyz=self.ee_pos_xyz,
                contact_force_n=self.contact_force_n,
                speed_scale=self.speed_scale,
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

    def _start_task_chunk(self, task: TaskSpec) -> None:
        self._active_task = task
        self._pending_task = None
        self._retracting = False
        self._halted = False
        self._grasp_emitted = False
        self.contact_force_n = 0.0
        self._chunk = self._policy.generate_chunk(
            task=task,
            current_ee=self.ee_pos_xyz,
            scene_objects=self.scene_objects,
        )
        self._chunk_cursor = 0.0
        self.fsm_phase = self._chunk[0].phase if self._chunk else "IDLE"

    def apply_command(
        self,
        envelope: MessageEnvelope,
        cmd: ControlCommandPayload,
        *,
        now_ms: float | None = None,
    ) -> list[MessageEnvelope]:
        out: list[MessageEnvelope] = []

        if cmd.action == ControlAction.FAULT_INJECT and cmd.fault_inject is not None:
            return self.inject_fault(cmd.fault_inject.fault_code, detail=cmd.fault_inject.detail, now_ms=now_ms)

        # Update epoch for non-fault commands
        self.command_epoch = envelope.command_epoch

        if cmd.modulation is not None:
            self.speed_scale = cmd.modulation.speed_scale

        if cmd.action == ControlAction.ESTOP:
            self._halted = True
            self._retracting = False
            self._chunk = []
            self._chunk_cursor = 0.0
            self.fsm_phase = "ESTOP_HOLD"
            return out

        if cmd.action == ControlAction.RESUME:
            self._halted = False
            self._retracting = False
            self._active_task = None
            self._pending_task = None
            self._chunk = []
            self._chunk_cursor = 0.0
            self.contact_force_n = 0.0
            self.fsm_phase = "IDLE"
            out.append(self._emit_event(priority=EventPriority.P2, code=BodyEventCode.PROGRESS_SNAPSHOT, human_readable="机械臂已解除锁定并回到空闲态。"))
            return out

        if cmd.action == ControlAction.TASK_MODULATE:
            out.append(
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"速度系数已实时调制为 {self.speed_scale:.2f}x。",
                )
            )
            return out

        if cmd.action == ControlAction.TASK_START and cmd.task is not None:
            self._start_task_chunk(cmd.task)
            out.append(
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"开始执行任务：{cmd.task.instruction}",
                )
            )
            return out

        if cmd.action == ControlAction.TASK_PREEMPT and cmd.task is not None:
            self._halted = False
            self._retracting = True
            self._pending_task = cmd.task
            retract_mode = cmd.preempt_policy.retract_mode if cmd.preempt_policy else RetractMode.AUTO_SAFE
            hold_and_lift = retract_mode == RetractMode.HOLD_AND_LIFT or (
                retract_mode == RetractMode.AUTO_SAFE and self.gripper_holding
            )
            retract_h = cmd.preempt_policy.retract_height_m if cmd.preempt_policy else 0.15
            if isinstance(self._policy, ScriptedKinematicPolicy):
                self._chunk = self._policy.generate_retract_chunk(
                    current_ee=self.ee_pos_xyz,
                    hold_and_lift=hold_and_lift,
                    retract_height_m=retract_h,
                )
            else:
                self._chunk = []
            self._chunk_cursor = 0.0
            self.fsm_phase = "RETRACTING"
            out.append(
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable="正在平滑截断原轨迹并安全回退。",
                )
            )
            return out

        return out

    def inject_fault(
        self,
        fault_code: BodyEventCode,
        *,
        detail: str | None = None,
        now_ms: float | None = None,
    ) -> list[MessageEnvelope]:
        current_ms = now_ms if now_ms is not None else now_mono_ms()
        last_ms = self._last_fault_ms.get(fault_code)
        if last_ms is not None and (current_ms - last_ms) < self._fault_debounce_ms:
            return []
        self._last_fault_ms[fault_code] = current_ms

        if fault_code == BodyEventCode.TARGET_OCCLUDED:
            return [
                self._emit_event(
                    priority=EventPriority.P1,
                    code=fault_code,
                    recoverable=True,
                    injected=True,
                    human_readable=detail or "目标物体暂时被遮挡。",
                )
            ]

        # P0 faults halt motion safely
        self._halted = True
        self._retracting = False
        recoverable = fault_code not in (BodyEventCode.COLLISION_DETECTED, BodyEventCode.SAFETY_LIMIT)
        if fault_code == BodyEventCode.OBJECT_SLIP:
            self.gripper_holding = False
            self.fsm_phase = "HOVER_AFTER_SLIP"
            msg = detail or "目标物体从夹爪滑脱，机械臂已安全悬停。"
        elif fault_code == BodyEventCode.COLLISION_DETECTED:
            self.contact_force_n = 18.5
            self.fsm_phase = "COLLISION_HOLD"
            msg = detail or "检测到碰撞接触力异常（18.5N），已触发安全悬停。"
        elif fault_code == BodyEventCode.GRASP_MISS:
            self.gripper_holding = False
            self.fsm_phase = "HOVER_AFTER_MISS"
            msg = detail or "夹爪闭合后未检测到目标物体（抓空）。"
        else:
            self.fsm_phase = "SAFETY_HOLD"
            msg = detail or f"触发底层安全异常：{fault_code.value}"

        return [
            self._emit_event(
                priority=EventPriority.P0,
                code=fault_code,
                recoverable=recoverable,
                injected=True,
                human_readable=msg,
                detect_latency_ms=14.2,
            )
        ]

    def step(self) -> list[MessageEnvelope]:
        """Advance simulation by one 20Hz tick (50ms)."""
        self.sim_step += 1
        if self._halted or not self._chunk:
            return []

        events: list[MessageEnvelope] = []
        self._chunk_cursor += self.speed_scale
        idx = min(len(self._chunk) - 1, int(self._chunk_cursor))
        wp = self._chunk[idx]
        self.ee_pos_xyz = wp.ee_pos_xyz
        self.fsm_phase = wp.phase
        self.gripper_holding = wp.gripper_closed

        # Emit P1 GRASP_SUCCESS once upon entering LIFTING
        if not self._retracting and wp.phase == "LIFTING" and not self._grasp_emitted:
            self._grasp_emitted = True
            events.append(
                self._emit_event(
                    priority=EventPriority.P1,
                    code=BodyEventCode.GRASP_SUCCESS,
                    human_readable="已稳妥抓取目标物体，开始抬升。",
                )
            )

        # Check chunk completion
        if self._chunk_cursor >= len(self._chunk):
            if self._retracting:
                self._retracting = False
                self.gripper_holding = False
                events.append(
                    self._emit_event(
                        priority=EventPriority.P1,
                        code=BodyEventCode.RETRACT_DONE,
                        human_readable="安全回退完成，准备切换新目标。",
                    )
                )
                if self._pending_task is not None:
                    self._start_task_chunk(self._pending_task)
                    events.append(
                        self._emit_event(
                            priority=EventPriority.P2,
                            code=BodyEventCode.PROGRESS_SNAPSHOT,
                            human_readable=f"开始执行新任务：{self._active_task.instruction if self._active_task else ''}",
                        )
                    )
                else:
                    self._chunk = []
                    self.fsm_phase = "IDLE"
            else:
                events.append(
                    self._emit_event(
                        priority=EventPriority.P1,
                        code=BodyEventCode.TASK_COMPLETED,
                        human_readable="任务已完成并稳妥交付。",
                    )
                )
                self._chunk = []
                self._active_task = None
                self.gripper_holding = False
                self.fsm_phase = "IDLE"
        elif self.sim_step % self._p2_interval == 0:
            events.append(
                self._emit_event(
                    priority=EventPriority.P2,
                    code=BodyEventCode.PROGRESS_SNAPSHOT,
                    human_readable=f"执行中：{self.fsm_phase} ({idx + 1}/{len(self._chunk)})",
                )
            )

        return events
