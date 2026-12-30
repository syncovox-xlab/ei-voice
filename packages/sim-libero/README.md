# ei-sim-libero（无头 MuJoCo / LIBERO 微服务）

面向按量单卡 GPU 服务器（如 RTX 4090 24GB）的独立无头仿真微服务，采用 `MUJOCO_GL=egl` 离屏渲染，实现：
- **双分辨率渲染分离**：低清帧（`224×224`）喂给策略网络（阶段 3 SmolVLA），高清帧（`1280×720` JPEG）走独立媒体面端口推流，绝不阻塞控制面 `L3/P0` 通信；
- **黑盒 `PolicyAdapter`**：阶段 2 默认使用 `GeometricPrimitivePolicy`（确定性 7-DoF OSC_POSE 增量动作块），阶段 3 可无缝切换 `SmolVLAPolicyAdapter`（LeRobot）；
- **轨迹平滑与安全回退**：支持 L1 `speed_scale` 增量调速、L2 `PUT_DOWN_AND_RELEASE` 持物放回桌面（规避半空松爪摔落与 VLA OOD 抽搐）、L3 阻尼急停；
- **20Hz 物理异常监测 + 手动故障注入**：接触力超限（`COLLISION_DETECTED`）、夹爪滑脱（`OBJECT_SLIP`）、抓空（`GRASP_MISS`）边沿防抖上报。

---

## GPU 服务器快速启动指南

### 1. 拉取代码并创建独立环境（零鉴权）

```bash
git clone https://github.com/syncovox-xlab/ei-voice.git
cd ei-voice
python3 -m venv .venv-libero && source .venv-libero/bin/activate
pip install -e packages/protocol -e "packages/sim-libero[libero]"
# 安装 LIBERO 官方包（如尚未安装）
pip install git+https://github.com/Lifelong-Robot-Learning/LIBERO.git
```

### 2. 无 GPU / 冒烟自检（Dry-Run 模式）

```bash
ei-sim-libero --backend dry-run --core-ws-url ws://127.0.0.1:8000/ws/body
```

### 3. 启动真实无头 LIBERO 物理仿真（4090 GPU）

```bash
export MUJOCO_GL=egl
export PYOPENGL_PLATFORM=egl
ei-sim-libero \
  --backend libero \
  --suite libero_object \
  --task-id 0 \
  --core-ws-url ws://127.0.0.1:8000/ws/body \
  --media-port 8766
```

### 4. 通过本机 SSH 隧道与 `ali_zf` 中间件联通示例

在本机执行（将 `ali_zf:8000` 转发至 GPU 机本地 `127.0.0.1:8000`，并将 GPU 机 `8766` 媒体面拉回本机预览）：

```bash
# 终端 1：把 ali_zf 的 ei-core (8000) 拉到本机 18000
ssh -N -L 18000:127.0.0.1:8000 ali_zf

# 终端 2：把本机 18000 反向映射给 GPU 机的 8000，同时把 GPU 机的 8766 拉回本机
ssh -N -R 8000:127.0.0.1:18000 -L 8766:127.0.0.1:8766 <your-gpu-host>
```
