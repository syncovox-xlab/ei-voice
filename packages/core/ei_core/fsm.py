from __future__ import annotations

from dataclasses import dataclass

from ei_protocol import (
    FsmState,
    FsmTransitionPayload,
    MessageEnvelope,
    MessageType,
    TaskSpec,
)


@dataclass(slots=True)
class FsmSnapshot:
    state: FsmState
    command_epoch: int
    active_task: TaskSpec | None
    pending_task: TaskSpec | None
    gripper_holding: bool
    retry_count: int


class EmbodiedFSM:
    """Extended state machine for embodied interaction with monotonic epoch fencing."""

    def __init__(self, sender: str = "ei_core") -> None:
        self._sender = sender
        self._state: FsmState = FsmState.IDLE
        self._command_epoch: int = 0
        self._seq: int = 0
        self._active_task: TaskSpec | None = None
        self._pending_task: TaskSpec | None = None
        self._gripper_holding: bool = False
        self._retry_count: int = 0

    @property
    def state(self) -> FsmState:
        return self._state

    @property
    def command_epoch(self) -> int:
        return self._command_epoch

    @property
    def active_task(self) -> TaskSpec | None:
        return self._active_task

    @property
    def pending_task(self) -> TaskSpec | None:
        return self._pending_task

    @property
    def gripper_holding(self) -> bool:
        return self._gripper_holding

    @gripper_holding.setter
    def gripper_holding(self, value: bool) -> None:
        self._gripper_holding = value

    @property
    def retry_count(self) -> int:
        return self._retry_count

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def bump_epoch(self) -> int:
        self._command_epoch += 1
        return self._command_epoch

    def set_tasks(self, *, active: TaskSpec | None, pending: TaskSpec | None = None, reset_retries: bool = False) -> None:
        self._active_task = active
        self._pending_task = pending
        if reset_retries:
            self._retry_count = 0

    def increment_retry(self) -> int:
        self._retry_count += 1
        return self._retry_count

    def transition(
        self,
        to_state: FsmState,
        *,
        reason: str = "",
        trigger_msg_id: str | None = None,
        turn_id: str | None = None,
    ) -> MessageEnvelope | None:
        if to_state == self._state:
            return None
        from_state = self._state
        self._state = to_state
        payload = FsmTransitionPayload(
            from_state=from_state,
            to_state=to_state,
            reason=reason,
            trigger_msg_id=trigger_msg_id,
        )
        return MessageEnvelope.wrap(
            sender=self._sender,
            msg_type=MessageType.FSM_TRANSITION,
            payload=payload,
            command_epoch=self._command_epoch,
            seq=self.next_seq(),
            turn_id=turn_id,
        )

    def snapshot(self) -> FsmSnapshot:
        return FsmSnapshot(
            state=self._state,
            command_epoch=self._command_epoch,
            active_task=self._active_task,
            pending_task=self._pending_task,
            gripper_holding=self._gripper_holding,
            retry_count=self._retry_count,
        )
