from __future__ import annotations

import argparse
import asyncio
import logging

import websockets

from ei_protocol import ControlCommandPayload, parse_envelope

from .config import LiberoSimConfig
from .env_runner import HeadlessLiberoRunner

logger = logging.getLogger("ei_sim_libero")


async def run_libero_service(config: LiberoSimConfig, core_ws_url: str, media_port: int | None = None) -> None:
    runner = HeadlessLiberoRunner(config)
    dt = 1.0 / max(1.0, config.control_hz)
    media_clients: set = set()

    media_server = None
    if media_port is not None:
        async def media_handler(ws) -> None:
            media_clients.add(ws)
            try:
                await ws.wait_closed()
            finally:
                media_clients.discard(ws)

        media_server = await websockets.serve(media_handler, "0.0.0.0", media_port)
        logger.info("Media plane binary JPEG stream listening on ws://0.0.0.0:%d", media_port)

    try:
        while True:
            try:
                logger.info(
                    "Connecting sim-libero (backend=%s, policy=%s) to %s ...",
                    config.backend,
                    config.policy,
                    core_ws_url,
                )
                async with websockets.connect(core_ws_url) as ws:
                    logger.info("Connected to ei-core /ws/body.")

                    async def recv_loop() -> None:
                        async for raw in ws:
                            env, payload = parse_envelope(raw)
                            if isinstance(payload, ControlCommandPayload):
                                for out_env in runner.apply_command(env, payload):
                                    await ws.send(out_env.model_dump_json())

                    async def tick_loop() -> None:
                        while True:
                            for out_env in runner.step():
                                await ws.send(out_env.model_dump_json())
                            if media_clients:
                                frame_bytes = runner.backend.render_stream_jpeg()
                                if frame_bytes:
                                    for mws in list(media_clients):
                                        try:
                                            await mws.send(frame_bytes)
                                        except Exception:
                                            media_clients.discard(mws)
                            await asyncio.sleep(dt)

                    recv_task = asyncio.create_task(recv_loop())
                    tick_task = asyncio.create_task(tick_loop())
                    done, pending = await asyncio.wait(
                        {recv_task, tick_task},
                        return_when=asyncio.FIRST_EXCEPTION,
                    )
                    for t in pending:
                        t.cancel()
                    for t in done:
                        exc = t.exception()
                        if exc is not None:
                            raise exc
            except Exception as exc:
                logger.warning("sim-libero disconnected (%s), retrying in 1.5s...", exc)
                await asyncio.sleep(1.5)
    finally:
        if media_server is not None:
            media_server.close()
            await media_server.wait_closed()
        runner.backend.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Run headless MuJoCo/LIBERO microservice for ei-voice")
    parser.add_argument("--backend", choices=["dry-run", "libero"], default="dry-run")
    parser.add_argument("--policy", choices=["primitive", "smolvla"], default="primitive")
    parser.add_argument("--suite", default="libero_object")
    parser.add_argument("--task-id", type=int, default=0)
    parser.add_argument("--core-ws-url", default="ws://127.0.0.1:8000/ws/body")
    parser.add_argument("--hz", type=float, default=20.0)
    parser.add_argument("--media-port", type=int, default=8766, help="Separate media plane WS port (0 to disable)")
    args = parser.parse_args()

    cfg = LiberoSimConfig(
        backend=args.backend,
        policy=args.policy,
        task_suite=args.suite,
        task_id=args.task_id,
        control_hz=args.hz,
    )
    asyncio.run(run_libero_service(cfg, args.core_ws_url, media_port=args.media_port or None))


if __name__ == "__main__":
    main()
