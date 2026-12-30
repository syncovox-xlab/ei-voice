# ei-voice 系统架构设计（Architecture）

---

## 1. 双仓库解耦边界

整个系统由两个独立开源仓库协同构成，职责严格隔离：

| 仓库 | 职责定位 | 核心能力 | 严格不做的事 |
| :--- | :--- | :--- | :--- |
| **`JEPA-Duplexa-Preview`**（独立全双工语音主仓） | 通用全双工语音大脑 | 80ms 实时全双工步进（`step()` 输出 ASR / `action` / `scores` / `emotion` / `paralinguistic`）、跨轮语义记忆 `z_prev_ai`（`on_ai_turn_end`）、可插拔 `OpenAICompatibleLLM`（支持 `abort_event`）、双仓流式 TTS WS（支持 `cancel` 秒停）；v2.0 演进 `playback_ack` + `NativeCursor` 精确水位 | 不耦合机械臂状态机、不直接驱动仿真或硬件、不处理物理轨迹 |
| **`ei-voice`（本仓库）** | 全双工具身交互中间件 | 双轨控制协议、扩展状态机（FSM）、L0–L3 与 P0–P2 双源仲裁、Self-Barge-in 修复事实组装、情绪动作调制、黑盒 `PolicyAdapter`、仿真微服务与三栏控制台 | 不绑定特定 LLM 厂商、不重训 VLA、不编写底层电机伺服控制 |

### 可插拔 LLM 对 `ei-voice` 的 4 项架构约束
1. **Model-Agnostic 修复注入**：`ei-voice` 向上输出的 `REPAIR_INJECTION` 以**结构化事实**为主（`spoken_so_far`、`body_event`、`recoverable`、`suggested_emotion`），不假设上层 LLM 的消息角色格式（`system` / `tool` / `user` 由语音仓库的 LLM 插件自行渲染）。
2. **动态能力同步（`CAPABILITIES_SYNC`）**：`ei-voice` 连接建立时主动向上发布当前场景的标准 Tool Schema（兼容 OpenAI Function Calling / MCP），语音仓库直接透传给当前挂载的任意 LLM。
3. **安全快通道旁路 LLM**：`L3` 急停与高紧急度情绪降速允许从 `duplex_step`（ASR / `barge_in` / `emotion`）直接走快通道进入 `ei-voice`（<100ms），不等待 LLM 推理。
4. **多模型延迟可观测**：消息信封与 Replay 元数据记录 `llm_provider`、`llm_model` 与分段耗时，使三栏控制台天然支持对比不同 LLM 下的具身交互体感延迟。

---

## 2. 三层解耦与部署拓扑

```text
+-------------------------------------------------------------------------+
|  Layer 1: 全双工语音大脑（JEPA-Duplexa-Preview / 社区任意 Realtime 源）    |
|  - WS /ws/duplex（80ms PCM -> duplex_step / ai_token / TTS PCM）        |
|  - 可插拔 OpenAICompatibleLLM（abort_event）+ TTS WS（cancel 秒停）      |
|  - 跨轮记忆刷新：on_ai_turn_end(sess, spoken_ai_text, was_interrupted)   |
+---------------------------+-----------------------^---------------------+
                            | Fast Path (L3/Affect) | REPAIR_INJECTION
                            | Semantic (L0-L2/Tool) | CAPABILITIES_SYNC
                            v                       |
+-------------------------------------------------------------------------+
|  Layer 2: ei-voice 核心中间件（部署于 ali_zf，2C/1.6G 轻量运行）            |
|  - VoiceBrainAdapter（JepaDuplexaAdapter + MockVoiceAdapter）           |
|  - Arbiter（L0-L3 与 P0-P2 单线程串行确定性仲裁）                           |
|  - Embodied FSM（IDLE/PLANNING/EXECUTING/RETRACTING/PAUSED/REPAIR/ESTOP） |
|  - Repair Engine（兼容 Preview 估算水位与 v2.0 精确播放水位）               |
|  - Modulation Mapper（emotion/paralinguistic -> speed_scale/compliance） |
|  - Recorder & Replay Engine（JSONL 事件流与延迟瀑布图打点）                 |
+---------------------------+-----------------------^---------------------+
                            | 控制面 WS (经本机 SSH 隧道中转至 GPU 机，或本地连 sim-mock)
                            v                       |
+-------------------------------------------------------------------------+
|  Layer 3: 执行与仿真反射层（sim-mock 本地轻量 / sim-libero 按量 4090 GPU） |
|  - PolicyAdapter 黑盒（阶段1 Mock -> 阶段2 几何原语 -> 阶段3 SmolVLA/OFT）   |
|  - Trajectory Smoother（Action Chunk 截断、安全回退、speed_scale 增量调制）  |
|  - Fault Monitor & Injector（20Hz 物理信号降频防抖 + 控制台手动故障注入）     |
|  - Dual-Res Renderer（低清帧喂 VLA，720p 高清帧走独立媒体面推流）            |
+-------------------------------------------------------------------------+
```

### 跨机网络连通约定
- 开发与演示期，`ali_zf`（无 GPU，跑 `ei_core` + `web` + `sim-mock`）与按量 4090 GPU 机（跑 `sim-libero`）通过**本机 SSH 隧道中转**连通（例如本机对 4090 做 `-L` 本地转发，对 `ali_zf` 做 `-R` 反向转发）。
- `ei_core` 仅通过配置项 `BODY_WS_URL`、`BODY_MEDIA_URL` 与可选 `BODY_AUTH_TOKEN` 连接底层服务，对底层是否经过 SSH 隧道、Tailscale 或局域网完全透明。

---

## 3. Monorepo 目录规划

```text
ei-voice/
├── README.md
├── LICENSE
├── docker-compose.yml               # 零 GPU 模式：core + sim-mock + web
├── docker-compose.gpu.yml           # GPU 模式：叠加 sim-libero (MUJOCO_GL=egl)
├── docs/
│   ├── 00-roadmap.md                # 路线图、3 个标杆闭环、进度与待决项
│   ├── 01-architecture.md           # 系统架构、状态机、仲裁与选型（本文档）
│   └── 02-protocol.md               # 核心 JSON 通信协议、JEPA-Duplexa 映射与防坑清单
├── packages/
│   ├── protocol/                    # 共享强类型 Schema（Pydantic v2 + 导出 JSON Schema / TS 类型）
│   ├── core/                        # 神经中枢（FSM、仲裁器、修复引擎、调制器、JepaDuplexaAdapter、录制/回放）
│   ├── sim-mock/                    # 阶段 1：零 GPU 运动学仿真微服务（完整协议 + 故障注入）
│   └── sim-libero/                  # 阶段 2/3：无头 LIBERO/MuJoCo 微服务（独立依赖隔离 CUDA/PyTorch）
├── web/                             # 三栏控制台（React + Vite + TypeScript，支持 Live / Replay）
└── tests/                           # 协议校验、状态机竞态单测、端到端集成测试
```

---

## 4. 核心状态机与仲裁规则

### 4.1 扩展状态机（Embodied FSM）

核心状态集合：
- `IDLE`：机械臂静止就绪，无活跃任务；
- `PLANNING`：已收到新任务或 L2 重规划，等待 `PolicyAdapter` 产出首个 Action Chunk；
- `EXECUTING`：正在按 Action Chunk 步进执行（可响应 L1 调制）；
- `RETRACTING`：L2 切目标前执行平滑截断与安全回退（回退期间仍受 `P0` 与 `L3` 监控）；
- `PAUSED`：任务挂起，可 `RESUME`；
- `REPAIRING`：已触发 `P0` 自打断，等待语言修复播报或用户确认/恢复策略执行；
- `ESTOP`：`L3` 人工急停或不可恢复安全碰撞锁存状态，**必须显式 `RESUME` 解锁**。

### 4.2 双源打断确定性优先级表

当用户语音打断与底层本体事件并发到达时，由 `arbiter` 在单线程事件循环中按严格优先级裁决：

$$\text{L3 (人工急停)} > \text{P0 (本体安全异常)} > \text{L2 (人工改目标)} > \text{L1 (人工微调)} > \text{P1 (本体节点)} > \text{L0 (闲聊/附和)}$$

### 4.3 `P0` 异常后的默认物理恢复策略（可配置）

| 异常类型 | `recoverable` | 默认物理行为 | 语音修复行为 |
| :--- | :---: | :--- | :--- |
| `COLLISION_DETECTED` / `SAFETY_LIMIT` | `false` | 立即进入 `ESTOP` 阻尼悬停，禁止自动重试 | 掐断 TTS → 安抚并说明障碍/安全停止 → 等待用户确认解除 |
| `OBJECT_SLIP` | `true` | 安全悬停（`REPAIRING`），默认**等用户口头确认**后再重抓（可选配置 `AUTO_RETRY_ONCE`） | 掐断 TTS → 承接 `spoken_so_far` 说明滑脱已停稳 → 询问或告知重抓 |
| `GRASP_MISS` | `true` | 安全回高位，支持配置为 `HOVER_WAIT_CONFIRM` 或 `AUTO_RETRY_ONCE`（最多自动重试 1 次，失败则转人工确认） | 掐断 TTS → 自然告知未抓稳、正在调整重新抓取 |

### 4.4 L2 安全回退策略（`retract_mode`）

为避免开源 VLA 在半空 OOD 姿态下抽搐，同时防止持物硬回退导致洒水/碰撞：
- `AUTO_SAFE`（默认）：
  - 若 `gripper_holding == false`：平滑减速截断剩余 Chunk → 回退至安全高位（Home Pose）→ 热替换新指令；
  - 若 `gripper_holding == true`：默认执行 `PUT_DOWN_AND_RELEASE`（先平滑降至桌面安全位松爪放回物体，再抬升回高位切换新目标，防止真实物理引擎中半空松爪摔落触发二次滑脱）。
- `PUT_DOWN_AND_RELEASE` / `HOLD_AND_LIFT` / `RELEASE_FIRST` / `RETRACT_TO_HOME`：供上层按具体任务显式覆盖。

---

## 5. VLA 选型与底层隔离原则

| 模型方案 | 定位与特点 | 显存与帧率 | 在本项目中的角色 |
| :--- | :--- | :--- | :--- |
| **几何抓取原语** | 确定性运动学规划，100% 可控 | 极低（随 MuJoCo 运行） | **阶段 2 首选**：验证 LIBERO 无头推流、物理异常监测与 3 大闭环演示 |
| **SmolVLA（LeRobot）** | ~450M，原生 Flow Matching 连续 Action Chunking | 8–16GB VRAM，~20–30Hz | **阶段 3 默认 VLA**：单卡 4090 游刃有余，上层 LLM 规整指令完美弥补 450M 语义短板 |
| **OpenVLA-OFT** | ~7B，连续并行 Chunking，LIBERO 精度高 | 16–24GB VRAM（单卡 4090 较紧，常需量化） | **阶段 3 可选高配插件**：通过统一 `PolicyAdapter` 热插拔 |

---

## 6. 三栏控制台与静动分离（Live / Replay）

技术栈锁定 **`React + Vite + TypeScript`**，单页三栏布局：
- **左栏（感知与交互态）**：720p 仿真视频流（或 `sim-mock` Canvas 视图）+ 麦克风波形 + 打断状态灯（`L0-L3` / `Self-Barge-in`）。
- **中栏（内部状态与控制）**：Action Chunk 队列进度条 + FSM 状态流转 + `BODY_EVENT` 实时日志 + **手动故障注入按钮**（模拟滑脱 / 模拟碰撞 / 模拟抓空 / 模拟遮挡）。
- **右栏（端到端可观测性）**：端到端延迟瀑布图（ASR → `duplex_step` → LLM TTFT → 动作下发 → TTS 首包 → 物理响应）。
- **静动分离降成本**：所有运行态事件与媒体流可录制为标准 Replay 包；平时零算力静态部署供浏览回放，演示时一键切换 Live 模式。
