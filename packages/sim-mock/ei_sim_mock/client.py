from __future__ import annotations

import argparse
import asyncio
import logging

import websockets

from ei_protocol import ControlCommandPayload, parse_envelope

from .engine import MockArmEngine

logger = logging.getLogger("ei_sim_mock")


async def run_sim_client(core_ws_url: str, hz: float = 20.0) -> None:
    engine = MockArmEngine()
    dt = 1.0 / max(1.0, hz)

    while True:
        try:
            logger.info("Connecting sim-mock to %s ...", core_ws_url)
            async with websockets.connect(core_ws_url) as ws:
                logger.info("Connected to ei-core body endpoint.")

                async def recv_loop() -> None:
                    async for raw in ws:
                        env, payload = parse_envelope(raw)
                        if isinstance(payload, ControlCommandPayload):
                            for out_env in engine.apply_command(env, payload):
                                await ws.send(out_env.model_dump_json())

                async def tick_loop() -> None:
                    while True:
                        for out_env in engine.step():
                            await ws.send(out_env.model_dump_json())
                        await asyncio.sleep(dt)

                recv_task = asyncio.create_task(recv_loop())
                tick_task = asyncio.create_task(tick_loop())
                done, pending = await asyncio.wait(
                    {recv_task, tick_task},
                    return_when=asyncio.FIRST_EXCEPTION,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    exc = task.exception()
                    if exc is not None:
                        raise exc
        except Exception as exc:
            logger.warning("sim-mock disconnected (%s), retrying in 1.5s...", exc)
            await asyncio.sleep(1.5)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Run zero-GPU sim-mock microservice")
    parser.add_argument("--core-ws-url", default="ws://127.0.0.1:8000/ws/body", help="ei-core /ws/body URL")
    parser.add_argument("--hz", type=float, default=20.0, help="Simulation tick rate (default 20Hz)")
    args = parser.parse_args()
    asyncio.run(run_sim_client(args.core_ws_url, hz=args.hz))


if __name__ == "__main__":
    main()
