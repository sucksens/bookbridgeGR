"""Configuración del puente (variables de entorno)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

SERVER_VERSION = "0.8.0"
DEFAULT_PLUGIN_VERSION = "0.0.0"


def read_plugin_version(plugin_dir: str) -> str:
    """Lee PLUGIN_VERSION de main.lua, como hace el servidor del plugin original."""
    try:
        with open(os.path.join(plugin_dir, "main.lua"), encoding="utf-8") as fh:
            text = fh.read()
        m = re.search(r'PLUGIN_VERSION\s*=\s*"([0-9.]+)"', text)
        if m:
            return m.group(1)
    except OSError:
        pass
    return DEFAULT_PLUGIN_VERSION


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8080
    data_dir: str = "data"
    secret: str = "bookbridge_dev_secret"
    grimmory_base_url: str = "http://grimmory:6060"
    plugin_dir: str = ""
    index_ttl_seconds: int = 60
    index_refetch_min_seconds: int = 10
    upstream_timeout: int = 30
    want_to_read_shelf: str = "Quiero leer"
    timezone: str = "Etc/UTC"
    grimmory_public_url: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        here = os.path.dirname(os.path.abspath(__file__))
        default_plugin_dir = os.path.normpath(
            os.path.join(here, "..", "koreader-plugin", "bookbridgegr.koplugin")
        )

        def env_int(name: str, default: int) -> int:
            try:
                return int(os.environ.get(name, "") or default)
            except ValueError:
                return default

        return cls(
            host=os.environ.get("BRIDGE_HOST", "0.0.0.0"),
            port=env_int("BRIDGE_PORT", 8080),
            data_dir=os.environ.get("BRIDGE_DATA_DIR", "data"),
            secret=os.environ.get("BRIDGE_SECRET", "bookbridge_dev_secret"),
            grimmory_base_url=os.environ.get("GRIMMORY_BASE_URL", "http://grimmory:6060").rstrip("/"),
            plugin_dir=os.environ.get("BRIDGE_PLUGIN_DIR", "") or default_plugin_dir,
            index_ttl_seconds=env_int("BRIDGE_INDEX_TTL", 60),
            index_refetch_min_seconds=env_int("BRIDGE_INDEX_REFETCH_MIN", 10),
            upstream_timeout=env_int("BRIDGE_UPSTREAM_TIMEOUT", 30),
            want_to_read_shelf=os.environ.get("BRIDGE_WANT_TO_READ_SHELF", "Quiero leer").strip() or "Quiero leer",
            timezone=os.environ.get("TZ", "Etc/UTC").strip() or "Etc/UTC",
            grimmory_public_url=os.environ.get("GRIMMORY_PUBLIC_URL", "").strip().rstrip("/"),
        )
