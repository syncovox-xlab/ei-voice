import React, { useEffect, useRef } from "react";
import type { FsmState, RobotStateSnapshot } from "../types/protocol";

interface Props {
  robotState: RobotStateSnapshot;
  fsmState: FsmState;
  interruptBadge: string;
  subtitle: string;
  isLive: boolean;
}

const SCENE_OBJECTS: Array<{ id: string; label: string; color: string; xyz: [number, number, number] }> = [
  { id: "red_cup", label: "红色水杯", color: "#ef4444", xyz: [0.42, -0.14, 0.1] },
  { id: "medicine_box", label: "药盒", color: "#3b82f6", xyz: [0.4, 0.15, 0.1] },
  { id: "blue_bowl", label: "蓝碗", color: "#06b6d4", xyz: [0.34, 0.02, 0.08] },
];

export const ViewportPane: React.FC<Props> = ({
  robotState,
  fsmState,
  interruptBadge,
  subtitle,
  isLive,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Dark workspace table grid
    ctx.fillStyle = "#0b1120";
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 1;
    for (let x = 20; x < w; x += 36) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = 20; y < h; y += 36) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // Project (x in [0.15..0.55], y in [-0.25..0.25]) -> canvas coords
    const toCanvas = (xyz: [number, number, number]): [number, number] => {
      const cx = ((xyz[1] + 0.26) / 0.52) * (w - 80) + 40;
      const cy = h - ((xyz[0] - 0.12) / 0.44) * (h - 70) - 35;
      return [cx, cy];
    };

    // Draw scene objects
    for (const obj of SCENE_OBJECTS) {
      const [ox, oy] = toCanvas(obj.xyz);
      ctx.fillStyle = obj.color;
      ctx.beginPath();
      ctx.arc(ox, oy, 14, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#e2e8f0";
      ctx.font = "12px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(obj.label, ox, oy + 28);
    }

    // Draw robotic arm base -> elbow -> end-effector
    const base: [number, number] = [w / 2, h - 18];
    const [ex, ey] = toCanvas(robotState.ee_pos_xyz);
    const elbow: [number, number] = [(base[0] + ex) * 0.5 - 24, (base[1] + ey) * 0.5 + 10];

    ctx.strokeStyle = fsmState === "ESTOP" ? "#ef4444" : fsmState === "REPAIRING" ? "#f59e0b" : "#38bdf8";
    ctx.lineWidth = 6;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(base[0], base[1]);
    ctx.lineTo(elbow[0], elbow[1]);
    ctx.lineTo(ex, ey);
    ctx.stroke();

    // Base & joints
    ctx.fillStyle = "#64748b";
    ctx.beginPath();
    ctx.arc(base[0], base[1], 10, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#94a3b8";
    ctx.beginPath();
    ctx.arc(elbow[0], elbow[1], 6, 0, Math.PI * 2);
    ctx.fill();

    // End effector + gripper ring
    ctx.fillStyle = robotState.gripper_holding ? "#22c55e" : "#f8fafc";
    ctx.beginPath();
    ctx.arc(ex, ey, 9, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#0f172a";
    ctx.lineWidth = 2;
    ctx.stroke();

    // HUD coordinates
    ctx.fillStyle = "#94a3b8";
    ctx.font = "11px ui-monospace, monospace";
    ctx.textAlign = "left";
    const [px, py, pz] = robotState.ee_pos_xyz;
    ctx.fillText(
      `EE=(${px.toFixed(2)}, ${py.toFixed(2)}, ${pz.toFixed(2)})  HOLD=${robotState.gripper_holding ? "YES" : "NO"}  F=${robotState.contact_force_n.toFixed(1)}N`,
      12,
      20
    );
  }, [robotState, fsmState]);

  const badgeClass =
    interruptBadge.includes("P0") || interruptBadge.includes("L3")
      ? "badge danger"
      : interruptBadge.includes("L2")
      ? "badge warn"
      : interruptBadge.includes("L1")
      ? "badge info"
      : "badge ok";

  return (
    <section className="pane">
      <div className="pane-header">
        <h2>左栏 · 具身视口与语音态</h2>
        <span className={isLive ? "pill live" : "pill replay"}>{isLive ? "LIVE" : "REPLAY"}</span>
      </div>

      <div className="canvas-wrap">
        <canvas ref={canvasRef} width={440} height={300} />
      </div>

      <div className="status-row">
        <div>
          <div className="label">打断状态灯</div>
          <span className={badgeClass}>{interruptBadge}</span>
        </div>
        <div>
          <div className="label">底层阶段</div>
          <span className="mono">{robotState.fsm_phase}</span>
        </div>
        <div>
          <div className="label">速度系数</div>
          <span className="mono">{robotState.speed_scale.toFixed(2)}x</span>
        </div>
      </div>

      <div className="voice-box">
        <div className="label">全双工语音字幕 / Spoken-so-far</div>
        <div className="waveform" aria-hidden="true">
          {Array.from({ length: 18 }).map((_, i) => (
            <span key={i} className="bar" style={{ height: `${8 + ((i * 7) % 18)}px` }} />
          ))}
        </div>
        <p className="subtitle">{subtitle || "等待语音指令或点击中栏快捷剧本…"}</p>
      </div>
    </section>
  );
};
