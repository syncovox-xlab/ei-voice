from __future__ import annotations

from dataclasses import dataclass, field

from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    ControlAction,
    ControlCommandPayload,
    EnvelopeMeta,
    EventPriority,
    FsmState,
    InterruptLevel,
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

# Deterministic Dual-Source Priority Rank (higher number = higher priority):
# L3 > P0 > L2 > L1 > P1 > L0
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
    """Single-threaded deterministic arbiter bridging Voice Brain (L0-L3) and Body (P0-P2).

    Enforces all 6 defensive rules from docs/02-protocol.md:
    1. Monotonic `command_epoch` fencing (stale body events dropped)
    2. Exact/estimated TTS watermark propagation for Self-Barge-in
    3. P0 cooldown & REPAIRING/ESTOP re-entrancy suppression
    4. Deterministic priority ordering: L3 > P0 > L2 > L1 > P1 > L0
    5. Holding-aware L2 safe retract policy
    6. Clean event/telemetry emission for recorder & 3-pane console
    """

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
        self._current_speed_scale: float = 1.0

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
        # L0: Backchannel / small talk -> never interrupt robot
        if interrupt_level == InterruptLevel.L0:
            return ArbitrationResult(accepted=True, reason="L0 backchannel ignored for motion")

        # L3: Highest priority emergency stop -> always accepted, bypasses everything
        if interrupt_level == InterruptLevel.L3:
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
            return res

        # ESTOP lock check: L1/L2 cannot override ESTOP without explicit RESUME
        if self.fsm.state == FsmState.ESTOP:
            return ArbitrationResult(
                accepted=False,
                reason="Rejected: FSM is locked in ESTOP (explicit RESUME required)",
            )

        # L1: Live modulation (only meaningful when PLANNING or EXECUTING)
        if interrupt_level == InterruptLevel.L1:
            if modulation is None:
                return ArbitrationResult(accepted=False, reason="L1 requires modulation payload")
            if self.fsm.state not in (FsmState.EXECUTING, FsmState.PLANNING):
                return ArbitrationResult(
                    accepted=False,
                    reason=f"L1 modulation ignored in state={self.fsm.state.value}",
                )
            self._current_speed_scale = modulation.speed_scale
            cmd = ControlCommandPayload(
                action=ControlAction.TASK_MODULATE,
                interrupt_level=InterruptLevel.L1,
                source_path=source_path,
                modulation=modulation,
                reason=reason,
            )
            res = ArbitrationResult(accepted=True, reason="L1 TASK_MODULATE dispatched")
            res.to_body.append(self._wrap(MessageType.CONTROL_COMMAND, cmd, turn_id=turn_id, meta=meta))
            return res

        # L2: Start task (if IDLE/REPAIRING/PAUSED) or preempt active task (if PLANNING/EXECUTING/RETRACTING)
        if interrupt_level == InterruptLevel.L2:
            if task is None:
                return ArbitrationResult(accepted=False, reason="L2 requires task payload")
            self.fsm.bump_epoch()
            if modulation is not None:
                self._current_speed_scale = modulation.speed_scale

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
                return res

            # Currently busy (PLANNING / EXECUTING / RETRACTING): safe retract then replan
            retract_mode = (
                RetractMode.HOLD_AND_LIFT if self.fsm.gripper_holding else RetractMode.RETRACT_TO_HOME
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
        # Rule 1: Stale epoch fencing (always allow SAFETY_LIMIT/COLLISION even if epoch lagged?
        # Per docs/02-protocol.md: non-ESTOP stale events are dropped; safety limits still trigger ESTOP)
        if envelope.command_epoch != self.fsm.command_epoch:
            if event.priority == EventPriority.P0 and not event.recoverable:
                pass  # Unrecoverable safety fault cannot be ignored even on epoch race
            else:
                return ArbitrationResult(
                    accepted=False,
                    reason=(
                        f"Dropped stale BODY_EVENT epoch={envelope.command_epoch} "
                        f"(current={self.fsm.command_epoch}, code={event.code.value})"
                    ),
                )

        # Update holding state from latest physical snapshot
        self.fsm.gripper_holding = event.robot_state.gripper_holding

        # P2: Background snapshot -> transition PLANNING->EXECUTING if chunk active, else telemetry only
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

        # P1: Milestone events
        if event.priority == EventPriority.P1:
            res = ArbitrationResult(accepted=True, reason=f"P1 {event.code.value} processed")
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

        # P0: Critical physical fault -> Self-Barge-in + Recovery Policy
        current_ms = now_ms if now_ms is not None else now_mono_ms()

        # Rule 3: Suppress duplicate P0 storms and re-entrant Self-Barge-in during REPAIRING / ESTOP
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

        # Determine recovery policy
        if not event.recoverable:
            recovery = RecoveryAction.ESTOP_LOCK
        else:
            recovery = self.config.recovery_policies.get(event.code, RecoveryAction.HOVER_WAIT_CONFIRM)
            if recovery == RecoveryAction.AUTO_RETRY_ONCE and self.fsm.retry_count >= self.config.max_auto_retries:
                recovery = RecoveryAction.HOVER_WAIT_CONFIRM

        res = ArbitrationResult(accepted=True, reason=f"P0 {event.code.value} -> {recovery.value}")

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

        # Build model-agnostic Self-Barge-in REPAIR_INJECTION for Voice Brain
        repair_payload = self.repair_engine.build_repair(
            event=event,
            recovery_action=recovery,
            speech=speech or ActiveSpeechState(),
        )
        res.to_voice.append(
            self._wrap(MessageType.REPAIR_INJECTION, repair_payload, turn_id=envelope.turn_id)
        )
        return res
