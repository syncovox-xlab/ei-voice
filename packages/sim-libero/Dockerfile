FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    MUJOCO_GL=egl \
    PYOPENGL_PLATFORM=egl \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv git \
    libegl1-mesa libgl1-mesa-glx libgles2-mesa libosmesa6 libglfw3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY packages/protocol /app/packages/protocol
COPY packages/sim-libero /app/packages/sim-libero

RUN pip3 install --no-cache-dir --upgrade pip \
    && pip3 install --no-cache-dir /app/packages/protocol /app/packages/sim-libero[libero]

# Control plane connects outbound to ei-core /ws/body; Media plane serves 720p frames on 8766
EXPOSE 8766
ENTRYPOINT ["ei-sim-libero"]
CMD ["--backend", "libero", "--core-ws-url", "ws://127.0.0.1:8000/ws/body", "--media-port", "8766"]
