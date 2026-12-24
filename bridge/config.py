"""Configuración del puente (variables de entorno)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

SERVER_VERSION = "0.9.0"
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
    upstream_timeout: int = 8
    download_timeout: int = 120
    want_to_read_shelf: str = "Quiero leer"
    timezone: str = "Etc/UTC"
    grimmory_public_url: str = ""
    upstream_retries: int = 2
    upstream_backoff_seconds: float = 0.25
    upstream_backoff_max_seconds: float = 2.0
    upstream_concurrency: int = 4
    # 0 desactiva la caché de catálogo (valor por defecto en pruebas unitarias;
    # from_env usa 10 s si no se define BRIDGE_CATALOG_CACHE_TTL).
    catalog_cache_ttl_seconds: float = 0.0
    maintenance_interval_seconds: float = 15.0
    stats_retry_base_seconds: float = 15.0
    stats_retry_max_seconds: float = 3600.0
    backup_interval_seconds: float = 86400.0
    backup_keep: int = 7
    backup_dir: str = ""
    books_dir: str = "/books"
    max_body_bytes: int = 2 * 1024 * 1024
    skip_audiobook_libraries: bool = True

    def backup_directory(self) -> str:
        if self.backup_dir:
            return self.backup_dir
        return os.path.join(self.data_dir, "backups")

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

        def env_float(name: str, default: float) -> float:
            try:
                return float(os.environ.get(name, "") or default)
            except ValueError:
                return default

        data_dir = os.environ.get("BRIDGE_DATA_DIR", "data")
        return cls(
            host=os.environ.get("BRIDGE_HOST", "0.0.0.0"),
            port=env_int("BRIDGE_PORT", 8080),
            data_dir=data_dir,
            secret=os.environ.get("BRIDGE_SECRET", "bookbridge_dev_secret"),
            grimmory_base_url=os.environ.get("GRIMMORY_BASE_URL", "http://grimmory:6060").rstrip("/"),
            plugin_dir=os.environ.get("BRIDGE_PLUGIN_DIR", "") or default_plugin_dir,
            index_ttl_seconds=env_int("BRIDGE_INDEX_TTL", 60),
            index_refetch_min_seconds=env_int("BRIDGE_INDEX_REFETCH_MIN", 10),
            upstream_timeout=env_int("BRIDGE_UPSTREAM_TIMEOUT", 8),
            download_timeout=env_int("BRIDGE_DOWNLOAD_TIMEOUT", 120),
            want_to_read_shelf=os.environ.get("BRIDGE_WANT_TO_READ_SHELF", "Quiero leer").strip() or "Quiero leer",
            timezone=os.environ.get("TZ", "Etc/UTC").strip() or "Etc/UTC",
            grimmory_public_url=os.environ.get("GRIMMORY_PUBLIC_URL", "").strip().rstrip("/"),
            upstream_retries=max(0, min(env_int("BRIDGE_UPSTREAM_RETRIES", 2), 10)),
            upstream_backoff_seconds=max(0.0, env_float("BRIDGE_UPSTREAM_BACKOFF", 0.25)),
            upstream_backoff_max_seconds=max(0.0, env_float("BRIDGE_UPSTREAM_BACKOFF_MAX", 2.0)),
            upstream_concurrency=max(1, min(env_int("BRIDGE_UPSTREAM_CONCURRENCY", 4), 32)),
            catalog_cache_ttl_seconds=max(0.0, env_float("BRIDGE_CATALOG_CACHE_TTL", 30.0)),
            maintenance_interval_seconds=max(1.0, env_float("BRIDGE_MAINTENANCE_INTERVAL", 15.0)),
            stats_retry_base_seconds=max(0.0, env_float("BRIDGE_STATS_RETRY_BASE", 15.0)),
            stats_retry_max_seconds=max(0.0, env_float("BRIDGE_STATS_RETRY_MAX", 3600.0)),
            backup_interval_seconds=max(0.0, env_float("BRIDGE_BACKUP_INTERVAL", 86400.0)),
            backup_keep=max(1, env_int("BRIDGE_BACKUP_KEEP", 7)),
            backup_dir=os.environ.get("BRIDGE_BACKUP_DIR", "").strip(),
            books_dir=os.environ.get("BRIDGE_BOOKS_DIR", "/books").strip() or "/books",
            max_body_bytes=max(1024 * 1024, env_int("BRIDGE_MAX_BODY_BYTES", 2 * 1024 * 1024)),
            skip_audiobook_libraries=str(
                os.environ.get("BRIDGE_SKIP_AUDIOBOOK_LIBRARIES", "1")
            ).strip().lower() not in ("0", "false", "no", "off"),
        )
