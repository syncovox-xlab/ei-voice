from __future__ import annotations

from enum import StrEnum


class MessageType(StrEnum):
    CAPABILITIES_SYNC = "CAPABILITIES_SYNC"
    CONTROL_COMMAND = "CONTROL_COMMAND"
    BODY_EVENT = "BODY_EVENT"
    REPAIR_INJECTION = "REPAIR_INJECTION"
    FSM_TRANSITION = "FSM_TRANSITION"
    LATENCY_SPAN = "LATENCY_SPAN"
    SPEECH_EVENT = "SPEECH_EVENT"
    ERROR = "ERROR"
    HEARTBEAT = "HEARTBEAT"


class InterruptLevel(StrEnum):
    L0 = "L0"  # Backchannel / small talk (no interruption)
    L1 = "L1"  # Live modulation / tweak (preserve current task)
    L2 = "L2"  # Goal change / preempt (smooth truncate + safe retract + replan)
    L3 = "L3"  # Emergency stop (highest priority, bypass LLM)


class EventPriority(StrEnum):
    P0 = "P0"  # Safety / critical physical fault -> triggers Self-Barge-in
    P1 = "P1"  # Milestone / state sync -> context update without hard TTS abort
    P2 = "P2"  # Low-frequency progress snapshot (1-2Hz)


class ControlAction(StrEnum):
    TASK_START = "TASK_START"
    TASK_MODULATE = "TASK_MODULATE"
    TASK_PREEMPT = "TASK_PREEMPT"
    ESTOP = "ESTOP"
    RESUME = "RESUME"
    FAULT_INJECT = "FAULT_INJECT"


class SourcePath(StrEnum):
    FAST_PATH = "FAST_PATH"
    SEMANTIC_LLM = "SEMANTIC_LLM"
    CONSOLE_UI = "CONSOLE_UI"


class TruncateMode(StrEnum):
    SMOOTH_DECEL = "SMOOTH_DECEL"
    IMMEDIATE = "IMMEDIATE"


class RetractMode(StrEnum):
    AUTO_SAFE = "AUTO_SAFE"
    PUT_DOWN_AND_RELEASE = "PUT_DOWN_AND_RELEASE"
    HOLD_AND_LIFT = "HOLD_AND_LIFT"
    RELEASE_FIRST = "RELEASE_FIRST"
    RETRACT_TO_HOME = "RETRACT_TO_HOME"


class ComplianceLevel(StrEnum):
    SOFT = "SOFT"
    NORMAL = "NORMAL"
    FIRM = "FIRM"


class BodyEventCode(StrEnum):
    # P0
    OBJECT_SLIP = "OBJECT_SLIP"
    COLLISION_DETECTED = "COLLISION_DETECTED"
    GRASP_MISS = "GRASP_MISS"
    SAFETY_LIMIT = "SAFETY_LIMIT"
    # P1
    GRASP_SUCCESS = "GRASP_SUCCESS"
    RETRACT_DONE = "RETRACT_DONE"
    TASK_COMPLETED = "TASK_COMPLETED"
    TARGET_OCCLUDED = "TARGET_OCCLUDED"
    # P2
    PROGRESS_SNAPSHOT = "PROGRESS_SNAPSHOT"


class FsmState(StrEnum):
    IDLE = "IDLE"
    PLANNING = "PLANNING"
    EXECUTING = "EXECUTING"
    RETRACTING = "RETRACTING"
    PAUSED = "PAUSED"
    REPAIRING = "REPAIRING"
    ESTOP = "ESTOP"


class RecoveryAction(StrEnum):
    ESTOP_LOCK = "ESTOP_LOCK"
    HOVER_WAIT_CONFIRM = "HOVER_WAIT_CONFIRM"
    AUTO_RETRY_ONCE = "AUTO_RETRY_ONCE"


class WatermarkSource(StrEnum):
    CLIENT_PLAYER_EXACT = "CLIENT_PLAYER_EXACT"
    SERVER_TOKEN_ESTIMATE = "SERVER_TOKEN_ESTIMATE"
