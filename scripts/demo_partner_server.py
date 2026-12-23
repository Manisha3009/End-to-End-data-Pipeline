"""Run the demo partner API on a free local port for as long as a script needs it."""

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn
from fastapi import FastAPI

from api.routes.partner_demo import router


@contextmanager
def demo_partner_api() -> Iterator[str]:
    """Yield the URL of a running demo endpoint, then shut the server down."""
    app = FastAPI()
    app.include_router(router)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("The demo partner API did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}/partner-demo/orders"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
