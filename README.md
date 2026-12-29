# ei-voice

**面向具身智能的全双工语音-动作异步交互中间件（Full-Duplex Embodied Interaction Middleware）**

> 本项目为 `syncovox-xlab` 旗下开源中间件，与独立开源全双工语音主仓 `JEPA-Duplexa-Preview` 协同工作，重点聚焦康养陪护、医疗（言语/认知）康复与儿童教育陪伴等近距高频人机交互场景。

## 核心能力

- **正向双轨异步输出**：快轨（流式情感 TTS 200ms 内应声）掩盖慢轨（VLA / 运动规划 300–800ms 延迟）。
- **双源打断确定性仲裁**：统一仲裁用户语音打断（`L0`–`L3`）与机器人本体事件（`P0`–`P2`），满足 `L3 > P0 > L2 > L1 > P1 > L0`。
- **物理异常自打断（Self-Barge-in）与语言修复**：底层发生滑脱、碰撞、抓空等 `P0` 异常时，毫秒级掐断当前 TTS、按已播报水位（`spoken_so_far`）刷新语音跨轮记忆，并向可插拔 LLM 注入结构化修复事实，切换温柔安抚语气。
- **情感/副语言动作调制**：不重训 VLA，将情绪/副语言信号直接映射为速度系数（`speed_scale`）与柔顺度参数。
- **黑盒 `PolicyAdapter` 三阶段渐进**：零 GPU `sim-mock` → `sim-libero`（几何原语）→ `sim-libero`（SmolVLA / 可选 OpenVLA-OFT）。
- **三栏可视化控制台与零算力 Replay**：支持 Live 实时控制、手动故障注入、端到端延迟瀑布图，以及离线静态回放。

## 设计文档（M0 已冻结）

- [路线图与进度跟踪（00-roadmap.md）](docs/00-roadmap.md)
- [系统架构设计（01-architecture.md）](docs/01-architecture.md)
- [核心通信协议规范 v0.1（02-protocol.md）](docs/02-protocol.md)

## 开源协议

本项目代码遵循 [Apache License 2.0](LICENSE)（与上游 `JEPA-Duplexa-Preview` 代码、MuJoCo、LeRobot / SmolVLA 保持一致；本项目不随仓分发任何第三方非商业数据集或受限权重）。
