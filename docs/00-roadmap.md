# ei-voice 项目路线图与进度跟踪（Roadmap & Tracker）

> **仓库**：`syncovox-xlab/ei-voice`（当前状态：Public，由 `ali_zf` 统一提交推送，按量 GPU 机零鉴权拉取调试）  
> **伴生语音仓库**：`JEPA-Duplexa-Preview`（独立开源全双工语音对话主仓）  
> **定位**：面向具身智能的**全双工语音-动作异步交互中间件（Full-Duplex Embodied Interaction Middleware）**，以康养陪护、医疗（言语/认知）康复、儿童教育陪伴作为标杆场景。

---

## 1. 核心目标与差异化定位

现有具身交互系统普遍存在三大痛点：
1. **半双工阻塞**：动作执行期间难以随时插话打断或改目标；
2. **嘴和手脱节**：底层发生滑脱、碰撞、抓空时，上层语音仍在按原剧本播报；
3. **缺少情绪柔顺度调制**：用户的焦虑、犹豫等副语言信号无法作用于机械臂的动作速度与柔顺度。

`ei-voice` **不重训 VLA、不做底层运控**，而是专注做好**语音大脑与具身执行层之间的神经中枢**：
- **双轨异步输出**：快轨（流式情感 TTS 200ms 内应声）掩盖慢轨（VLA / 规划器 300–800ms 延迟）；
- **双源打断仲裁**：统一仲裁「用户打断 L0–L3」与「本体物理事件 P0–P2」；
- **物理异常自打断（Self-Barge-in）与语言修复**：结合已播报水位（`spoken_so_far`）第一时间掐断播报、刷新语音侧跨轮记忆 `z_prev_ai`，并用安抚语气自然承接修复；
- **情感动作调制**：无需微调 VLA 权重，直接将 `emotion` / `paralinguistic` 信号映射为动作速度系数与柔顺度约束。

---

## 2. P0 标杆演示场景（3 个核心闭环验收标准）

P0 阶段在三栏网页控制台（`React + Vite + TypeScript`）上必须稳定跑通并支持录制/回放以下 3 个闭环：

| 编号 | 场景名称 | 交互剧本 | 核心验收标准 |
| :--- | :--- | :--- | :--- |
| **Hero-A** | **L2 中途改目标** | 用户：“帮我拿红色水杯” → 机械臂伸向水杯中途 → 用户插话：“算了，帮我拿旁边那个药盒吧” | 1. TTS 200ms 内自然应声；<br>2. Action Chunk 平滑截断 + 按安全策略回退（避免半空 OOD 抽搐）；<br>3. `command_epoch` 递增，旧任务残留事件被丢弃，机械臂无缝改抓药盒。 |
| **Hero-B** | **P0 物理异常自打断与语言修复** | 机械臂抓起水杯抬升中，语音正播报“我这就稳稳地递给您……” → 触发「模拟滑脱」抛出 `P0: OBJECT_SLIP` | 1. 立即下发 TTS `cancel` + LLM `abort_event`，截取 `spoken_so_far` 并同步刷新语音侧 `on_ai_turn_end`；<br>2. 向上层注入结构化 `REPAIR_INJECTION` 并切换“温和安抚”语气；<br>3. 机械臂执行安全悬停/预设恢复策略，嘴和手状态完全一致。 |
| **Hero-C** | **L1 实时微调 / 情绪减速** | 抓取过程中用户说“慢一点，别洒了”（或 `duplex_step.emotion` 识别焦虑） | 1. 不打断当前抓取任务；<br>2. 下发 `TASK_MODULATE` 动态下调 `speed_scale` 与柔顺度参数；<br>3. 控制台实时反映调制参数变化与延迟瀑布图。 |

---

## 3. 执行器三阶段演进路线（统一 `PolicyAdapter` 黑盒接口）

为兼顾开发效率、演示稳定性与开源社区低门槛体验，底层执行器按三阶段渐进替换，**上层协议与状态机保持零改动**：

1. **阶段 1（零 GPU 立刻闭环）— `sim-mock` 运动学模拟器**
   - 纯 Python 轻量服务，可在 `ali_zf`（2C / 1.6G / 无 GPU）或普通笔记本直接运行；
   - 完整实现控制/事件协议、Action Chunk 进度、安全回退与手动故障注入；
   - 目标：跑通 3 个标杆闭环、三栏控制台与零算力 Replay。
2. **阶段 2（LIBERO 稳定演示）— `sim-libero` + 几何抓取原语**
   - 独立部署在按量 GPU 机（如单卡 24GB 4090，无头模式 `MUJOCO_GL=egl`），通过**本机 SSH 隧道中转**与 `ali_zf` 连通；
   - 使用几何抓取原语保证 100% 可控演示，验证真实物理渲染、双分辨率推流、真实/注入滑脱与碰撞监测。
3. **阶段 3（接真实 VLA）— `sim-libero` + SmolVLA（优先） / OpenVLA-OFT（可选）**
   - 默认优先接入 **SmolVLA（LeRobot，~450M）**：20–30Hz 原生连续 Action Chunking、8–16GB 显存友好，上层 LLM 负责把口语规整为规范原子指令；
   - 通过同一 `PolicyAdapter` 接口保持开放，后续支持 **OpenVLA-OFT（7B）** 作为高配可选插件。

---

## 4. 开发里程碑与当前进度

| 里程碑 | 目标内容 | 关键交付物 | 状态 |
| :--- | :--- | :--- | :--- |
| **M0：方案与协议冻结** | 完成架构边界、通信协议、`JEPA-Duplexa-Preview` 映射、边界条件与路线图定稿 | `docs/00-roadmap.md`、`docs/01-architecture.md`、`docs/02-protocol.md` | **已完成** |
| **M1：核心引擎与零 GPU 闭环** | 搭建 Monorepo，实现 `protocol`、`core`（FSM/仲裁/修复/录制）、`sim-mock`、`web`（React+Vite+TS 三栏控制台与静态 Replay） | 可在 `ali_zf` 一键启动并演示 Hero-A/B/C（含 Replay） | **已完成** |
| **M1.5：工程质量加固与开源基础设施** | WS 容错与安全加固、运行时录制与真实 `LATENCY_SPAN`、前后端 Replay 统一、持物放回物理闭环、一键启动与 GitHub Actions CI | 回归测试全绿 + `scripts/dev.sh` / `docker-compose.yml` + `.github/workflows/ci.yml` | **已完成** |
| **M2：与 `JEPA-Duplexa-Preview` 联调** | 实现 `JepaDuplexaAdapter`（对接 `/ws/duplex` + TTS `cancel` + `on_ai_turn_end`），兼容 Preview 估算水位与 v2.0 `playback_ack` 精确水位 | 真实语音打断 + 真实 Self-Barge-in 闭环 | 待开始 |
| **M3：LIBERO GPU 仿真与 VLA 接入** | 部署 `sim-libero`（本机隧道中转，先几何原语、后 SmolVLA），跑通 720p 离屏推流 + 真实物理异常注入 | 单卡 4090 Live 模式 + 高清静态 Replay 包 | **进行中（骨架已就绪）** |
| **M4：开源发布（转 Public）** | 完善英文/中文 README、架构图、零算力在线 Demo、CI 与安全审计 | 仓库切为 Public 正式发布 `v0.1.0` | 待开始 |

---

## 5. 已定技术栈与剩余待决项

### 已锁定决策
- [x] **前端技术栈**：`React + Vite + TypeScript`
- [x] **伴生语音主仓**：`JEPA-Duplexa-Preview`（4 方法 Python SDK + FastAPI `/ws/duplex` + 可插拔 `OpenAICompatibleLLM` + 双仓 TTS WS）
- [x] **跨机连通方式**：`ali_zf` 与按量 4090 GPU 机通过**本机中转（SSH 端口转发/隧道）**连接，`ei_core` 仅配置目标 `BODY_WS_URL`（如 `ws://127.0.0.1:8765/ws/body`）与可选鉴权 Token，不暴露 GPU 机公网端口。
- [x] **P0 标杆场景与异常恢复策略**：锁定 Hero-A/B/C；`P0` 恢复策略可配置（碰撞硬锁 `ESTOP`，滑脱/抓空默认悬停等确认或可配自动重试 1 次）。

- [x] **开源协议**：锁定 **`Apache-2.0`**（与 `JEPA-Duplexa-Preview` 开源代码层、MuJoCo、LeRobot / SmolVLA 100% 兼容；本仓库仅包含中间件、仿真适配器与前端代码，不分发任何第三方非商业权重或数据集）。

### M2 `JEPA-Duplexa-Preview` 联调待确认清单（待语音仓库与模型开放后核对修改）
- [ ] **80ms `asr_partial` 累加语义与快通道 L3 急停规则**：核对 `step()` 在 `barge_in` / `reply` 期间 `asr_partial` 与 `text_delta` 的刷新/清空时机，确认否定词排除（如“别停下”）与同轮防重入窗口。
- [ ] **80ms `emotion` / `paralinguistic` 输出分布与节流参数**：核对真实模型输出的置信度分布与抖动频率，确认基于 `base_speed_scale` 的映射曲线、死区阈值（deadband）与节流周期（如 300ms）。
- [ ] **Preview 模式 `spoken_so_far` 估算 vs v2.0 `playback_ack`**：核对 `--tts-ws-url` 下 PCM 帧下发速率或前端播放水位回传方式，校准无 `NativeCursor` 时的时间轴字级截断精度。
- [ ] **双仓连接拓扑与 `external_interrupt` 控制帧**：确认采用「`ei-core` 主动连 `/ws/duplex`」还是「语音侧连 `ei-core` `/ws/voice`」，并在语音主仓确认 `external_interrupt` 控制帧与 `on_ai_turn_end(..., was_interrupted=True)` 的联动实现。
