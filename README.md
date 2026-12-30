# ei-voice

[![CI](https://github.com/syncovox-xlab/ei-voice/actions/workflows/ci.yml/badge.svg)](https://github.com/syncovox-xlab/ei-voice/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

**面向具身智能的全双工语音-动作异步交互中间件（Full-Duplex Embodied Interaction Middleware）**

> 本项目为 `syncovox-xlab` 旗下开源中间件，与独立开源全双工语音主仓 `JEPA-Duplexa-Preview` 协同工作，重点聚焦康养陪护、医疗（言语/认知）康复与儿童教育陪伴等近距高频人机交互场景。

## 核心能力

- **正向双轨异步输出**：快轨（流式情感 TTS 200ms 内应声）掩盖慢轨（VLA / 运动规划 300–800ms 延迟）。
- **双源打断确定性仲裁**：统一仲裁用户语音打断（`L0`–`L3`）与机器人本体事件（`P0`–`P2`），满足 `L3 > P0 > L2 > L1 > P1 > L0`。
- **物理异常自打断（Self-Barge-in）与语言修复**：底层发生滑脱、碰撞、抓空等 `P0` 异常时，毫秒级掐断当前 TTS、按已播报水位（`spoken_so_far`）刷新语音跨轮记忆，并向可插拔 LLM 注入结构化修复事实，切换温柔安抚语气。
- **情感/副语言动作调制**：不重训 VLA，将情绪/副语言信号直接映射为速度系数（`speed_scale`）与柔顺度参数。
- **黑盒 `PolicyAdapter` 三阶段渐进**：零 GPU `sim-mock` → `sim-libero`（几何原语）→ `sim-libero`（SmolVLA / 可选 OpenVLA-OFT）。
- **三栏可视化控制台与零算力 Replay**：支持 Live 实时控制、手动故障注入、真实端到端延迟瀑布图，以及前后端 100% 同构的离线静态回放。

## QuickStart（零 GPU 本地体验）

### 方式 A：单条命令一键启动（推荐）

```bash
# 自动初始化 Python 虚拟环境并同时拉起 ei-core + sim-mock + web 控制台
./scripts/dev.sh
```

或者使用 **Docker Compose** 一键启动：

```bash
docker compose up --build
```

### 方式 B：分步手动启动与运行测试

```bash
# 1. 安装依赖并运行全套测试与协议一致性检查
python3 -m venv .venv && source .venv/bin/activate
pip install -e "packages/protocol[dev]" -e "packages/core[dev]" -e "packages/sim-mock[dev]"
ei-export-schema -o docs/protocol.schema.json --check
pytest -v

# 2. 启动核心中间件（端口 8000）与 20Hz 零 GPU 仿真微服务
uvicorn ei_core.server:create_app --factory --host 0.0.0.0 --port 8000
ei-sim-mock --core-ws-url ws://127.0.0.1:8000/ws/body

# 3. 启动三栏网页控制台（端口 5173）
cd web && npm install && npm run dev
```

打开浏览器访问 `http://localhost:5173`：
- **零算力 Replay 模式**：无需启动后端，直接点击 **「▶ 播放 Hero-B 滑脱自打断回放」** 体验完整事件流与延迟瀑布图。
- **Live WS 模式**：切换到 Live 模式，点击中栏按钮即可实时测试 **Hero-A（L2 中途改目标，含持物安全放回桌面）**、**Hero-B（P0 模拟滑脱自打断）**、**Hero-C（L1 实时减速）** 与 **L3 急停**。

## 设计文档

- [路线图与进度跟踪（00-roadmap.md）](docs/00-roadmap.md)
- [系统架构设计（01-architecture.md）](docs/01-architecture.md)
- [核心通信协议规范 v0.1（02-protocol.md）](docs/02-protocol.md)
- [自动导出 JSON Schema（protocol.schema.json）](docs/protocol.schema.json)

## 开源协议

本项目代码遵循 [Apache License 2.0](LICENSE)（与上游 `JEPA-Duplexa-Preview` 代码、MuJoCo、LeRobot / SmolVLA 保持一致；本项目不随仓分发任何第三方非商业数据集或受限权重）。
