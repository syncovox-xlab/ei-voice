import React from "react";
import type { FsmState, RobotStateSnapshot } from "../types/protocol";

export interface LogEntry {
  id: string;
  ts: string;
  tag: string;
  level: "p0" | "p1" | "p2" | "fsm" | "cmd";
  text: string;
}

interface Props {
  fsmState: FsmState;
  commandEpoch: number;
  robotState: RobotStateSnapshot;
  logs: LogEntry[];
  disabled: boolean;
  onStartTask: (target: string, instruction: string) => void;
  onModulateSpeed: (speed: number) => void;
  onEstop: () => void;
  onResume: () => void;
  onFaultInject: (faultCode: string) => void;
}

export const ControlPane: React.FC<Props> = ({
  fsmState,
  commandEpoch,
  robotState,
  logs,
  disabled,
  onStartTask,
  onModulateSpeed,
  onEstop,
  onResume,
  onFaultInject,
}) => {
  const pct =
    robotState.chunk_total > 0
      ? Math.min(100, Math.round((robotState.chunk_index / robotState.chunk_total) * 100))
      : 0;

  return (
    <section className="pane">
      <div className="pane-header">
        <h2>中栏 · 状态机、Action Chunk 与故障注入</h2>
        <span className="mono">epoch={commandEpoch}</span>
      </div>

      <div className="fsm-strip">
        {(["IDLE", "PLANNING", "EXECUTING", "RETRACTING", "REPAIRING", "ESTOP"] as FsmState[]).map((st) => (
          <span key={st} className={`fsm-node ${fsmState === st ? "active" : ""} ${st === "ESTOP" ? "estop" : ""}`}>
            {st}
          </span>
        ))}
      </div>

      <div className="chunk-box">
        <div className="row-between">
          <span className="label">Action Chunk 队列进度</span>
          <span className="mono">
            {robotState.chunk_index} / {robotState.chunk_total} ({pct}%)
          </span>
        </div>
        <div className="progress-track">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
      </div>

      <div className="btn-group">
        <div className="label">Hero 闭环快捷指令（L2 / L1 / L3）</div>
        <div className="btn-grid">
          <button disabled={disabled} onClick={() => onStartTask("red_cup", "帮我拿红色水杯")}>
            拿红色水杯 (L2)
          </button>
          <button disabled={disabled} onClick={() => onStartTask("medicine_box", "算了，帮我拿旁边那个药盒")}>
            改拿药盒 (L2 抢占)
          </button>
          <button disabled={disabled} onClick={() => onModulateSpeed(0.5)}>
            慢一点 0.5x (L1)
          </button>
          <button disabled={disabled} onClick={() => onModulateSpeed(1.0)}>
            恢复常速 1.0x (L1)
          </button>
          <button className="danger" disabled={disabled} onClick={onEstop}>
            L3 急停 (ESTOP)
          </button>
          <button className="ok" disabled={disabled} onClick={onResume}>
            解除锁定 (RESUME)
          </button>
        </div>
      </div>

      <div className="btn-group">
        <div className="label">手动故障注入（触发 BODY_EVENT & Self-Barge-in）</div>
        <div className="btn-grid">
          <button className="warn" disabled={disabled} onClick={() => onFaultInject("OBJECT_SLIP")}>
            模拟滑脱 (P0)
          </button>
          <button className="danger" disabled={disabled} onClick={() => onFaultInject("COLLISION_DETECTED")}>
            模拟碰撞 (P0)
          </button>
          <button className="warn" disabled={disabled} onClick={() => onFaultInject("GRASP_MISS")}>
            模拟抓空 (P0)
          </button>
          <button disabled={disabled} onClick={() => onFaultInject("TARGET_OCCLUDED")}>
            模拟遮挡 (P1)
          </button>
        </div>
      </div>

      <div className="log-box">
        <div className="label">事件与状态流转日志</div>
        <div className="log-list">
          {logs.length === 0 ? (
            <div className="empty">暂无事件</div>
          ) : (
            logs.map((entry) => (
              <div key={entry.id} className={`log-item ${entry.level}`}>
                <span className="log-ts">{entry.ts}</span>
                <span className="log-tag">{entry.tag}</span>
                <span className="log-text">{entry.text}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </section>
  );
};
