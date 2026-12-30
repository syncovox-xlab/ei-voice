# ei-voice 核心通信协议规范（Protocol Specification v0.1）

---

## 1. 传输层与主流协议对齐策略

`ei-voice` 内部采用**传输无关的统一 JSON 事件契约**，对外按优先级提供主流协议适配：

| 阶段 | 协议 | 用途 |
| :--- | :--- | :--- |
| **P0（核心）** | **WebSocket (JSON Event Stream)** | 实时双工控制面与事件面（风格对齐 OpenAI Realtime / Gemini Live，与 `JEPA-Duplexa-Preview` `/ws/duplex` 天然契合） |
| **P0（核心）** | **HTTP REST (OpenAPI 3.1)** | 健康检查、会话管理、Replay 回放包查询、静态配置 |
| **P0（媒体面）** | **WebRTC / 独立二进制 WS 通道** | 720p 视频帧与 PCM 音频流，**与控制面严格物理分离**，避免大图阻塞急停 |
| **P1（扩展）** | **MCP (Model Context Protocol)** | 将具身控制能力暴露为标准 MCP Tools，供任意支持 MCP 的 LLM/Agent 调用 |
| **P1（扩展）** | **gRPC / ROS 2 Bridge** | 低延迟跨机连接 GPU 仿真集群或真实机器人系统 |

---

## 2. 统一消息信封（Envelope）

所有控制面与事件面消息均封装在统一信封内：

```json
{
  "protocol_version": "0.1.0",
  "msg_id": "0195c8a2-7b3d-7000-8000-000000000001",
  "seq": 42,
  "command_epoch": 7,
  "turn_id": "turn_0012",
  "sender": "ei_core",
  "type": "CONTROL_COMMAND",
  "ts_mono_ms": 182340.5,
  "ts_wall_ms": 1798526595120,
  "meta": {
    "llm_provider": "qwen",
    "llm_model": "qwen-max"
  },
  "payload": {}
}
```

关键字段说明：
- `command_epoch`：单调递增的**任务代际号（Fencing Token）**。每次 `TASK_START`、`TASK_PREEMPT (L2)` 或 `ESTOP (L3)` 由 `ei_core` 递增 `+1`，底层在回报事件时必须原样回传，用于丢弃过期任务事件。
- `ts_mono_ms`：发送端单调递增时钟（毫秒），用于计算同机分段耗时（避免跨机系统时钟漂移导致瀑布图出现负值）。
- `meta`：可选透传元数据（如当前挂载的 `llm_provider` / `llm_model`），供延迟瀑布图与多模型评测使用。

---

## 3. 与 `JEPA-Duplexa-Preview` 的桥接映射规范（`JepaDuplexaAdapter`）

本节定义 `ei-voice` 如何零侵入对接伴生全双工主仓 `JEPA-Duplexa-Preview`（同时兼容 Preview 极简版与后续 `x2-infer` / v2.0 完整运行时）。

### 3.1 下行事件消费（`JEPA-Duplexa-Preview` → `ei-voice`）

| `JEPA-Duplexa-Preview` 信号 | 通道 | `ei-voice` 内部映射 |
| :--- | :--- | :--- |
| `duplex_step.action == "ignore"` 或高 `scores.backchannel` | Fast Path | 判定为 **`L0`（附和/闲聊）**，不打断机械臂当前执行 |
| `duplex_step.action == "barge_in"` + `asr_partial` 命中急停词 | Fast Path | **旁路 LLM，<100ms 直发 `L3`（`ESTOP`）** |
| `duplex_step.emotion` + `duplex_step.paralinguistic` | Fast Path | 喂入 `Modulation Mapper`，连续映射为 `TASK_MODULATE`（`speed_scale` / `compliance`） |
| `duplex_step.action == "reply"` / `"barge_in"` + LLM 输出（Plain Text 解析或 Tool Calling） | Semantic Path | 产出 `TASK_START` / `TASK_MODULATE (L1)` / `TASK_PREEMPT (L2)`，交由 `arbiter` 仲裁 |
| `duplex_step.latency_ms` + `ai_start` / `ai_token` / `ai_end` | Telemetry | 写入延迟瀑布图分段打点与 Replay 日志 |

### 3.2 反向 Self-Barge-in 触发（`ei-voice` → `JEPA-Duplexa-Preview`）

当 `ei-voice` 收到有效 `P0` 物理异常时，按以下 3 步联动语音侧：
1. **瞬时止损**：触发语音侧 LLM 的 `abort_event`，并向 TTS 双仓 WS（`/v1/tts/bistream`）发送 `{"type": "cancel"}` 实现音频秒停；
2. **刷新跨轮语义记忆**：提取 `spoken_so_far`，调用 `on_ai_turn_end(sess, spoken_ai_text=spoken_so_far, was_interrupted=True)`，确保语音侧记忆 `z_prev_ai` 仅保留用户实际听到的前缀；
3. **注入修复上下文**：下发 `REPAIR_INJECTION` 触发新的一轮安抚播报与情感参数切换。

> **对 `JEPA-Duplexa-Preview` `/ws/duplex` 的轻量扩展建议**：  
> 建议在 `/ws/duplex` 上行 JSON 控制帧（现有 `config` / `set_playback` / `reset`）旁新增一条：
> ```json
> {
>   "type": "external_interrupt",
>   "reason": "BODY_EVENT",
>   "spoken_so_far": "好的，我现在把红色水杯稳稳——",
>   "repair_injection": { "...": "见第 7 节 REPAIR_INJECTION payload" }
> }
> ```
> 若以同进程 Python SDK 模式集成，则直接调用 `abort_event.set()` + `tts.cancel()` + `on_ai_turn_end(...)`。

### 3.3 `spoken_so_far` 水位演进兼容（Preview → v2.0）

| 运行时版本 | `watermark_source` 枚举值 | 获取方式 |
| :--- | :--- | :--- |
| **`JEPA-Duplexa-Preview`（当前）** | `SERVER_TOKEN_ESTIMATE` | 基于 `ai_token` 已发文本前缀 + 播放耗时估算（或浏览器侧已播音频帧估算） |
| **`x2-infer` / v2.0（演进目标）** | `CLIENT_PLAYER_EXACT` | 前端 200ms 周期回传 `playback_ack (played_audio_ms + rtt_ms)` + `NativeCursor` 精确字级截断 |

### 3.4 M2 联调待确认事项（待 `JEPA-Duplexa-Preview` 仓库与模型开放后对齐）

当前 `JepaDuplexaAdapter` 保持 M1 基线接口不变，以下与真实模型流式行为耦合的细节留待 M2 开放仓库与权重后实测确认：
1. **`asr_partial` 累加与快通道急停防误触**：需结合真实 `step()` 切轮（`reset_session`）时机，补充否定语义排除（避免“别停下”误触发 `L3`）与同轮单次触发锁。
2. **高频情感帧节流与基准速度锚定**：80ms 步进下需锚定任务 `base_speed_scale`（避免对已衰减速度重复插值）并设定死区与节流窗口。
3. **`spoken_so_far` 估算校准**：在 Preview 尚未接入 `playback_ack` 时，需结合 TTS PCM 采样率/时长或客户端播放进度校准半句截断位置。
4. **`/ws/duplex` 扩展帧最终对齐**：确认 `external_interrupt` 上行控制帧字段及同进程 SDK 调用模式。

---

## 4. 会话握手与动态能力同步（`CAPABILITIES_SYNC`）

语音大脑连接 `ei-voice` 后，`ei-voice` 主动下发当前接入执行器支持的工具定义（兼容 OpenAI Function Calling / MCP Schema），实现可插拔 LLM 的零硬编码对接：

```json
{
  "type": "CAPABILITIES_SYNC",
  "command_epoch": 0,
  "payload": {
    "body_backend": "sim-mock",
    "supported_features": {
      "emotion_modulation": true,
      "fault_injection": true,
      "exact_tts_watermark": true
    },
    "scene_objects": ["red_cup", "medicine_box", "blue_bowl"],
    "tools": [
      {
        "name": "arm_execute_task",
        "description": "Start or preempt a manipulation task (L2 if busy).",
        "parameters": {
          "type": "object",
          "properties": {
            "skill": { "type": "string", "enum": ["pick_and_place", "hand_over", "put_down"] },
            "target": { "type": "string" },
            "instruction": { "type": "string" }
          },
          "required": ["skill", "instruction"]
        }
      },
      {
        "name": "arm_modulate",
        "description": "Adjust speed or compliance of the ongoing task without interrupting it (L1).",
        "parameters": {
          "type": "object",
          "properties": {
            "speed_scale": { "type": "number", "minimum": 0.2, "maximum": 1.5 },
            "compliance": { "type": "string", "enum": ["SOFT", "NORMAL", "FIRM"] }
          }
        }
      },
      {
        "name": "arm_estop",
        "description": "Immediately stop and hold the robotic arm (L3).",
        "parameters": { "type": "object", "properties": { "reason": { "type": "string" } } }
      }
    ]
  }
}
```

---

## 5. 正向控制指令（`CONTROL_COMMAND`：`ei_core` → `sim/body`）

```json
{
  "type": "CONTROL_COMMAND",
  "command_epoch": 7,
  "payload": {
    "action": "TASK_PREEMPT",
    "interrupt_level": "L2",
    "source_path": "SEMANTIC_LLM",
    "task": {
      "task_id": "task_pick_medicine_box",
      "skill": "pick_and_place",
      "instruction": "pick up the medicine box and hand it over gently",
      "target_hint": "medicine_box"
    },
    "preempt_policy": {
      "truncate_mode": "SMOOTH_DECEL",
      "retract_mode": "AUTO_SAFE",
      "retract_height_m": 0.15
    },
    "modulation": {
      "speed_scale": 0.65,
      "compliance": "SOFT",
      "pause_before_contact_ms": 200,
      "source_affect": {
        "label": "anxious",
        "confidence": 0.84,
        "arousal": 0.72,
        "valence": -0.45
      }
    }
  }
}
```

- `action` 枚举：
  - `TASK_START`：空闲态发起新任务
  - `TASK_MODULATE`（**L1**）：不中断当前任务，热更新 `modulation`（`speed_scale`、`compliance`、方向/位置微调）
  - `TASK_PREEMPT`（**L2**）：平滑截断剩余 Action Chunk → 按 `retract_mode` 安全回退 → 热替换新 `task`
  - `ESTOP`（**L3**）：最高优直通底层，立即阻尼悬停并锁存
  - `RESUME`：解除 `ESTOP` 或 `PAUSED`
  - `FAULT_INJECT`：演示/测试用手动故障注入（`OBJECT_SLIP` / `COLLISION_DETECTED` / `GRASP_MISS` / `TARGET_OCCLUDED`）
- `source_path` 枚举：`FAST_PATH`（ASR/状态层旁路 LLM 直达） | `SEMANTIC_LLM`（LLM Tool Calling/结构化输出） | `CONSOLE_UI`（前端控制台手动操作）

---

## 6. 反向物理事件（`BODY_EVENT`：`sim/body` → `ei_core`）

底层事件网关对 20Hz 物理信号做边沿触发与防抖后上报：

```json
{
  "type": "BODY_EVENT",
  "command_epoch": 7,
  "payload": {
    "event_id": "evt_0089",
    "priority": "P0",
    "code": "OBJECT_SLIP",
    "task_id": "task_pick_red_cup",
    "recoverable": true,
    "injected": true,
    "robot_state": {
      "fsm_phase": "LIFTING",
      "chunk_index": 14,
      "chunk_total": 32,
      "gripper_holding": false,
      "ee_pos_xyz": [0.42, -0.11, 0.28],
      "contact_force_n": 1.2
    },
    "human_readable": "红色水杯在抬起过程中从夹爪滑脱，当前机械臂已安全悬停。",
    "metrics": {
      "sim_step": 4120,
      "detect_latency_ms": 18.4
    }
  }
}
```

事件分级规范：
- **`P0`（触发 Self-Barge-in）**：`OBJECT_SLIP`、`COLLISION_DETECTED`、`GRASP_MISS`、`SAFETY_LIMIT`
- **`P1`（节点同步，写入上下文但不强打断播报）**：`GRASP_SUCCESS`、`RETRACT_DONE`、`TASK_COMPLETED`、`TARGET_OCCLUDED`
- **`P2`（低频快照，1–2Hz，供前端进度条与按需读取）**：`PROGRESS_SNAPSHOT`

---

## 7. 自打断与语言修复注入（`REPAIR_INJECTION`：`ei_core` → 语音大脑）

收到有效 `P0` 后，`ei_core` 立即触发 TTS 止损并采集播放水位，输出**模型无关的结构化修复事实**：

```json
{
  "type": "REPAIR_INJECTION",
  "command_epoch": 7,
  "payload": {
    "trigger_event_id": "evt_0089",
    "trigger_code": "OBJECT_SLIP",
    "recoverable": true,
    "recovery_action_taken": "HOVER_WAIT_CONFIRM",
    "tts_abort": {
      "planned_text": "好的，我现在把红色水杯稳稳地递给您，请稍微抬一下手。",
      "spoken_so_far": "好的，我现在把红色水杯稳稳——",
      "unspoken_text": "地递给您，请稍微抬一下手。",
      "spoken_watermark_ms": 1180,
      "watermark_source": "CLIENT_PLAYER_EXACT"
    },
    "tts_emotion_override": {
      "style": "gentle_reassuring",
      "speech_rate": 0.92,
      "urgency": "immediate"
    },
    "default_prompt_hint": "[BODY_EVENT priority=P0 code=OBJECT_SLIP recoverable=true] 你刚才说到「好的，我现在把红色水杯稳稳——」时，机械臂发生物体滑脱并已安全悬停。请自然承接刚才没说完的话，用温和安抚的语气向用户说明情况，并询问是否需要重新稳妥抓取。"
  }
}
```

> 说明：语音仓库中的不同 LLM 插件可根据自身消息角色约束，自由使用上述结构化字段拼装 `system` / `tool_result` / `user` 消息，或直接使用 `default_prompt_hint`。

---

## 8. 录制与回放格式（Replay Trace）

为实现「平时零算力静态展示、演示时切 Live 模式」，`ei_core/recorder` 将每次会话落盘为一个独立目录：
- `manifest.json`：会话元数据（场景名、后端类型、`llm_provider`/`llm_model`、总时长、关联视频/音频轨道路径）；
- `events.jsonl`：按时间顺序记录的完整信封消息流（`CONTROL_COMMAND`、`BODY_EVENT`、`REPAIR_INJECTION`、`FSM_TRANSITION`、`LATENCY_SPAN`）。

前端三栏控制台通过同一套渲染逻辑消费 `Live WS` 或 `Replay JSONL`，保证回放体验与实时演示 100% 一致。

---

## 9. 必须严防的 6 大边界条件（Defensive Checklist）

1. **代际错位（Stale Event Race）**：所有非 `ESTOP` 反向事件必须校验 `event.command_epoch == current_epoch`，过期事件直接丢弃并记审计日志。
2. **播放水位精度（`Spoken-so-far`）**：Preview 阶段用 `SERVER_TOKEN_ESTIMATE` 兜底，v2.0 升级后优先使用 `CLIENT_PLAYER_EXACT`（`playback_ack + NativeCursor`），避免服务端已生成文本与用户实际听到内容错位（150–400ms 缓冲差）。
3. **`P0` 异常风暴与自打断重入**：底层采用边沿触发 + 冷却窗口（如 1.5s），上层 FSM 处于 `REPAIRING` / `ESTOP` 时屏蔽同类重复 `P0`，防止修复播报被自身反复掐断。
4. **双源并发竞态（User L3/L2 vs Body P0）**：由单线程 `asyncio` 仲裁器按 `L3 > P0 > L2 > L1 > P1 > L0` 确定性裁决。
5. **L2 持物回退二次事故**：`retract_mode=AUTO_SAFE` 必须检查 `gripper_holding`，持物时禁止粗暴硬拉回 Home，且回退阶段全程保持 `P0` 碰撞监测。
6. **控制面队头阻塞与跨机时钟漂移**：视频流与控制面分离通道；延迟瀑布图优先使用单机 `ts_mono_ms` 分段耗时，避免跨机系统时间差导致负延迟。
