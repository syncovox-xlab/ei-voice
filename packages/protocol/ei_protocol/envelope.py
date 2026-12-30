from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .body_event import BodyEventPayload
from .capabilities import CapabilitiesSyncPayload
from .control import ControlCommandPayload
from .enums import MessageType
from .repair import RepairInjectionPayload
from .replay import (
    ErrorPayload,
    FsmTransitionPayload,
    HeartbeatPayload,
    LatencySpanPayload,
    SpeechEventPayload,
)

PROTOCOL_VERSION = "0.1.0"

PayloadModel = (
    CapabilitiesSyncPayload
    | ControlCommandPayload
    | BodyEventPayload
    | RepairInjectionPayload
    | FsmTransitionPayload
    | LatencySpanPayload
    | SpeechEventPayload
    | ErrorPayload
    | HeartbeatPayload
)

_PAYLOAD_TYPE_MAP: dict[MessageType, type[BaseModel]] = {
    MessageType.CAPABILITIES_SYNC: CapabilitiesSyncPayload,
    MessageType.CONTROL_COMMAND: ControlCommandPayload,
    MessageType.BODY_EVENT: BodyEventPayload,
    MessageType.REPAIR_INJECTION: RepairInjectionPayload,
    MessageType.FSM_TRANSITION: FsmTransitionPayload,
    MessageType.LATENCY_SPAN: LatencySpanPayload,
    MessageType.SPEECH_EVENT: SpeechEventPayload,
    MessageType.ERROR: ErrorPayload,
    MessageType.HEARTBEAT: HeartbeatPayload,
}


def now_mono_ms() -> float:
    return round(time.monotonic() * 1000.0, 3)


def now_wall_ms() -> int:
    return int(time.time() * 1000)


class EnvelopeMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    llm_provider: str | None = None
    llm_model: str | None = None


class MessageEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: str = PROTOCOL_VERSION
    msg_id: str = Field(default_factory=lambda: str(uuid4()))
    seq: int = Field(default=0, ge=0)
    command_epoch: int = Field(default=0, ge=0)
    turn_id: str | None = None
    sender: str = Field(min_length=1)
    type: MessageType
    ts_mono_ms: float = Field(default_factory=now_mono_ms, ge=0.0)
    ts_wall_ms: int = Field(default_factory=now_wall_ms, ge=0)
    meta: EnvelopeMeta | None = None
    payload: dict[str, Any]

    def typed_payload(self) -> PayloadModel:
        model_cls = _PAYLOAD_TYPE_MAP[self.type]
        return model_cls.model_validate(self.payload)  # type: ignore[return-value]

    @classmethod
    def wrap(
        cls,
        *,
        sender: str,
        msg_type: MessageType,
        payload: BaseModel,
        command_epoch: int = 0,
        seq: int = 0,
        turn_id: str | None = None,
        meta: EnvelopeMeta | None = None,
        ts_mono_ms: float | None = None,
    ) -> MessageEnvelope:
        expected_cls = _PAYLOAD_TYPE_MAP[msg_type]
        if not isinstance(payload, expected_cls):
            raise TypeError(f"Expected {expected_cls.__name__} for {msg_type}, got {type(payload).__name__}")
        kwargs: dict[str, Any] = {
            "sender": sender,
            "type": msg_type,
            "command_epoch": command_epoch,
            "seq": seq,
            "turn_id": turn_id,
            "meta": meta,
            "payload": payload.model_dump(mode="json"),
        }
        if ts_mono_ms is not None:
            kwargs["ts_mono_ms"] = ts_mono_ms
        return cls(**kwargs)


def parse_envelope(raw: str | bytes | dict[str, Any]) -> tuple[MessageEnvelope, PayloadModel]:
    """Validate both the outer envelope and its strongly-typed inner payload."""
    data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    env = MessageEnvelope.model_validate(data)
    typed = env.typed_payload()
    return env, typed
