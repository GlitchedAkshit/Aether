"""Entry point: python -m aether [--simulate] [--camera N] [--demo]"""

from __future__ import annotations

import argparse
import logging
import threading
from pathlib import Path

import psutil
import uvicorn

from .config import ConfigStore
from .hands import HandPipeline
from .server import create_app
from .sources import CameraSource, SimulatedSource

PROJECT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"  # Loopback only: nothing on the Wi-Fi can reach the sidecar.


def exit_with_parent(pid: int, server: uvicorn.Server) -> None:
    """Shut down when the launcher goes away, however it goes away, so the webcam
    is never left running behind a closed window."""
    try:
        psutil.Process(pid).wait()
    except psutil.NoSuchProcess:
        pass
    logging.getLogger("aether").info("Launcher closed, shutting down")
    server.should_exit = True


def main() -> None:
    parser = argparse.ArgumentParser(prog="aether")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--camera", type=int, default=0, help="webcam index")
    parser.add_argument("--simulate", action="store_true", help="scripted hand instead of the webcam")
    parser.add_argument("--config", type=Path, default=PROJECT / "devices.json", help="your devices, scenes and apps")
    parser.add_argument("--demo", action="store_true", help="an invented network and invented devices instead of yours")
    parser.add_argument("--parent-pid", type=int, help="exit when this process exits")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(name)-18s %(message)s", datefmt="%H:%M:%S")

    pipeline = HandPipeline()
    source = SimulatedSource(pipeline) if args.simulate else CameraSource(pipeline, args.camera)
    store = ConfigStore(args.config, template=PROJECT / "devices.example.json", demo=args.demo)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(source, store),
            host=HOST,
            port=args.port,
            log_level="warning",
            ws_per_message_deflate=False,
            ws_max_size=16 * 1024,
            timeout_graceful_shutdown=2,
        )
    )
    if args.parent_pid:
        threading.Thread(target=exit_with_parent, args=(args.parent_pid, server), daemon=True).start()
    logging.getLogger("aether").info("Sidecar on ws://%s:%d/ws (%s)", HOST, args.port, source.kind)
    server.run()


if __name__ == "__main__":
    main()
