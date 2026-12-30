from __future__ import annotations

from dataclasses import dataclass, field

from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ComplianceLevel,
    ControlAction,
    ControlCommandPayload,
    EnvelopeMeta,
    EventPriority,
    FsmState,
    InterruptLevel,
    LatencySpanPayload,
    MessageEnvelope,
    MessageType,
    MotionModulation,
    PreemptPolicy,
    RecoveryAction,
    RetractMode,
    SourcePath,
    TaskSpec,
    TruncateMode,
    now_mono_ms,
)

from .config import CoreConfig
from .fsm import EmbodiedFSM
from .repair import ActiveSpeechState, RepairEngine

PRIORITY_RANK: dict[str, int] = {
    InterruptLevel.L3.value: 60,
    EventPriority.P0.value: 50,
    InterruptLevel.L2.value: 40,
    InterruptLevel.L1.value: 30,
    EventPriority.P1.value: 20,
    InterruptLevel.L0.value: 10,
    EventPriority.P2.value: 5,
}


@dataclass(slots=True)
class ArbitrationResult:
    """Outputs emitted atomically by a single arbitration step."""

    accepted: bool
    reason: str
    to_body: list[MessageEnvelope] = field(default_factory=list)
    to_voice: list[MessageEnvelope] = field(default_factory=list)
    telemetry: list[MessageEnvelope] = field(default_factory=list)


class DualSourceArbiter:
    """Single-threaded deterministic arbiter bridging Voice Brain (L0-L3) and Body (P0-P2)."""

    def __init__(
        self,
        config: CoreConfig | None = None,
        fsm: EmbodiedFSM | None = None,
        repair_engine: RepairEngine | None = None,
        sender: str = "ei_core",
    ) -> None:
        self.config = config or CoreConfig()
        self.fsm = fsm or EmbodiedFSM(sender=sender)
        self.repair_engine = repair_engine or RepairEngine()
        self._sender = sender
        self._last_p0_mono_ms: dict[BodyEventCode, float] = {}
        self._base_speed_scale: float = 1.0
        self._current_speed_scale: float = 1.0
        self._current_compliance: ComplianceLevel = ComplianceLevel.NORMAL

    @property
    def base_speed_scale(self) -> float:
        return self._base_speed_scale

    @property
    def current_speed_scale(self) -> float:
        return self._current_speed_scale

    def _wrap(
        self,
        msg_type: MessageType,
        payload,
        *,
        turn_id: str | None = None,
        meta: EnvelopeMeta | None = None,
    ) -> MessageEnvelope:
        return MessageEnvelope.wrap(
            sender=self._sender,
            msg_type=msg_type,
            payload=payload,
            command_epoch=self.fsm.command_epoch,
            seq=self.fsm.next_seq(),
            turn_id=turn_id,
            meta=meta,
        )

    def _latency_env(
        self,
        span_name: str,
        start_ms: float,
        end_ms: float,
        *,
        category: str = "middleware",
        turn_id: str | None = None,
    ) -> MessageEnvelope:
        dur = round(max(0.0, end_ms - start_ms), 3)
        return self._wrap(
            MessageType.LATENCY_SPAN,
            LatencySpanPayload(
                span_name=span_name,
                duration_ms=dur,
                start_mono_ms=start_ms,
                end_mono_ms=end_ms,
                category=category,  # type: ignore[arg-type]
                turn_id=turn_id,
            ),
            turn_id=turn_id,
        )

    def handle_user_command(
        self,
        *,
        interrupt_level: InterruptLevel,
        source_path: SourcePath = SourcePath.SEMANTIC_LLM,
        task: TaskSpec | None = None,
        modulation: MotionModulation | None = None,
        reason: str | None = None,
        turn_id: str | None = None,
        meta: EnvelopeMeta | None = None,
    ) -> ArbitrationResult:
        t0 = now_mono_ms()

        if interrupt_level == InterruptLevel.L0:
            return ArbitrationResult(accepted=True, reason="L0 backchannel ignored for motion")

        if interrupt_level == InterruptLevel.L3:
            if self.fsm.state == FsmState.ESTOP:
                return ArbitrationResult(
                    accepted=False,
                    reason="Already locked in ESTOP (duplicate L3 suppressed)",
                )
            self.fsm.bump_epoch()
            self.fsm.set_tasks(active=None, pending=None, reset_retries=True)
            res = ArbitrationResult(accepted=True, reason="L3 ESTOP dispatched")
            tr = self.fsm.transition(FsmState.ESTOP, reason=reason or "User L3 ESTOP", turn_id=turn_id)
            if tr:
                res.telemetry.append(tr)
            cmd = ControlCommandPayload(
                action=ControlAction.ESTOP,
                interrupt_level=InterruptLevel.L3,
                source_path=source_path,
                reason=reason or "User L3 emergency stop",
            )
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id, meta=meta))
            t1 = now_mono_ms()
            res.telemetry.append(self._latency_env("L3 ESTOP 仲裁下发", t0, t1, turn_id=turn_id))
            return res

        if self.fsm.state == FsmState.ESTOP:
            return ArbitrationResult(
                accepted=False,
                reason="Rejected: FSM is locked in ESTOP (explicit RESUME required)",
            )

        if interrupt_level == InterruptLevel.L1:
            if modulation is None:
                return ArbitrationResult(accepted=False, reason="L1 requires modulation payload")
            if self.fsm.state not in (FsmState.EXECUTING, FsmState.PLANNING):
                return ArbitrationResult(
                    accepted=False,
                    reason=f"L1 modulation ignored in state={self.fsm.state.value}",
                )
            if (
                abs(modulation.speed_scale - self._current_speed_scale) < 0.02
                and modulation.compliance == self._current_compliance
                and not modulation.delta_hint
            ):
                return ArbitrationResult(
                    accepted=False,
                    reason="L1 modulation suppressed within deadband (<0.02x)",
                )
            self._current_speed_scale = modulation.speed_scale
            self._current_compliance = modulation.compliance
            cmd = ControlCommandPayload(
                action=ControlAction.TASK_MODULATE,
                interrupt_level=InterruptLevel.L1,
                source_path=source_path,
                modulation=modulation,
                reason=reason,
            )
            res = ArbitrationResult(accepted=True, reason="L1 TASK_MODULATE dispatched")
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id, meta=meta))
            t1 = now_mono_ms()
            res.telemetry.append(self._latency_env("L1 动作调制仲裁", t0, t1, turn_id=turn_id))
            return res

        if interrupt_level == InterruptLevel.L2:
            if task is None:
                return ArbitrationResult(accepted=False, reason="L2 requires task payload")
            self.fsm.bump_epoch()
            if modulation is not None:
                self._base_speed_scale = modulation.speed_scale
                self._current_speed_scale = modulation.speed_scale
                self._current_compliance = modulation.compliance
            else:
                self._base_speed_scale = 1.0
                self._current_speed_scale = 1.0
                self._current_compliance = ComplianceLevel.NORMAL

            res = ArbitrationResult(accepted=True, reason="L2 task accepted")
            if self.fsm.state in (FsmState.IDLE, FsmState.REPAIRING, FsmState.PAUSED):
                self.fsm.set_tasks(active=task, pending=None, reset_retries=True)
                tr = self.fsm.transition(FsmState.PLANNING, reason=f"Start task {task.task_id}", turn_id=turn_id)
                if tr:
                    res.telemetry.append(tr)
                cmd = ControlCommandPayload(
                    action=ControlAction.TASK_START,
                    interrupt_level=InterruptLevel.L2,
                    source_path=source_path,
                    task=task,
                    modulation=modulation,
                    reason=reason,
                )
                res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id, meta=meta))
                t1 = now_mono_ms()
                res.telemetry.append(self._latency_env("L2 任务启动仲裁", t0, t1, turn_id=turn_id))
                return res

            retract_mode = (
                RetractMode.PUT_DOWN_AND_RELEASE if self.fsm.gripper_holding else RetractMode.RETRACT_TO_HOME
            )
            self.fsm.set_tasks(active=self.fsm.active_task, pending=task, reset_retries=True)
            tr = self.fsm.transition(
                FsmState.RETRACTING,
                reason=f"L2 preempt -> {task.task_id} (retract={retract_mode.value})",
                turn_id=turn_id,
            )
            if tr:
                res.telemetry.append(tr)
            cmd = ControlCommandPayload(
                action=ControlAction.TASK_PREEMPT,
                interrupt_level=InterruptLevel.L2,
                source_path=source_path,
                task=task,
                preempt_policy=PreemptPolicy(
                    truncate_mode=TruncateMode.SMOOTH_DECEL,
                    retract_mode=retract_mode,
                ),
                modulation=modulation,
                reason=reason,
            )
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id, meta=meta))
            t1 = now_mono_ms()
            res.telemetry.append(self._latency_env("L2 抢占回退仲裁", t0, t1, turn_id=turn_id))
            return res

        return ArbitrationResult(accepted=False, reason=f"Unhandled interrupt_level={interrupt_level}")

    def handle_resume(
        self,
        *,
        source_path: SourcePath = SourcePath.SEMANTIC_LLM,
        reason: str = "User confirmed resume",
        turn_id: str | None = None,
    ) -> ArbitrationResult:
        if self.fsm.state not in (FsmState.ESTOP, FsmState.PAUSED, FsmState.REPAIRING):
            return ArbitrationResult(accepted=False, reason=f"Cannot RESUME from state={self.fsm.state.value}")
        self.fsm.bump_epoch()
        self.fsm.set_tasks(active=None, pending=None, reset_retries=True)
        self._base_speed_scale = 1.0
        self._current_speed_scale = 1.0
        self._current_compliance = ComplianceLevel.NORMAL
        res = ArbitrationResult(accepted=True, reason="FSM resumed to IDLE")
        tr = self.fsm.transition(FsmState.IDLE, reason=reason, turn_id=turn_id)
        if tr:
            res.telemetry.append(tr)
        cmd = ControlCommandPayload(action=ControlAction.RESUME, source_path=source_path, reason=reason)
        res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id))
        return res

    def handle_body_event(
        self,
        envelope: MessageEnvelope,
        event: BodyEventPayload,
        *,
        speech: ActiveSpeechState | None = None,
        now_ms: float | None = None,
    ) -> ArbitrationResult:
        t0 = now_mono_ms()

        if envelope.command_epoch != self.fsm.command_epoch:
            if event.priority == EventPriority.P0 and not event.recoverable:
                pass
            else:
                return ArbitrationResult(
                    accepted=False,
                    reason=(
                        f"Dropped stale BODY_EVENT epoch={envelope.command_epoch} "
                        f"(current={self.fsm.command_epoch}, code={event.code.value})"
                    ),
                )

        self.fsm.gripper_holding = event.robot_state.gripper_holding

        if event.priority == EventPriority.P2:
            res = ArbitrationResult(accepted=True, reason="P2 snapshot recorded")
            if self.fsm.state == FsmState.PLANNING and event.robot_state.chunk_total > 0:
                tr = self.fsm.transition(
                    FsmState.EXECUTING,
                    reason="First action chunk active",
                    trigger_msg_id=envelope.msg_id,
                    turn_id=envelope.turn_id,
                )
                if tr:
                    res.telemetry.append(tr)
            return res

        if event.priority == EventPriority.P1:
            res = ArbitrationResult(accepted=True, reason=f"P1 {event.code.value} processed")
            if event.metrics.detect_latency_ms > 0:
                res.telemetry.append(
                    self._latency_env(
                        f"本体检测 ({event.code.value})",
                        t0 - event.metrics.detect_latency_ms,
                        t0,
                        category="body",
                        turn_id=envelope.turn_id,
                    )
                )
            if event.code == BodyEventCode.RETRACT_DONE and self.fsm.state == FsmState.RETRACTING:
                next_task = self.fsm.pending_task
                if next_task is not None:
                    self.fsm.set_tasks(active=next_task, pending=None)
                    tr = self.fsm.transition(
                        FsmState.PLANNING,
                        reason=f"Retract done -> planning {next_task.task_id}",
                        trigger_msg_id=envelope.msg_id,
                        turn_id=envelope.turn_id,
                    )
                    if tr:
                        res.telemetry.append(tr)
                else:
                    tr = self.fsm.transition(FsmState.IDLE, reason="Retract done -> IDLE", trigger_msg_id=envelope.msg_id)
                    if tr:
                        res.telemetry.append(tr)
            elif event.code == BodyEventCode.TASK_COMPLETED:
                self.fsm.set_tasks(active=None, pending=None, reset_retries=True)
                tr = self.fsm.transition(
                    FsmState.IDLE,
                    reason=f"Task {event.task_id} completed",
                    trigger_msg_id=envelope.msg_id,
                    turn_id=envelope.turn_id,
                )
                if tr:
                    res.telemetry.append(tr)
            return res

        current_ms = now_ms if now_ms is not None else t0

        if self.fsm.state == FsmState.IDLE and event.recoverable:
            return ArbitrationResult(
                accepted=False,
                reason=f"Ignored recoverable P0 {event.code.value} while FSM is IDLE",
            )

        if self.fsm.state in (FsmState.REPAIRING, FsmState.ESTOP):
            return ArbitrationResult(
                accepted=False,
                reason=f"Suppressed re-entrant P0 {event.code.value} while in state={self.fsm.state.value}",
            )

        last_ms = self._last_p0_mono_ms.get(event.code)
        if last_ms is not None and (current_ms - last_ms) < self.config.p0_cooldown_ms:
            return ArbitrationResult(
                accepted=False,
                reason=f"Suppressed P0 {event.code.value} within cooldown ({current_ms - last_ms:.1f}ms)",
            )
        self._last_p0_mono_ms[event.code] = current_ms

        if not event.recoverable:
            recovery = RecoveryAction.ESTOP_LOCK
        else:
            recovery = self.config.recovery_policies.get(event.code, RecoveryAction.HOVER_WAIT_CONFIRM)
            if recovery == RecoveryAction.AUTO_RETRY_ONCE and self.fsm.retry_count >= self.config.max_auto_retries:
                recovery = RecoveryAction.HOVER_WAIT_CONFIRM

        res = ArbitrationResult(accepted=True, reason=f"P0 {event.code.value} -> {recovery.value}")

        if event.metrics.detect_latency_ms > 0:
            res.telemetry.append(
                self._latency_env(
                    f"P0 物理检测 ({event.code.value})",
                    t0 - event.metrics.detect_latency_ms,
                    t0,
                    category="body",
                    turn_id=envelope.turn_id,
                )
            )

        if recovery == RecoveryAction.ESTOP_LOCK:
            self.fsm.bump_epoch()
            self.fsm.set_tasks(active=None, pending=None, reset_retries=True)
            tr = self.fsm.transition(
                FsmState.ESTOP,
                reason=f"P0 unrecoverable {event.code.value}",
                trigger_msg_id=envelope.msg_id,
                turn_id=envelope.turn_id,
            )
            if tr:
                res.telemetry.append(tr)
            estop_cmd = ControlCommandPayload(
                action=ControlAction.ESTOP,
                source_path=SourcePath.FAST_PATH,
                reason=f"Safety lock on P0 {event.code.value}",
            )
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, estop_cmd, turn_id=envelope.turn_id))
        elif recovery == RecoveryAction.AUTO_RETRY_ONCE and self.fsm.active_task is not None:
            self.fsm.increment_retry()
            self.fsm.bump_epoch()
            retry_task = self.fsm.active_task
            tr = self.fsm.transition(
                FsmState.PLANNING,
                reason=f"P0 {event.code.value} auto-retry #{self.fsm.retry_count}",
                trigger_msg_id=envelope.msg_id,
                turn_id=envelope.turn_id,
            )
            if tr:
                res.telemetry.append(tr)
            retry_cmd = ControlCommandPayload(
                action=ControlAction.TASK_PREEMPT,
                interrupt_level=InterruptLevel.L2,
                source_path=SourcePath.FAST_PATH,
                task=retry_task,
                preempt_policy=PreemptPolicy(
                    truncate_mode=TruncateMode.SMOOTH_DECEL,
                    retract_mode=RetractMode.RETRACT_TO_HOME,
                ),
                reason=f"Auto-retry after {event.code.value}",
            )
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, retry_cmd, turn_id=envelope.turn_id))
        else:
            tr = self.fsm.transition(
                FsmState.REPAIRING,
                reason=f"P0 {event.code.value} hover & wait confirm",
                trigger_msg_id=envelope.msg_id,
                turn_id=envelope.turn_id,
            )
            if tr:
                res.telemetry.append(tr)

        repair_payload = self.repair_engine.build_repair(
            event=event,
            recovery_action=recovery,
            speech=speech or ActiveSpeechState(),
        )
        res.to_voice.append(
            self._wrap(MessageType.REPAIR_INJECTION, repair_payload, turn_id=envelope.turn_id)
        )
        t1 = now_mono_ms()
        res.telemetry.append(self._latency_env("P0 -> REPAIR_INJECTION 组装", t0, t1, turn_id=envelope.turn_id))
        return res
