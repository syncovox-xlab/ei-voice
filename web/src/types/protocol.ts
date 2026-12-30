export type MessageType =
  | "CAPABILITIES_SYNC"
  | "CONTROL_COMMAND"
  | "BODY_EVENT"
  | "REPAIR_INJECTION"
  | "FSM_TRANSITION"
  | "LATENCY_SPAN"
  | "SPEECH_EVENT"
  | "ERROR"
  | "HEARTBEAT";

export type FsmState =
  | "IDLE"
  | "PLANNING"
  | "EXECUTING"
  | "RETRACTING"
  | "PAUSED"
  | "REPAIRING"
  | "ESTOP";

export type InterruptLevel = "L0" | "L1" | "L2" | "L3";
export type EventPriority = "P0" | "P1" | "P2";

export interface RobotStateSnapshot {
  fsm_phase: string;
  chunk_index: number;
  chunk_total: number;
  gripper_holding: boolean;
  ee_pos_xyz: [number, number, number];
  contact_force_n: number;
  speed_scale: number;
}

export interface BodyEventPayload {
  event_id: string;
  priority: EventPriority;
  code: string;
  task_id?: string | null;
  recoverable: boolean;
  injected: boolean;
  robot_state: RobotStateSnapshot;
  human_readable: string;
  metrics: {
    sim_step: number;
    detect_latency_ms: number;
  };
}

export interface RepairInjectionPayload {
  trigger_event_id: string;
  trigger_code: string;
  recoverable: boolean;
  recovery_action_taken: string;
  tts_abort: {
    planned_text: string;
    spoken_so_far: string;
    unspoken_text: string;
    spoken_watermark_ms: number;
    watermark_source: string;
  };
  tts_emotion_override: {
    style: string;
    speech_rate: number;
    urgency: string;
  };
  default_prompt_hint: string;
}

export interface FsmTransitionPayload {
  from_state: FsmState;
  to_state: FsmState;
  reason: string;
  trigger_msg_id?: string | null;
}

export interface LatencySpanPayload {
  span_name: string;
  duration_ms: number;
  start_mono_ms: number;
  end_mono_ms: number;
  category: "voice" | "llm" | "middleware" | "body";
  turn_id?: string | null;
}

export interface LatencySpan extends LatencySpanPayload {
  id: string;
}

export interface SpeechEventPayload {
  speaker: "user" | "ai" | "system";
  text: string;
  is_final: boolean;
  interrupt_badge?: string | null;
}

export interface ErrorPayload {
  code: string;
  message: string;
  raw_excerpt?: string | null;
}

export interface MessageEnvelope<T = Record<string, unknown>> {
  protocol_version: string;
  msg_id: string;
  seq: number;
  command_epoch: number;
  turn_id?: string | null;
  sender: string;
  type: MessageType;
  ts_mono_ms: number;
  ts_wall_ms: number;
  meta?: {
    llm_provider?: string | null;
    llm_model?: string | null;
  } | null;
  payload: T;
}

export interface ReplayManifest {
  session_id: string;
  title: string;
  scenario: string;
  body_backend: string;
  llm_provider?: string | null;
  llm_model?: string | null;
  created_at_iso: string;
  duration_ms: number;
  events_file: string;
  video_file?: string | null;
  audio_file?: string | null;
}

/** Unified Replay Bundle identical to `GET /api/replays/{session_id}` & `export_replay_bundle()` */
export interface ReplayBundle {
  manifest: ReplayManifest;
  events: MessageEnvelope[];
}
