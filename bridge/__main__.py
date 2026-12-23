"""Arranque del puente: python -m bridge"""
from __future__ import annotations

import logging
import os

from .config import Config
from .server import serve
from .service import BridgeService
from .store import Store


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    os.makedirs(config.data_dir, exist_ok=True)
    if config.secret == "bookbridge_dev_secret":
        logging.getLogger("bookbridgegr.bridge").warning(
            "BRIDGE_SECRET tiene el valor de desarrollo; define una clave propia si el puente sale de local"
        )
    store = Store(os.path.join(config.data_dir, "bridge.sqlite3"))
    service = BridgeService(config, store)
    try:
        serve(service, config.host, config.port)
    finally:
        store.close()


if __name__ == "__main__":
    main()
