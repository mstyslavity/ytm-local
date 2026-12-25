"""Android Chaquopy entrypoint that launches the local FastAPI/Uvicorn server."""

from __future__ import annotations

import asyncio
import os
import threading
import traceback

_SERVER_THREAD: threading.Thread | None = None
_LOCK = threading.Lock()
_LAST_ERROR: str = ""


def get_last_error() -> str:
    return _LAST_ERROR


def start_server(data_dir: str, download_dir: str, port: int = 8765) -> None:
    """Start the FastAPI app on 127.0.0.1:<port> in a background daemon thread."""
    global _SERVER_THREAD, _LAST_ERROR
    with _LOCK:
        if _SERVER_THREAD is not None and _SERVER_THREAD.is_alive():
            return
        _LAST_ERROR = ""
        os.environ["HOME"] = data_dir
        os.environ["YTM_DATA_DIR"] = data_dir
        os.environ["YTM_DOWNLOAD_DIR"] = download_dir
        os.environ["YTM_ANDROID"] = "1"

        def _runner() -> None:
            global _LAST_ERROR
            try:
                import uvicorn
                from app.main import app as fastapi_app

                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                cfg = uvicorn.Config(
                    fastapi_app,
                    host="127.0.0.1",
                    port=int(port),
                    log_level="warning",
                    access_log=False,
                    lifespan="on",
                )
                server = uvicorn.Server(cfg)
                server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
                loop.run_until_complete(server.serve())
            except Exception:
                _LAST_ERROR = traceback.format_exc()

        _SERVER_THREAD = threading.Thread(target=_runner, name="ytm-uvicorn", daemon=True)
        _SERVER_THREAD.start()
