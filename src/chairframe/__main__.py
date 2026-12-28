"""python -m chairframe: runs the server with settings from the environment (see config.py)."""

from __future__ import annotations

import logging
import os

import uvicorn

from .app import create_app
from .config import Config


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its lines name people's calendars
    config = Config.from_env()
    # No access log by default: the frame polls every few seconds and would fill the log.
    uvicorn.run(
        create_app(config),
        host=config.host,
        port=config.port,
        access_log=os.environ.get("ACCESS_LOG", "").lower() in ("1", "true", "yes"),
        log_config=None,
        proxy_headers=False,
        server_header=False,
        # Pages wait up to 25 s for news of the family calendar, and Docker gives us 10 s to save and stop.
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
