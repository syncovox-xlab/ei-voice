import React from "react";
import type { LatencySpan, RepairInjectionPayload } from "../types/protocol";

interface Props {
  spans: LatencySpan[];
  lastRepair: RepairInjectionPayload | null;
}

export const WaterfallPane: React.FC<Props> = ({ spans, lastRepair }) => {
  const maxMs = Math.max(250, ...spans.map((s) => s.duration_ms));

  return (
    <section className="pane">
      <div className="pane-header">
        <h2>右栏 · 延迟瀑布图与 Self-Barge-in 检视</h2>
      </div>

      <div className="waterfall-box">
        <div className="label">端到端分段延迟（ms，单调时钟）</div>
        {spans.length === 0 ? (
          <div className="empty">运行 Live 指令或播放 Replay 查看分段延迟…</div>
        ) : (
          <div className="waterfall-list">
            {spans.map((s) => (
              <div key={s.id} className="wf-row">
                <div className="wf-name">{s.span_name}</div>
                <div className="wf-track">
                  <div
                    className={`wf-bar ${s.category}`}
                    style={{ width: `${Math.max(4, Math.round((s.duration_ms / maxMs) * 100))}%` }}
                  />
                </div>
                <div className="wf-val">{s.duration_ms.toFixed(1)} ms</div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="repair-box">
        <div className="label">最近一次 Self-Barge-in 修复注入（REPAIR_INJECTION）</div>
        {!lastRepair ? (
          <div className="empty">尚未触发 P0 自打断（点击中栏「模拟滑脱」或播放 Replay 体验）</div>
        ) : (
          <div className="repair-card">
            <div className="repair-meta">
              <span className="badge danger">{lastRepair.trigger_code}</span>
              <span className="badge info">{lastRepair.recovery_action_taken}</span>
              <span className="mono">{lastRepair.tts_abort.watermark_source}</span>
            </div>
            <div className="repair-row">
              <strong>Spoken-so-far：</strong>
              <span>{lastRepair.tts_abort.spoken_so_far || "（无正在播报语音）"}</span>
            </div>
            <div className="repair-row">
              <strong>语气切换：</strong>
              <span className="mono">
                {lastRepair.tts_emotion_override.style} (rate={lastRepair.tts_emotion_override.speech_rate})
              </span>
            </div>
            <div className="repair-hint">{lastRepair.default_prompt_hint}</div>
          </div>
        )}
      </div>
    </section>
  );
};
