import React, { useCallback, useEffect, useRef, useState } from "react";
import { ControlPane, type LogEntry } from "./components/ControlPane";
import { ViewportPane } from "./components/ViewportPane";
import { WaterfallPane } from "./components/WaterfallPane";
import type {
  BodyEventPayload,
  ErrorPayload,
  FsmState,
  FsmTransitionPayload,
  LatencySpan,
  LatencySpanPayload,
  MessageEnvelope,
  RepairInjectionPayload,
  ReplayBundle,
  RobotStateSnapshot,
  SpeechEventPayload,
} from "./types/protocol";

const INITIAL_ROBOT: RobotStateSnapshot = {
  fsm_phase: "IDLE",
  chunk_index: 0,
  chunk_total: 0,
  gripper_holding: false,
  ee_pos_xyz: [0.25, 0.0, 0.35],
  contact_force_n: 0,
  speed_scale: 1.0,
};

function fmtTime(): string {
  return new Date().toTimeString().slice(0, 8);
}

export const App: React.FC = () => {
  const [mode, setMode] = useState<"live" | "replay">("replay");
  const [wsConnected, setWsConnected] = useState(false);
  const [fsmState, setFsmState] = useState<FsmState>("IDLE");
  const [commandEpoch, setCommandEpoch] = useState(0);
  const [robotState, setRobotState] = useState<RobotStateSnapshot>(INITIAL_ROBOT);
  const [interruptBadge, setInterruptBadge] = useState("L0 · IDLE");
  const [subtitle, setSubtitle] = useState("");
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [spans, setSpans] = useState<LatencySpan[]>([]);
  const [lastRepair, setLastRepair] = useState<RepairInjectionPayload | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [liveFrameUrl, setLiveFrameUrl] = useState<string | null>(null);
  const [replayVideoUrl, setReplayVideoUrl] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const liveFrameUrlRef = useRef<string | null>(null);
  const timersRef = useRef<number[]>([]);

  const pushLog = useCallback((tag: string, level: LogEntry["level"], text: string) => {
    setLogs((prev) => [
      { id: `${Date.now()}_${Math.random()}`, ts: fmtTime(), tag, level, text },
      ...prev.slice(0, 49),
    ]);
  }, []);

  const handleEnvelope = useCallback(
    (env: MessageEnvelope) => {
      setCommandEpoch(env.command_epoch);
      if (env.type === "BODY_EVENT") {
        const p = env.payload as unknown as BodyEventPayload;
        setRobotState(p.robot_state);
        const level = p.priority === "P0" ? "p0" : p.priority === "P1" ? "p1" : "p2";
        if (p.priority === "P0") {
          setInterruptBadge(`P0 · Self-Barge-in (${p.code})`);
        }
        pushLog(`${p.priority}:${p.code}`, level, p.human_readable || p.code);
      } else if (env.type === "FSM_TRANSITION") {
        const p = env.payload as unknown as FsmTransitionPayload;
        setFsmState(p.to_state);
        pushLog("FSM", "fsm", `${p.from_state} -> ${p.to_state} (${p.reason})`);
      } else if (env.type === "REPAIR_INJECTION") {
        const p = env.payload as unknown as RepairInjectionPayload;
        setLastRepair(p);
        setInterruptBadge(`P0 · Self-Barge-in (${p.trigger_code})`);
        setSubtitle(`🤖 [安抚修复] ${p.default_prompt_hint}`);
        pushLog("REPAIR", "p0", `TTS 已截断: "${p.tts_abort.spoken_so_far}" -> 切换 ${p.tts_emotion_override.style}`);
      } else if (env.type === "LATENCY_SPAN") {
        const p = env.payload as unknown as LatencySpanPayload;
        setSpans((prev) => [{ ...p, id: env.msg_id }, ...prev.slice(0, 11)]);
      } else if (env.type === "SPEECH_EVENT") {
        const p = env.payload as unknown as SpeechEventPayload;
        const prefix = p.speaker === "user" ? "🧑 " : p.speaker === "ai" ? "🤖 " : "ℹ️ ";
        setSubtitle(`${prefix}"${p.text}"`);
        if (p.interrupt_badge) setInterruptBadge(p.interrupt_badge);
      } else if (env.type === "CONTROL_COMMAND") {
        const action = String(env.payload.action ?? "");
        const lvl = String(env.payload.interrupt_level ?? "");
        if (lvl) setInterruptBadge(`${lvl} · ${action}`);
        pushLog(`CMD:${action}`, "cmd", JSON.stringify(env.payload.task ?? env.payload.modulation ?? env.payload.fault_inject ?? action));
      } else if (env.type === "ERROR") {
        const p = env.payload as unknown as ErrorPayload;
        pushLog(`ERR:${p.code}`, "p0", p.message);
      }
    },
    [pushLog]
  );

  useEffect(() => {
    if (mode !== "live") {
      wsRef.current?.close();
      wsRef.current = null;
      setWsConnected(false);
      return;
    }
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/console`;
    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.onopen = () => {
      setWsConnected(true);
      pushLog("WS", "p1", "已连接 ei-core /ws/console");
    };
    ws.onclose = () => setWsConnected(false);
    ws.onmessage = (ev) => {
      try {
        const env = JSON.parse(ev.data) as MessageEnvelope;
        handleEnvelope(env);
      } catch {
        // ignore malformed frames
      }
    };
    return () => ws.close();
  }, [mode, handleEnvelope, pushLog]);

  // Separate media plane WS for 720p binary JPEG frames from sim-libero (--media-port 8766)
  useEffect(() => {
    if (mode !== "live") {
      if (liveFrameUrlRef.current) {
        URL.revokeObjectURL(liveFrameUrlRef.current);
        liveFrameUrlRef.current = null;
      }
      setLiveFrameUrl(null);
      return;
    }

    const params = new URLSearchParams(window.location.search);
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const mediaUrl = params.get("media_ws") || `${proto}//${window.location.host}/ws/media`;
    let active = true;
    let mws: WebSocket | null = null;
    let retryTimer: number | null = null;

    const connectMedia = () => {
      if (!active) return;
      mws = new WebSocket(mediaUrl);
      mws.binaryType = "blob";
      mws.onmessage = (ev) => {
        if (!(ev.data instanceof Blob)) return;
        const nextUrl = URL.createObjectURL(ev.data);
        if (liveFrameUrlRef.current) URL.revokeObjectURL(liveFrameUrlRef.current);
        liveFrameUrlRef.current = nextUrl;
        setLiveFrameUrl(nextUrl);
      };
      mws.onclose = () => {
        if (active) retryTimer = window.setTimeout(connectMedia, 3000);
      };
      mws.onerror = () => mws?.close();
    };
    connectMedia();

    return () => {
      active = false;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      mws?.close();
      if (liveFrameUrlRef.current) {
        URL.revokeObjectURL(liveFrameUrlRef.current);
        liveFrameUrlRef.current = null;
      }
      setLiveFrameUrl(null);
    };
  }, [mode]);

  const sendControl = (payload: Record<string, unknown>) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    const env = {
      protocol_version: "0.1.0",
      msg_id: crypto.randomUUID(),
      seq: 0,
      command_epoch: commandEpoch,
      sender: "console_ui",
      type: "CONTROL_COMMAND",
      ts_mono_ms: performance.now(),
      ts_wall_ms: Date.now(),
      payload,
    };
    wsRef.current.send(JSON.stringify(env));
  };

  const playStaticReplay = async () => {
    timersRef.current.forEach((id) => window.clearTimeout(id));
    timersRef.current = [];
    setLogs([]);
    setSpans([]);
    setLastRepair(null);
    setRobotState(INITIAL_ROBOT);
    setFsmState("IDLE");
    setReplayPlaying(true);

    const resp = await fetch("/replays/hero_b_slip_repair.json");
    const bundle = (await resp.json()) as ReplayBundle;
    setReplayVideoUrl(bundle.manifest.video_file || null);
    pushLog("REPLAY", "p1", `开始零算力回放：${bundle.manifest.title}`);

    const baseMono = bundle.events.length > 0 ? bundle.events[0].ts_mono_ms : 0;
    let maxOffset = 0;
    for (const env of bundle.events) {
      const offsetMs = Math.max(0, Math.round(env.ts_mono_ms - baseMono));
      maxOffset = Math.max(maxOffset, offsetMs);
      const id = window.setTimeout(() => {
        handleEnvelope(env);
      }, offsetMs);
      timersRef.current.push(id);
    }
    const endId = window.setTimeout(() => setReplayPlaying(false), maxOffset + 300);
    timersRef.current.push(endId);
  };

  return (
    <div className="app">
      <header className="topbar">
        <div>
          <h1>ei-voice Console</h1>
          <span className="sub">Full-Duplex Embodied Interaction Middleware (Apache-2.0)</span>
        </div>
        <div className="mode-controls">
          <button className={mode === "replay" ? "active" : ""} onClick={() => setMode("replay")}>
            零算力 Replay 模式
          </button>
          <button className={mode === "live" ? "active" : ""} onClick={() => setMode("live")}>
            Live WS 模式 {mode === "live" ? (wsConnected ? "●" : "○") : ""}
          </button>
          {mode === "replay" && (
            <button className="ok" disabled={replayPlaying} onClick={playStaticReplay}>
              {replayPlaying ? "回放中…" : "▶ 播放 Hero-B 滑脱自打断回放"}
            </button>
          )}
        </div>
      </header>

      <main className="grid-3">
        <ViewportPane
          robotState={robotState}
          fsmState={fsmState}
          interruptBadge={interruptBadge}
          subtitle={subtitle}
          isLive={mode === "live"}
          liveFrameUrl={liveFrameUrl}
          replayVideoUrl={replayVideoUrl}
          replayPlaying={replayPlaying}
        />
        <ControlPane
          fsmState={fsmState}
          commandEpoch={commandEpoch}
          robotState={robotState}
          logs={logs}
          disabled={mode !== "live" || !wsConnected}
          onStartTask={(target, instruction) => {
            setSubtitle(`🧑 "${instruction}"`);
            sendControl({
              action: fsmState === "IDLE" || fsmState === "REPAIRING" ? "TASK_START" : "TASK_PREEMPT",
              interrupt_level: "L2",
              source_path: "CONSOLE_UI",
              task: { task_id: `task_${target}_${Date.now()}`, skill: "pick_and_place", instruction, target_hint: target },
            });
          }}
          onModulateSpeed={(speed) =>
            sendControl({
              action: "TASK_MODULATE",
              interrupt_level: "L1",
              source_path: "CONSOLE_UI",
              modulation: { speed_scale: speed, compliance: speed < 0.8 ? "SOFT" : "NORMAL" },
            })
          }
          onEstop={() =>
            sendControl({
              action: "ESTOP",
              interrupt_level: "L3",
              source_path: "CONSOLE_UI",
              reason: "Console L3 ESTOP",
            })
          }
          onResume={() =>
            sendControl({
              action: "RESUME",
              source_path: "CONSOLE_UI",
              reason: "Console RESUME",
            })
          }
          onFaultInject={(faultCode) =>
            sendControl({
              action: "FAULT_INJECT",
              source_path: "CONSOLE_UI",
              fault_inject: { fault_code: faultCode },
            })
          }
        />
        <WaterfallPane spans={spans} lastRepair={lastRepair} />
      </main>
    </div>
  );
};
