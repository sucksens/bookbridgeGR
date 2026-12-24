"""Reglas y operaciones del puente bookbridgeGR (sin HTTP)."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import os
import re
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .config import SERVER_VERSION, read_plugin_version
from .errors import BridgeError
from .epubcfi import (
    EpubBook, EpubError, cfi_to_xpointers, load_epub_bytes, load_epub_file, xpointer_to_cfi,
)
from .grimmory import GrimmoryClient, GrimmoryError, NotLinkedError
from .catalog import Catalog

LOG = logging.getLogger("bookbridgegr.service")
HASH_RE = re.compile(r"^[0-9a-fA-F]{32}$")

# Plugin (KOReader) -> Grimmory read_status
STATUS_TO_GRIM = {"reading": "READING", "complete": "READ", "abandoned": "PAUSED"}
# Grimmory read_status -> plugin vocabulary (only the three the sidecar allows)
GRIM_TO_PLUGIN = {
    "READING": "reading",
    "RE_READING": "reading",
    "PARTIALLY_READ": "reading",
    "READ": "complete",
    "PAUSED": "abandoned",
    "ABANDONED": "abandoned",
}
PLUGIN_STATUSES = tuple(STATUS_TO_GRIM.keys())

# Capacidades anunciadas (F2–F5).
CAPABILITIES = [
    "bookStateEditTimes", "sidecarState", "annotationPendingBooks", "bookmarkSync",
    "catalogListsV2", "catalogPublishedSort", "catalogBooksQuery", "catalogDeviceBooks",
    "catalogBulkManifest", "catalogDashboardSections",
]


def _is_hash(value) -> bool:
    return isinstance(value, str) and bool(HASH_RE.match(value))


def _utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _date_only(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            return text[:10]
    return None


class BridgeService:
    def __init__(self, config, store, client: GrimmoryClient | None = None):
        self.config = config
        self.store = store
        self.client = client or GrimmoryClient(store, config)
        self._stats_lock = threading.Lock()
        self._session_post_lock = threading.Lock()
        self._book_type_cache = {}
        self._index_lock = threading.RLock()
        self._backup_lock = threading.Lock()
        self._account_epoch = 0
        self._epubs = {}
        self._epubs_lock = threading.Lock()
        self._worker = None
        self.catalog = Catalog(self)

    # --------------------------------------------------------------- cuenta
    def status(self) -> dict:
        account = self.store.get_account()
        queue = self.store.stats_queue_counts()
        queue_info = {"pending_sessions": queue["pending"], "dead_sessions": queue["dead"],
                      "last_backup_at": self.store.get_meta("last_backup_at")}
        if not account:
            return {"linked": False, "default_grimmory_url": self.config.grimmory_base_url, **queue_info}
        return {
            "linked": True,
            "grimmory_url": account["grimmory_url"],
            "username": account["username"],
            "koreader_username": account["koreader_username"],
            "linked_at": account["linked_at"],
            "library_version": self.store.get_meta("library_version"),
            "index_books": self.store.index_count(),
            "plugin_version": read_plugin_version(self.config.plugin_dir),
            "server_version": SERVER_VERSION,
            **queue_info,
        }

    def link(self, grimmory_url, username, password, koreader_username, koreader_password) -> dict:
        if not username or not password:
            raise BridgeError(400, "Faltan usuario o contraseña de Grimmory")
        if not koreader_username or not koreader_password:
            raise BridgeError(400, "Faltan usuario o contraseña de KOReader")
        try:
            result = self.client.link(grimmory_url, username, password,
                                      koreader_username, koreader_password)
        except GrimmoryError as err:
            raise BridgeError(400 if err.status in (0, 400, 401, 403, 404) else 502, err.message, err.data)
        # El índice depende de la cuenta; el estado conocido se rellena al preguntar.
        self.store.delete_meta("library_version")
        self.store.delete_meta("library_indexed_at")
        with self._epubs_lock:
            self._epubs.clear()
        self._book_type_cache.clear()
        self._account_epoch += 1
        self.catalog.invalidate_all()
        return result

    def unlink(self) -> None:
        self.client.unlink()
        with self._epubs_lock:
            self._epubs.clear()
        self._book_type_cache.clear()
        self._account_epoch += 1
        self.catalog.invalidate_all()

    # ----------------------------------------------------------------- auth
    def auth_ok(self, headers) -> bool:
        account = self.store.get_account()
        if not account:
            return False
        user = (headers.get("x-auth-user") or "").strip()
        key = (headers.get("x-auth-key") or "").strip().lower()
        if not user or not key:
            return False
        if hmac.compare_digest(user, account["koreader_username"]) and hmac.compare_digest(
            key, account["koreader_password_md5"].lower()
        ):
            return True
        # Grimmory pudo cambiar las credenciales KOReader: se releen una vez.
        try:
            self.client.fetch_koreader_user()
        except (NotLinkedError, GrimmoryError):
            return False
        account = self.store.get_account() or account
        return hmac.compare_digest(user, account["koreader_username"]) and hmac.compare_digest(
            key, account["koreader_password_md5"].lower()
        )

    def require_auth(self, headers) -> str:
        if not self.auth_ok(headers):
            raise BridgeError(401, "Usuario o clave KOReader no aceptados")
        account = self.store.get_account()
        return account["koreader_username"] if account else ""

    def auth_response(self, headers) -> dict:
        return {"username": self.require_auth(headers)}

    # ------------------------------------------------------------ versión/zip
    # ------------------------------------------------------------- catálogo
    def catalog_root(self) -> dict:
        return self.catalog.root()

    def catalog_section(self, section: str, query=None) -> dict:
        return self.catalog.section(section, query or {})

    def catalog_books(self, params: dict) -> dict:
        return self.catalog.books(params)

    def catalog_device_books(self, payload: dict) -> dict:
        return self.catalog.device_books(payload)

    def catalog_book(self, book_id: int, query=None) -> dict:
        return self.catalog.book_detail(book_id, query or {})

    def catalog_manifest(self, query=None) -> dict:
        return self.catalog.manifest(query or {})

    def catalog_dashboard(self) -> dict:
        return self.catalog.dashboard()

    def catalog_dashboard_discover(self) -> dict:
        return self.catalog.dashboard_discover()

    def catalog_dashboard_section(self, section_type: str) -> dict:
        return self.catalog.dashboard_section(section_type)

    def catalog_file_download(self, file_id: int):
        return self.catalog.file_download(file_id)

    def catalog_book_thumbnail(self, book_id: int):
        return self.catalog.thumbnail(book_id)

    def catalog_author_photo(self, author_id: int):
        return self.catalog.author_photo(author_id)

    def catalog_set_read_status(self, book_id: int, payload: dict) -> dict:
        return self.catalog.set_read_status(book_id, payload)

    def catalog_set_rating(self, book_id: int, payload: dict) -> dict:
        return self.catalog.set_rating(book_id, payload)

    def version_info(self) -> dict:
        return {
            "serverVersion": SERVER_VERSION,
            "pluginVersion": read_plugin_version(self.config.plugin_dir),
            "capabilities": list(CAPABILITIES),
        }

    def package_bytes(self) -> bytes:
        plugin_dir = self.config.plugin_dir
        if not os.path.isdir(plugin_dir) or not os.path.isfile(os.path.join(plugin_dir, "main.lua")):
            raise BridgeError(503, "El paquete del plugin no está disponible en el puente")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for base, dirs, files in os.walk(plugin_dir):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for name in sorted(files):
                    if name.startswith("."):
                        continue
                    full = os.path.join(base, name)
                    rel = os.path.relpath(full, plugin_dir).replace(os.sep, "/")
                    zf.write(full, "bookbridgegr.koplugin/" + rel)
        return buffer.getvalue()

    # ------------------------------------------------------------ índice hash
    def _index_age(self) -> int:
        try:
            return int(time.time()) - int(self.store.get_meta("library_indexed_at", "0") or "0")
        except ValueError:
            return 10**9

    def rebuild_index(self) -> str:
        with self._index_lock:
            previous = self.store.get_meta("library_version")
            try:
                books = sorted(
                    self.catalog.index_books(fresh=True),
                    key=lambda item: int(item.get("id") or 0),
                )
                entries = []
                failures = []
                seen_hashes = set()
                skipped_audio = 0
                candidates = []
                for book in books:
                    book_id = book.get("id")
                    primary = book.get("primaryFile") or {}
                    file_id = primary.get("id")
                    if book_id is None or file_id is None:
                        continue
                    book_type = str(primary.get("bookType") or "EPUB").upper()
                    if primary.get("folderBased") or primary.get("isFolderBased") or book_type == "AUDIOBOOK":
                        # Audiolibros: los de carpeta hacen que /content lea un
                        # directorio (500), y los de archivo grande pueden no
                        # respetar Range (descarga completa). KOReader no los
                        # abre como documentos, así que no entran al índice.
                        skipped_audio += 1
                        continue
                    candidates.append((int(book_id), int(file_id), primary, book_type))

                def hash_book(candidate):
                    book_id = candidate[0]
                    try:
                        return candidate, self.client.partial_md5_content(book_id), None
                    except NotLinkedError:
                        raise
                    except GrimmoryError as err:
                        return candidate, None, err

                workers = min(8, max(1, int(getattr(self.config, "upstream_concurrency", 4) or 4)))
                if workers <= 1 or len(candidates) <= 1:
                    results = [hash_book(candidate) for candidate in candidates]
                else:
                    with ThreadPoolExecutor(max_workers=min(workers, len(candidates))) as pool:
                        results = list(pool.map(hash_book, candidates))

                for candidate, digest, err in results:
                    book_id, file_id, primary, book_type = candidate
                    if err is not None:
                        failures.append((book_id, err))
                        LOG.warning("Índice hash: no se pudo leer el libro %s (%s)", book_id, err.message)
                        continue
                    if digest in seen_hashes:
                        LOG.warning("Índice hash: el libro %s comparte hash con otro; se omite", book_id)
                        continue
                    seen_hashes.add(digest)
                    entries.append((
                        digest, book_id, file_id,
                        primary.get("fileName") or "", primary.get("filePath") or "",
                        book_type,
                    ))
            except NotLinkedError:
                raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
            except GrimmoryError as err:
                raise BridgeError(502, err.message, err.data)
            if books and not entries and failures:
                first = failures[0][1]
                raise BridgeError(502, first.message, first.data)
            if failures:
                LOG.warning("Índice hash: %s libro(s) omitido(s) tras error de lectura", len(failures))
            if skipped_audio:
                LOG.info("Índice hash: %s audiolibro(s)/carpeta(s) omitido(s)", skipped_audio)
            payload = "\n".join(sorted(f"{h}|{bid}|{fid}" for h, bid, fid, _n, _p, _t in entries))
            version = "lv-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
            self.store.replace_hash_index(entries, version, int(time.time()))
            if previous != version:
                self.catalog.invalidate_all()
            return version

    def ensure_index(self, force: bool = False) -> str:
        version = self.store.get_meta("library_version")
        if not force and version and self._index_age() <= self.config.index_ttl_seconds:
            return version
        with self._index_lock:
            version = self.store.get_meta("library_version")
            if not force and version and self._index_age() <= self.config.index_ttl_seconds:
                return version
            try:
                return self.rebuild_index()
            except BridgeError:
                if version:
                    LOG.warning("No se pudo refrescar el índice; se usa la versión anterior %s", version)
                    return version
                raise

    def _lookup_book(self, digest: str):
        self.ensure_index()
        found = self.store.lookup_hashes([digest]).get(digest.lower())
        if found:
            return found
        if self._index_age() >= self.config.index_refetch_min_seconds:
            self.rebuild_index()
            return self.store.lookup_hashes([digest]).get(digest.lower())
        return None

    def match_check(self, payload: dict) -> dict:
        raw_hashes = payload.get("hashes") or []
        hashes = []
        for value in raw_hashes if isinstance(raw_hashes, list) else []:
            if _is_hash(value):
                key = value.lower()
                if key not in hashes:
                    hashes.append(key)
        self.ensure_index()
        found = self.store.lookup_hashes(hashes)
        missing = [h for h in hashes if h not in found]
        if missing and self._index_age() >= self.config.index_refetch_min_seconds:
            self.rebuild_index()
            found = self.store.lookup_hashes(hashes)
        matches = []
        for digest in hashes:
            info = found.get(digest)
            if info:
                matches.append({
                    "hash": digest,
                    "bookId": info["book_id"],
                    "bookFileId": info["book_file_id"],
                    "positionCompatible":
                        str(info.get("book_type") or "EPUB").upper() == "EPUB",
                })
        return {
            "matches": matches,
            "libraryVersion": self.store.get_meta("library_version") or "lv-empty",
        }

    # ------------------------------------------------------------- progreso
    @staticmethod
    def _native_error(data, default: str) -> str:
        return GrimmoryClient._message(data, default)

    def get_progress(self, digest: str) -> dict:
        if not _is_hash(digest):
            raise BridgeError(400, "Hash de documento inválido")
        try:
            status, data, _ = self.client.koreader_native(
                "GET", f"/api/koreader/syncs/progress/{digest.lower()}"
            )
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message)
        if status == 200 and isinstance(data, dict):
            out = {}
            for key in ("timestamp", "document", "percentage", "progress", "device", "device_id", "device_name"):
                if data.get(key) is not None:
                    out[key] = data[key]
            return out
        if status == 404:
            raise BridgeError(404, self._native_error(data, "No progress found for user and book"))
        raise BridgeError(502, self._native_error(data, f"Grimmory respondió {status}"), data)

    def _put_progress_native(self, document, percentage, progress, device, device_id, timestamp):
        body = {
            "document": document,
            "percentage": round(float(percentage), 4),
            "progress": progress,
            "device": device or "bookbridgeGR",
            "device_id": device_id or "bookbridgegr-bridge",
            "timestamp": int(timestamp) if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool)
            else int(time.time()),
        }
        try:
            return self.client.koreader_native("PUT", "/api/koreader/syncs/progress", body)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message)

    def put_progress(self, body: dict) -> dict:
        document = body.get("document")
        if not _is_hash(document):
            raise BridgeError(400, "document debe ser un MD5 parcial de 32 hex")
        percentage = body.get("percentage")
        if isinstance(percentage, bool) or not isinstance(percentage, (int, float)) or not (0 <= percentage <= 1):
            raise BridgeError(400, "percentage debe estar entre 0 y 1")
        progress = body.get("progress")
        if progress is None:
            progress = ""
        if not isinstance(progress, str):
            raise BridgeError(400, "progress debe ser texto")
        status, data, _ = self._put_progress_native(
            document.lower(), percentage, progress,
            body.get("device") or "bookbridgeGR",
            body.get("device_id") or "bookbridgegr-bridge",
            body.get("timestamp"),
        )
        if status == 200:
            self.catalog.invalidate_catalog()
            return {"status": "progress updated"}
        if status == 404:
            raise BridgeError(404, self._native_error(data, "Book not found for hash " + document.lower()), data)
        if status in (401, 403):
            raise BridgeError(502, "Grimmory rechazó las credenciales KOReader del puente", data)
        raise BridgeError(502, self._native_error(data, f"Grimmory respondió {status}"), data)

    def bulk_progress(self, payload: dict) -> dict:
        items = payload.get("items")
        if not isinstance(items, list):
            raise BridgeError(400, "items debe ser una lista")
        unmatched = []
        wrote = False
        for item in items:
            if not isinstance(item, dict):
                continue
            document = item.get("hash")
            if not _is_hash(document):
                unmatched.append(document if isinstance(document, str) else "")
                continue
            percentage = item.get("percentage")
            if isinstance(percentage, bool) or not isinstance(percentage, (int, float)) or not (0 <= percentage <= 1):
                unmatched.append(document)
                continue
            progress = item.get("progress")
            if progress is None:
                progress = ""
            status, data, _ = self._put_progress_native(
                document.lower(), percentage, str(progress),
                "bookbridgeGR", "bookbridgegr-bridge", item.get("timestamp"),
            )
            if status == 200:
                wrote = True
                continue
            if status == 404:
                unmatched.append(document.lower())
                continue
            if status in (401, 403):
                raise BridgeError(502, "Grimmory rechazó las credenciales KOReader del puente", data)
            raise BridgeError(502, self._native_error(data, f"Grimmory respondió {status}"), data)
        if wrote:
            self.catalog.invalidate_catalog()
        return {"unmatched": unmatched}

    def record_sweep(self, payload: dict) -> dict:
        try:
            version = self.ensure_index()
        except BridgeError:
            version = self.store.get_meta("library_version")
        self.store.set_meta("last_sweep", json.dumps(payload or {}, ensure_ascii=False))
        return {"libraryVersion": version} if version else {}

    # ---------------------------------------------- estadísticas por página
    SESSION_GAP_SECONDS = 300   # 5 min de inactividad, como el lector web
    MIN_SESSION_SECONDS = 30    # las sesiones más cortas se descartan

    @staticmethod
    def _format_duration(seconds: int) -> str:
        hours, rem = divmod(int(seconds), 3600)
        minutes, secs = divmod(rem, 60)
        if hours:
            return f"{hours}h {minutes}m {secs}s"
        if minutes:
            return f"{minutes}m {secs}s"
        return f"{secs}s"

    @staticmethod
    def _page_percent(event: dict):
        total = event.get("total_pages") or 0
        page = event.get("page") or 0
        if total <= 0:
            return None
        return round(min(100.0, max(0.0, page / total * 100.0)), 2)

    @staticmethod
    def _page_location(event: dict) -> str:
        total = event.get("total_pages") or 0
        page = event.get("page") or 0
        return f"page {page} of {total}" if total > 0 else f"page {page}"

    def _build_stats_sessions(self, book_id: int, device_id: str, events) -> None:
        ordered = sorted(events, key=lambda e: (e["start_time"], e["page"]))
        groups, current, current_end = [], [], 0
        for event in ordered:
            if current and event["start_time"] - current_end > self.SESSION_GAP_SECONDS:
                groups.append(current)
                current, current_end = [], 0
            current.append(event)
            current_end = max(current_end, event["start_time"] + event["duration_seconds"])
        if current:
            groups.append(current)

        for group in groups:
            duration = sum(e["duration_seconds"] for e in group)
            if duration < self.MIN_SESSION_SECONDS:
                self.store.discard_stats_events(book_id, device_id, group)
                continue
            start_progress = self._page_percent(group[0])
            end_progress = self._page_percent(group[-1])
            fields = {
                "start_time": group[0]["start_time"],
                "end_time": max(e["start_time"] + e["duration_seconds"] for e in group),
                "duration_seconds": duration,
                "start_progress": start_progress,
                "end_progress": end_progress,
                "progress_delta": (
                    round(end_progress - start_progress, 2)
                    if start_progress is not None and end_progress is not None else None
                ),
                "start_location": self._page_location(group[0]),
                "end_location": self._page_location(group[-1]),
            }
            self.store.create_stats_session(book_id, device_id, group, fields)

    def _session_payload(self, book_id: int, book_type: str, session: dict) -> dict:
        def iso(epoch):
            return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        payload = {
            "bookId": book_id,
            "bookType": book_type,
            "startTime": iso(session["start_time"]),
            "endTime": iso(session["end_time"]),
            "durationSeconds": int(session["duration_seconds"]),
            "durationFormatted": self._format_duration(session["duration_seconds"]),
        }
        for key, source in (
            ("startProgress", "start_progress"),
            ("endProgress", "end_progress"),
            ("progressDelta", "progress_delta"),
        ):
            if session.get(source) is not None:
                payload[key] = session[source]
        if session.get("start_location"):
            payload["startLocation"] = str(session["start_location"])[:500]
        if session.get("end_location"):
            payload["endLocation"] = str(session["end_location"])[:500]
        return payload

    def page_stats(self, payload: dict) -> dict:
        with self._stats_lock:
            result = self._page_stats_locked(payload)
        # Intento inmediato acotado; si Grimmory falla, las sesiones quedan en la cola durable.
        outcome = self.drain_pending_sessions(limit=25)
        self.catalog.invalidate_reading_cache()
        if outcome.get("error"):
            LOG.debug("Sesiones pendientes tras page-stats: %s (quedan %s)",
                      outcome["error"], outcome.get("pending"))
        self._wake_maintenance()
        return result

    def _page_stats_locked(self, payload: dict) -> dict:
        books = payload.get("books")
        if not isinstance(books, list):
            raise BridgeError(400, "books debe ser una lista")
        device_id = str(payload.get("deviceId") or "")
        results, unmatched = [], []

        for entry in books:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                unmatched.append(digest)
                continue
            digest = digest.lower()
            info = self._lookup_book(digest)
            if not info:
                unmatched.append(digest)
                continue
            book_id = info["book_id"]

            normalized, max_start = [], 0
            for raw in entry.get("events") or []:
                if not isinstance(raw, dict):
                    continue
                try:
                    start_time = int(raw.get("startTime"))
                    page = max(0, int(raw.get("page") or 0))
                    total_pages = max(0, int(raw.get("totalPages") or 0))
                    duration = int(raw.get("durationSeconds") or 0)
                except (TypeError, ValueError):
                    continue
                if start_time <= 0:
                    continue
                duration = max(0, min(duration, 86400))
                normalized.append({
                    "start_time": start_time,
                    "page": page,
                    "total_pages": total_pages,
                    "duration_seconds": duration,
                })
                max_start = max(max_start, start_time)

            self.store.record_stats_events(book_id, device_id, normalized)
            unassigned = self.store.unassigned_stats_events(book_id, device_id)
            if unassigned:
                self._build_stats_sessions(book_id, device_id, unassigned)

            result = {"hash": digest}
            if max_start:
                result["watermark"] = max_start
            results.append(result)

        return {"results": results, "unmatched": unmatched}

    # -------------------------------------------- cola durable de sesiones
    def _session_retry_delay(self, attempts: int) -> int:
        try:
            base = max(0.0, float(getattr(self.config, "stats_retry_base_seconds", 15.0) or 0.0))
            maximum = max(0.0, float(getattr(self.config, "stats_retry_max_seconds", 3600.0) or 0.0))
        except (TypeError, ValueError):
            base, maximum = 15.0, 3600.0
        delay = base * (2 ** min(max(0, attempts), 12))
        if maximum > 0:
            delay = min(delay, maximum)
        return max(0, int(round(delay)))

    def _book_type_for(self, book_id: int) -> str:
        cached = self._book_type_cache.get(int(book_id))
        if cached:
            return cached
        value = self.store.book_type_for_book(int(book_id))
        if not value:
            book = self.client.get_book(int(book_id))
            value = str((book.get("primaryFile") or {}).get("bookType") or "EPUB").upper()
        value = value or "EPUB"
        self._book_type_cache[int(book_id)] = value
        return value

    def _session_exists_remote(self, book_id: int, payload: dict) -> bool:
        """Comprueba si una sesión ya llegó a Grimmory (para reintentos ambiguos)."""
        for page in range(10):
            data = self.client.reading_sessions_book(book_id, page, 100)
            content = data.get("content") if isinstance(data, dict) else None
            if not isinstance(content, list):
                return False
            for item in content:
                if not isinstance(item, dict):
                    continue
                if (item.get("startTime") == payload.get("startTime")
                        and item.get("endTime") == payload.get("endTime")
                        and int(item.get("durationSeconds") or 0) == int(payload.get("durationSeconds") or 0)):
                    return True
            page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
            try:
                total_pages = int(page_info.get("totalPages") or 1)
            except (TypeError, ValueError):
                total_pages = 1
            if not content or page + 1 >= total_pages:
                break
        return False

    def drain_pending_sessions(self, limit: int | None = None, now: int | None = None,
                               force: bool = False) -> dict:
        now_ts = int(time.time() if now is None else now)
        posted = attempted = 0
        error = None
        retry_at = None
        with self._session_post_lock:
            epoch = self._account_epoch
            if force:
                sessions = self.store.pending_stats_sessions(limit)
            else:
                sessions = self.store.due_stats_sessions(now_ts, limit=limit)
            for session in sessions:
                if epoch != self._account_epoch:
                    error = "la cuenta cambió mientras se enviaban sesiones"
                    break
                session_id = int(session["id"])
                book_id = int(session["book_id"])
                attempts = int(session.get("attempts") or 0)
                try:
                    book_type = self._book_type_for(book_id)
                    payload = self._session_payload(book_id, book_type, session)
                    if attempts > 0 and self._session_exists_remote(book_id, payload):
                        if epoch == self._account_epoch:
                            self.store.mark_stats_session_posted(session_id)
                        posted += 1
                        continue
                    attempted += 1
                    self.client.create_reading_session(payload)
                except NotLinkedError as err:
                    error = err.message
                    break
                except GrimmoryError as err:
                    status = int(err.status or 0)
                    error = err.message
                    if status in (400, 404, 409, 422):
                        self.store.record_stats_session_failure(
                            session_id, err.message, 0, dead=True, now=now_ts)
                    else:
                        retry_at = now_ts + self._session_retry_delay(attempts)
                        self.store.record_stats_session_failure(
                            session_id, err.message, retry_at, now=now_ts)
                        LOG.warning("No se pudo enviar la sesión %s del libro %s (%s); reintento en %s s",
                                    session_id, book_id, err.message, self._session_retry_delay(attempts))
                    break
                if epoch == self._account_epoch:
                    self.store.mark_stats_session_posted(session_id)
                posted += 1
        counts = self.store.stats_queue_counts()
        outcome = {
            "posted": posted, "attempted": attempted,
            "pending": counts["pending"], "due": counts["due"], "dead": counts["dead"],
            "error": error, "nextAttemptAt": retry_at,
        }
        return outcome

    def _wake_maintenance(self) -> None:
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.wake()

    # ------------------------------------------------------ copias de seguridad
    def backup_now(self) -> dict:
        with self._backup_lock:
            directory = self.config.backup_directory()
            os.makedirs(directory, exist_ok=True)
            now = datetime.now(timezone.utc)
            stamp = now.strftime("%Y%m%d-%H%M%S")
            path = os.path.join(directory, f"bridge-{stamp}.sqlite3")
            counter = 1
            while os.path.exists(path):
                path = os.path.join(directory, f"bridge-{stamp}-{counter}.sqlite3")
                counter += 1
            self.store.backup_to(path)
            at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            epoch = int(time.time())
            self.store.set_meta("last_backup_at", at)
            self.store.set_meta("last_backup_epoch", str(epoch))
            self.store.set_meta("last_backup_file", os.path.basename(path))
            self._rotate_backups(directory, int(getattr(self.config, "backup_keep", 7) or 7))
            size = os.path.getsize(path) if os.path.exists(path) else 0
            return {"path": path, "file": os.path.basename(path), "at": at,
                    "epoch": epoch, "size": size}

    def backup_if_due(self, now: int | None = None):
        try:
            interval = float(getattr(self.config, "backup_interval_seconds", 0.0) or 0.0)
        except (TypeError, ValueError):
            interval = 0.0
        if interval <= 0:
            return None
        now_ts = int(time.time() if now is None else now)
        try:
            last = int(self.store.get_meta("last_backup_epoch", "0") or "0")
        except ValueError:
            last = 0
        if last > 0 and now_ts - last < interval:
            return None
        return self.backup_now()

    @staticmethod
    def _rotate_backups(directory: str, keep: int) -> None:
        keep = max(1, int(keep))
        try:
            names = [name for name in os.listdir(directory)
                     if name.startswith("bridge-") and name.endswith(".sqlite3")]
        except OSError:
            return
        entries = []
        for name in names:
            path = os.path.join(directory, name)
            try:
                entries.append((os.path.getmtime(path), name, path))
            except OSError:
                continue
        entries.sort(reverse=True)
        for _mtime, _name, path in entries[keep:]:
            try:
                os.remove(path)
            except OSError:
                pass

    # ------------------------------------------------------- estado/valoración
    def _snapshot_state(self, book_id: int) -> dict:
        try:
            book = self.client.get_book(book_id)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        read = str(book.get("readStatus") or "").upper()
        plugin_status = GRIM_TO_PLUGIN.get(read)
        rating = book.get("personalRating")
        if isinstance(rating, bool) or not isinstance(rating, (int, float)):
            rating = None
        else:
            rating = int(rating)
        today = _utc_today()
        rec = self.store.get_book_state(book_id)
        if rec is None:
            rec = {
                "book_id": book_id,
                "status": plugin_status,
                "status_set": plugin_status is not None,
                "status_updated_at": today if plugin_status is not None else None,
                "rating": rating,
                "rating_set": rating is not None,
                "rating_updated_at": today if rating is not None else None,
            }
            self.store.upsert_book_state(rec)
            return rec
        changed = False
        if (rec.get("status") != plugin_status) or (bool(rec.get("status_set")) != (plugin_status is not None)):
            rec["status"] = plugin_status
            rec["status_set"] = plugin_status is not None
            rec["status_updated_at"] = today if plugin_status is not None else None
            changed = True
        if (rec.get("rating") != rating) or (bool(rec.get("rating_set")) != (rating is not None)):
            rec["rating"] = rating
            rec["rating_set"] = rating is not None
            rec["rating_updated_at"] = today if rating is not None else None
            changed = True
        if changed:
            self.store.upsert_book_state(rec)
        return rec

    def _apply_status(self, book_id: int, rec: dict, incoming: str, date_in: str) -> bool:
        server_set = bool(rec.get("status_set")) and rec.get("status") is not None
        server = rec.get("status") if server_set else None
        if incoming == server:
            return False
        if not server_set:
            wins = True
        else:
            server_date = rec.get("status_updated_at") or ""
            if date_in > server_date:
                wins = True
            elif date_in == server_date and incoming in ("complete", "abandoned") and server == "reading":
                wins = True
            else:
                wins = False
        if not wins:
            return False
        try:
            self.client.set_read_status(book_id, STATUS_TO_GRIM[incoming])
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        rec["status"] = incoming
        rec["status_set"] = True
        rec["status_updated_at"] = date_in
        self.store.upsert_book_state(rec)
        return True

    def _apply_rating(self, book_id: int, rec: dict, incoming, date_in: str) -> bool:
        server_set = bool(rec.get("rating_set")) and rec.get("rating") is not None
        server = rec.get("rating") if server_set else None
        if incoming == server:
            return False
        if not server_set:
            wins = True
        else:
            server_date = rec.get("rating_updated_at") or ""
            wins = date_in > server_date
        if not wins:
            return False
        try:
            if incoming is None:
                self.client.reset_personal_rating(book_id)
            else:
                self.client.set_personal_rating(book_id, incoming)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        rec["rating"] = incoming
        rec["rating_set"] = incoming is not None
        rec["rating_updated_at"] = date_in if incoming is not None else None
        self.store.upsert_book_state(rec)
        return True

    def book_states(self, payload: dict) -> dict:
        books = payload.get("books")
        if not isinstance(books, list):
            raise BridgeError(400, "books debe ser una lista")
        results, unmatched = [], []
        wrote = False
        fallback_date = _utc_today()
        for entry in books:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                unmatched.append(digest)
                continue
            digest = digest.lower()
            info = self._lookup_book(digest)
            if not info:
                unmatched.append(digest)
                continue
            book_id = info["book_id"]
            rec = self._snapshot_state(book_id)

            incoming_status = entry.get("status")
            if incoming_status in STATUS_TO_GRIM:
                date_in = (_date_only(entry.get("statusEditedAt"))
                           or _date_only(entry.get("statusModified")) or fallback_date)
                if self._apply_status(book_id, rec, incoming_status, date_in):
                    wrote = True

            rating_clear = entry.get("ratingCleared") is True
            rating_raw = entry.get("rating")
            has_rating = rating_clear or (
                isinstance(rating_raw, (int, float)) and not isinstance(rating_raw, bool)
            )
            if has_rating:
                if rating_clear:
                    incoming_rating = None
                else:
                    incoming_rating = int(rating_raw)
                    if not (1 <= incoming_rating <= 5):
                        incoming_rating = None
                        has_rating = False
                if has_rating:
                    date_in = (_date_only(entry.get("ratingEditedAt"))
                               or _date_only(entry.get("statusModified")) or fallback_date)
                    if self._apply_rating(book_id, rec, incoming_rating, date_in):
                        wrote = True

            result = {"hash": digest, "statusSet": False, "ratingSet": False, "reviewNoteSet": False}
            if rec.get("status_set") and rec.get("status"):
                result["statusSet"] = True
                result["status"] = rec["status"]
                result["statusUpdatedAt"] = rec.get("status_updated_at") or fallback_date
            if rec.get("rating_set") and rec.get("rating") is not None:
                result["ratingSet"] = True
                result["rating"] = int(rec["rating"])
                result["ratingUpdatedAt"] = rec.get("rating_updated_at") or fallback_date
            results.append(result)

        if wrote:
            self.catalog.invalidate_catalog()
        return {"results": results, "unmatched": unmatched}

    # -------------------------------------- subrayados y marcadores (F3)
    STYLE_TO_DRAWER = {"highlight": "lighten", "underline": "underscore",
                       "strikethrough": "strikeout", "squiggly": "underscore"}
    DRAWER_TO_STYLE = {"lighten": "highlight", "underscore": "underline",
                       "strikeout": "strikethrough", "invert": "highlight"}
    HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
    DEVICE_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
    MAX_ANNOTATION_TEXT = 5000
    MAX_ANNOTATION_NOTE = 5000
    MAX_ANNOTATION_CHAPTER = 500
    MAX_BOOKMARK_TITLE = 255

    @staticmethod
    def _note_key(datetime_value: str, pos0: str) -> str:
        return hashlib.md5(f"{datetime_value}|{pos0}".encode("utf-8")).hexdigest()

    @classmethod
    def _normalize_color(cls, value) -> str:
        text = str(value or "").strip()
        return text.upper() if cls.HEX_COLOR_RE.match(text) else "#FFFF00"

    @staticmethod
    def _datetime_from_grimmory(value) -> str:
        text = str(value or "").replace("T", " ")
        if len(text) >= 19 and text[4] == "-" and text[7] == "-" and text[13] == ":":
            return text[:19]
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def _annotation_fields_from_server(cls, ann: dict) -> dict:
        style = str(ann.get("style") or "highlight").lower()
        return {
            "drawer": cls.STYLE_TO_DRAWER.get(style, "lighten"),
            "color": cls._normalize_color(ann.get("color")),
            "text": str(ann.get("text") or ""),
            "note": str(ann.get("note") or ""),
            "chapter": str(ann.get("chapterTitle") or ""),
        }

    @staticmethod
    def _annotation_sig(rec: dict) -> str:
        parts = [str(rec.get(k) or "") for k in
                 ("datetime", "pos0", "pos1", "drawer", "text", "note", "chapter")]
        parts.append(BridgeService._normalize_color(rec.get("color")))
        raw = json.dumps(parts, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def _bookmark_sig(rec: dict) -> str:
        parts = [str(rec.get(k) or "") for k in ("datetime", "pos0", "title")]
        raw = json.dumps(parts, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def _safe_book_file(self, file_path, file_name):
        root = os.path.realpath(str(getattr(self.config, "books_dir", "/books") or "/books"))
        candidates = []
        if isinstance(file_path, str) and file_path:
            candidates.append(file_path)
        if isinstance(file_name, str) and file_name:
            candidates.append(os.path.join(root, os.path.basename(file_name)))
        for candidate in candidates:
            real = os.path.realpath(candidate)
            if (real == root or real.startswith(root + os.sep)) and os.path.isfile(real):
                return real
        return None

    def _book_epub(self, info: dict) -> EpubBook:
        book_id = info["book_id"]
        path = self._safe_book_file(info.get("file_path"), info.get("file_name"))
        stamp = (path, os.path.getmtime(path)) if path else ("download", book_id)
        with self._epubs_lock:
            cached = self._epubs.get(book_id)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            if path:
                book = load_epub_file(path)
            else:
                code, data, _ = self.client.request("GET", f"/api/v1/books/{book_id}/content", raw=True)
                if code != 200 or not isinstance(data, (bytes, bytearray)):
                    raise EpubError(f"No se pudo descargar el EPUB del libro {book_id} (HTTP {code})")
                book = load_epub_bytes(bytes(data))
        except EpubError as err:
            raise BridgeError(422, str(err))
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        with self._epubs_lock:
            if len(self._epubs) > 8:
                self._epubs.clear()
            self._epubs[book_id] = (stamp, book)
        return book

    def _book_primary(self, book_id: int) -> dict:
        try:
            book = self.client.get_book(book_id)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        return book.get("primaryFile") or {}

    def _epub_for_note(self, info: dict):
        primary = self._book_primary(info["book_id"])
        book_type = primary.get("bookType") or info.get("book_type") or "EPUB"
        if str(book_type).upper() != "EPUB":
            return None
        merged = dict(info)
        if primary.get("filePath"):
            merged["file_path"] = primary["filePath"]
        try:
            return self._book_epub(merged)
        except BridgeError as err:
            if err.status == 422:
                return None
            raise

    def _client_call(self, fn, *args):
        try:
            return fn(*args)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)

    # ------------------------------------------------------- anotaciones
    def annotations_exchange(self, payload: dict) -> dict:
        books = payload.get("books")
        if not isinstance(books, list):
            raise BridgeError(400, "books debe ser una lista")
        results, unmatched, incompatible = [], [], []
        for entry in books:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                unmatched.append(digest)
                continue
            digest = digest.lower()
            info = self._lookup_book(digest)
            if not info:
                unmatched.append(digest)
                continue
            epub = self._epub_for_note(info)
            if epub is None:
                incompatible.append(digest)
                continue
            try:
                results.append(self._annotation_book(digest, info["book_id"], epub, entry))
            except EpubError:
                incompatible.append(digest)
        return {"results": results, "unmatched": unmatched, "positionIncompatible": incompatible}

    @staticmethod
    def _annotation_entry(rec: dict) -> dict:
        entry = {
            "serverId": int(rec["server_id"]),
            "datetime": rec["datetime"],
            "drawer": rec["drawer"],
            "color": rec["color"],
            "text": rec["text"],
            "posFormat": "xpointer",
            "pos0": rec["pos0"],
            "pos1": rec.get("pos1") or rec["pos0"],
        }
        if rec.get("note"):
            entry["note"] = rec["note"]
        if rec.get("chapter"):
            entry["chapter"] = rec["chapter"]
        return entry

    def _annotation_book(self, digest: str, book_id: int, epub: EpubBook, entry: dict) -> dict:
        for change in entry.get("changes") or []:
            if isinstance(change, dict):
                self._apply_annotation_upload(book_id, epub, change)

        keys = entry.get("keys") if isinstance(entry.get("keys"), list) else []
        keys_complete = entry.get("keysComplete") is True
        sidecar_state = entry.get("sidecarState")
        if keys_complete and sidecar_state != "new":
            key_set = {str(k.get("k")) for k in keys if isinstance(k, dict) and k.get("k")}
            for link in self.store.links(book_id, "annotation"):
                deleted = link.get("deleted") or 0
                if deleted == 2 or link["device_key"] in key_set:
                    continue
                if deleted == 1:
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)
                elif link.get("acked_sig") is not None:
                    if link.get("server_id"):
                        self._client_call(self.client.delete_annotation, int(link["server_id"]))
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)

        to_apply = self._annotation_pull(book_id, epub)
        return {"hash": digest, "toApply": to_apply, "more": False}

    def _apply_annotation_upload(self, book_id: int, epub: EpubBook, change: dict) -> None:
        if (change.get("posFormat") or "xpointer") != "xpointer":
            return
        datetime_value = str(change.get("datetime") or "").strip()
        pos0 = str(change.get("pos0") or "").strip()
        pos1 = str(change.get("pos1") or "").strip() or pos0
        if not datetime_value or not pos0:
            return
        key = self._note_key(datetime_value, pos0)
        link = self.store.get_link(book_id, "annotation", key)
        if link and (link.get("deleted") or 0) == 2:
            return  # túmulo: un borrado ya confirmado no resucita
        try:
            cfi = xpointer_to_cfi(epub, pos0, pos1 if pos1 != pos0 else None)
        except EpubError:
            return
        drawer_in = str(change.get("drawer") or "lighten").lower()
        style = self.DRAWER_TO_STYLE.get(drawer_in, "highlight")
        drawer = self.STYLE_TO_DRAWER[style]
        color = self._normalize_color(change.get("color"))
        text = str(change.get("text") or "")[:self.MAX_ANNOTATION_TEXT]
        if not text.strip():
            return
        raw_note = change.get("note")
        note = str(raw_note)[:self.MAX_ANNOTATION_NOTE] if raw_note is not None else None
        raw_chapter = change.get("chapter")
        chapter = str(raw_chapter)[:self.MAX_ANNOTATION_CHAPTER] if raw_chapter else None

        active = link if link and (link.get("deleted") or 0) == 0 and link.get("server_id") else None
        server_id = int(active["server_id"]) if active else None
        stored_chapter = chapter or ""
        if server_id:
            # Grimmory solo permite cambiar color, estilo y nota por PUT; el
            # capítulo se queda con el que guardó la primera vez.
            stored_chapter = active.get("chapter") or ""
            same_pos = (active.get("pos0") == pos0 and (active.get("pos1") or "") == pos1
                        and (active.get("text") or "") == text)
            if same_pos:
                active_style = self.DRAWER_TO_STYLE.get(
                    str(active.get("drawer") or "lighten"), "highlight")
                unchanged = (self._normalize_color(active.get("color")) == color
                             and active_style == style
                             and (active.get("note") or "") == (note or ""))
                if unchanged:
                    pass
                else:
                    body = {"color": color, "style": style, "note": note or ""}
                    try:
                        updated = self.client.update_annotation(server_id, body)
                    except NotLinkedError:
                        raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
                    except GrimmoryError as err:
                        if err.status == 404:
                            server_id = None
                        else:
                            raise BridgeError(502, err.message, err.data)
                    if server_id is not None and isinstance(updated, dict) and updated:
                        color = self._normalize_color(updated.get("color") or color)
                        style = str(updated.get("style") or style).lower()
                        drawer = self.STYLE_TO_DRAWER.get(style, "lighten")
            else:
                self._client_call(self.client.delete_annotation, server_id)
                server_id = None
        if not server_id:
            body = {"bookId": book_id, "cfi": cfi, "text": text, "color": color, "style": style}
            if note:
                body["note"] = note
            if chapter:
                body["chapterTitle"] = chapter
            try:
                created = self.client.create_annotation(body)
            except NotLinkedError:
                raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
            except GrimmoryError as err:
                if err.status != 409:
                    raise BridgeError(502, err.message, err.data)
                # CFI duplicado: se reemplaza la anotación anterior por esta.
                listing = self._client_call(self.client.list_annotations, book_id)
                existing = next((a for a in listing
                                 if isinstance(a, dict) and a.get("cfi") == cfi), None)
                if not existing or existing.get("id") is None:
                    raise BridgeError(502, err.message, err.data)
                old_sid = int(existing["id"])
                old_link = self.store.get_link_by_server(book_id, "annotation", old_sid)
                if old_link:
                    old_link["deleted"] = 2
                    old_link["acked_sig"] = None
                    old_link["pending_sig"] = None
                    self.store.save_link(old_link)
                self._client_call(self.client.delete_annotation, old_sid)
                created = self._client_call(self.client.create_annotation, body)
            sid = created.get("id") if isinstance(created, dict) else None
            if sid is None:
                raise BridgeError(502, "Grimmory no devolvió el id de la anotación")
            server_id = int(sid)
            if isinstance(created, dict):
                text = str(created.get("text") or text)
                color = self._normalize_color(created.get("color") or color)
                style = str(created.get("style") or style).lower()
                drawer = self.STYLE_TO_DRAWER.get(style, "lighten")
                stored_chapter = str(created.get("chapterTitle") or chapter or "")
                if created.get("note") is not None:
                    note = str(created.get("note"))

        rec = {
            "book_id": book_id, "kind": "annotation", "device_key": key,
            "server_id": server_id, "cfi": cfi, "pos0": pos0, "pos1": pos1,
            "datetime": datetime_value, "drawer": drawer, "color": color, "text": text,
            "note": note, "chapter": stored_chapter, "title": None, "deleted": 0,
        }
        sig = self._annotation_sig(rec)
        rec["acked_sig"] = sig   # el dispositivo ya tiene este cambio: es su subida
        rec["pending_sig"] = None
        self.store.save_link(rec)

    def _annotation_pull(self, book_id: int, epub: EpubBook) -> dict:
        server = self._client_call(self.client.list_annotations, book_id)
        links = self.store.links(book_id, "annotation")
        by_server = {int(l["server_id"]): l for l in links
                     if l.get("server_id") is not None and (l.get("deleted") or 0) != 2}
        alive = set()
        adds, edits, deletes = [], [], []

        for ann in server:
            if not isinstance(ann, dict):
                continue
            sid = ann.get("id")
            cfi = ann.get("cfi")
            if sid is None or not cfi:
                continue
            sid = int(sid)
            alive.add(sid)
            fields = self._annotation_fields_from_server(ann)
            link = by_server.get(sid)
            if link:
                rec = dict(link)
                rec.update(fields)
                rec["server_id"] = sid
                rec["cfi"] = cfi
                rec["deleted"] = 0
            else:
                try:
                    pos0, pos1 = cfi_to_xpointers(epub, cfi)
                except EpubError:
                    continue
                datetime_value = self._datetime_from_grimmory(ann.get("createdAt"))
                rec = {
                    "book_id": book_id, "kind": "annotation",
                    "device_key": self._note_key(datetime_value, pos0),
                    "server_id": sid, "cfi": cfi, "pos0": pos0, "pos1": pos1,
                    "datetime": datetime_value, **fields, "title": None,
                    "deleted": 0, "acked_sig": None, "pending_sig": None,
                }
            sig = self._annotation_sig(rec)
            old_acked = link.get("acked_sig") if link else None
            if link is None:
                rec["pending_sig"] = sig
                self.store.save_link(rec)
                adds.append(self._annotation_entry(rec))
                continue
            if old_acked == sig:
                if (link.get("deleted") or 0) == 1:
                    self.store.save_link(rec)
                continue
            if old_acked is None:
                adds.append(self._annotation_entry(rec))
            else:
                edits.append(self._annotation_entry(rec))
            rec["acked_sig"] = old_acked
            rec["pending_sig"] = sig
            self.store.save_link(rec)

        for link in self.store.links(book_id, "annotation"):
            deleted = link.get("deleted") or 0
            if deleted == 2:
                continue
            sid = link.get("server_id")
            if sid is not None and int(sid) in alive:
                continue
            if link.get("acked_sig") is None:
                # Nunca se confirmó en el dispositivo: no hay nada que borrar allí.
                self.store.delete_link(book_id, "annotation", link["device_key"])
                continue
            deletes.append({
                "serverId": int(sid) if sid is not None else None,
                "datetime": link.get("datetime"),
                "text": link.get("text"),
                "pos0": link.get("pos0"),
                "pos1": link.get("pos1"),
            })
            if sid is not None:
                link["deleted"] = 1
                link["pending_sig"] = None
                self.store.save_link(link)
            else:
                self.store.delete_link(book_id, "annotation", link["device_key"])

        return {"add": adds, "edit": edits, "delete": deletes}

    def annotations_ack(self, payload: dict) -> dict:
        for entry in payload.get("books") or []:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                continue
            info = self.store.lookup_hashes([digest.lower()]).get(digest.lower())
            if not info:
                continue
            book_id = info["book_id"]
            for item in entry.get("applied") or []:
                if not isinstance(item, dict) or item.get("serverId") is None:
                    continue
                link = self.store.get_link_by_server(book_id, "annotation", int(item["serverId"]))
                if not link or (link.get("deleted") or 0) == 2:
                    continue
                if item.get("status") != "applied" or item.get("verified") is not True:
                    # Un sidecar cerrado aplica sin verificar: se reenvía al abrir.
                    continue
                new_link = dict(link)
                pos0 = item.get("pos0")
                pos1 = item.get("pos1")
                if isinstance(pos0, str) and pos0.strip():
                    new_link["pos0"] = pos0.strip()
                    new_link["pos1"] = (pos1.strip() if isinstance(pos1, str) and pos1.strip()
                                        else new_link["pos0"])
                new_link["device_key"] = self._note_key(new_link["datetime"], new_link["pos0"])
                new_link["acked_sig"] = self._annotation_sig(new_link)
                new_link["pending_sig"] = None
                new_link["deleted"] = 0
                old_key = link["device_key"]
                if new_link["device_key"] != old_key:
                    self.store.delete_link(book_id, "annotation", old_key)
                self.store.save_link(new_link)
            for item in entry.get("deleted") or []:
                if not isinstance(item, dict) or item.get("serverId") is None:
                    continue
                link = self.store.get_link_by_server(book_id, "annotation", int(item["serverId"]))
                if link and item.get("status") == "applied":
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)
        return {"ok": True}

    # --------------------------------------------------- pendientes (barrido)
    def _annotation_has_pending(self, book_id: int) -> bool:
        active_by_server = {}
        for link in self.store.links(book_id, "annotation"):
            deleted = link.get("deleted") or 0
            if deleted == 2:
                continue
            if deleted == 1 or link.get("acked_sig") is None:
                return True
            if link.get("server_id") is not None:
                active_by_server[int(link["server_id"])] = link
        server = self.client.list_annotations(book_id)
        alive = set()
        for ann in server:
            if not isinstance(ann, dict) or ann.get("id") is None:
                continue
            sid = int(ann["id"])
            alive.add(sid)
            link = active_by_server.get(sid)
            if link is None:
                return True
            rec = dict(link)
            rec.update(self._annotation_fields_from_server(ann))
            if self._annotation_sig(rec) != link.get("acked_sig"):
                return True
        return any(sid not in alive for sid in active_by_server)

    def _bookmark_has_pending(self, book_id: int) -> bool:
        active_by_server = {}
        for link in self.store.links(book_id, "bookmark"):
            deleted = link.get("deleted") or 0
            if deleted == 2:
                continue
            if deleted == 1 or link.get("acked_sig") is None:
                return True
            if link.get("server_id") is not None:
                active_by_server[int(link["server_id"])] = link
        server = self.client.list_bookmarks(book_id)
        alive = set()
        for bm in server:
            if not isinstance(bm, dict) or bm.get("id") is None:
                continue
            sid = int(bm["id"])
            alive.add(sid)
            link = active_by_server.get(sid)
            if link is None:
                return True
            rec = dict(link)
            rec["title"] = str(bm.get("title") or "")[:self.MAX_BOOKMARK_TITLE]
            if self._bookmark_sig(rec) != link.get("acked_sig"):
                return True
        return any(sid not in alive for sid in active_by_server)

    def annotations_pending(self, payload: dict) -> dict:
        hashes = []
        for value in payload.get("hashes") or []:
            if _is_hash(value):
                low = value.lower()
                if low not in hashes:
                    hashes.append(low)
        if not hashes:
            return {"pending": []}
        self.ensure_index()
        found = self.store.lookup_hashes(hashes)
        pending = []
        for digest in hashes:
            info = found.get(digest)
            if not info:
                continue
            if str(info.get("book_type") or "EPUB").upper() != "EPUB":
                continue
            try:
                if self._annotation_has_pending(info["book_id"]) \
                        or self._bookmark_has_pending(info["book_id"]):
                    pending.append(digest)
            except NotLinkedError:
                raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
            except GrimmoryError as err:
                if err.status in (401, 403):
                    raise BridgeError(502, err.message, err.data)
                continue
        return {"pending": pending}

    # -------------------------------------------------------- marcadores
    def bookmarks_exchange(self, payload: dict) -> dict:
        books = payload.get("books")
        if not isinstance(books, list):
            raise BridgeError(400, "books debe ser una lista")
        results, unmatched, incompatible = [], [], []
        for entry in books:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                unmatched.append(digest)
                continue
            digest = digest.lower()
            info = self._lookup_book(digest)
            if not info:
                unmatched.append(digest)
                continue
            epub = self._epub_for_note(info)
            if epub is None:
                incompatible.append(digest)
                continue
            try:
                results.append(self._bookmark_book(digest, info["book_id"], epub, entry))
            except EpubError:
                incompatible.append(digest)
        return {"results": results, "unmatched": unmatched, "positionIncompatible": incompatible}

    @classmethod
    def _bookmark_title(cls, change: dict) -> str:
        note = str(change.get("note") or "").strip()
        chapter = str(change.get("chapter") or "").strip()
        title = note or chapter
        if not title:
            pageno = change.get("pageno")
            if isinstance(pageno, (int, float)) and not isinstance(pageno, bool):
                title = f"page {int(pageno)}"
            else:
                title = "bookmark"
        return title[:cls.MAX_BOOKMARK_TITLE]

    def _bookmark_book(self, digest: str, book_id: int, epub: EpubBook, entry: dict) -> dict:
        for change in entry.get("changes") or []:
            if isinstance(change, dict):
                self._apply_bookmark_upload(book_id, epub, change)
        keys = entry.get("keys") if isinstance(entry.get("keys"), list) else []
        keys_complete = entry.get("keysComplete") is True
        sidecar_state = entry.get("sidecarState")
        if keys_complete and sidecar_state != "new":
            key_set = {str(k.get("k")) for k in keys if isinstance(k, dict) and k.get("k")}
            for link in self.store.links(book_id, "bookmark"):
                deleted = link.get("deleted") or 0
                if deleted == 2 or link["device_key"] in key_set:
                    continue
                if deleted == 1:
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)
                elif link.get("acked_sig") is not None:
                    if link.get("server_id"):
                        self._client_call(self.client.delete_bookmark, int(link["server_id"]))
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)
        to_apply = self._bookmark_pull(book_id, epub)
        return {"hash": digest, "toApply": to_apply, "more": False}

    def _apply_bookmark_upload(self, book_id: int, epub: EpubBook, change: dict) -> None:
        datetime_value = str(change.get("datetime") or "").strip()
        pos = str(change.get("pos") or "").strip()
        if not datetime_value or not pos:
            return
        key = self._note_key(datetime_value, pos)
        link = self.store.get_link(book_id, "bookmark", key)
        if link and (link.get("deleted") or 0) == 2:
            return
        try:
            cfi = xpointer_to_cfi(epub, pos)
        except EpubError:
            return
        title = self._bookmark_title(change)
        active = link if link and (link.get("deleted") or 0) == 0 and link.get("server_id") else None
        server_id = int(active["server_id"]) if active else None
        if server_id:
            if active.get("pos0") == pos:
                if (active.get("title") or "") != title:
                    try:
                        updated = self.client.update_bookmark(server_id, {"title": title})
                    except NotLinkedError:
                        raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
                    except GrimmoryError as err:
                        if err.status == 404:
                            server_id = None
                        elif err.status == 409:
                            raise BridgeError(502, err.message, err.data)
                        else:
                            raise BridgeError(502, err.message, err.data)
                    if server_id is not None and isinstance(updated, dict) and updated:
                        title = str(updated.get("title") or title)[:self.MAX_BOOKMARK_TITLE]
            else:
                self._client_call(self.client.delete_bookmark, server_id)
                server_id = None
        if not server_id:
            body = {"bookId": book_id, "cfi": cfi, "title": title}
            try:
                created = self.client.create_bookmark(body)
            except NotLinkedError:
                raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
            except GrimmoryError as err:
                if err.status != 409:
                    raise BridgeError(502, err.message, err.data)
                listing = self._client_call(self.client.list_bookmarks, book_id)
                existing = next((b for b in listing
                                 if isinstance(b, dict) and b.get("cfi") == cfi), None)
                if not existing or existing.get("id") is None:
                    raise BridgeError(502, err.message, err.data)
                old_sid = int(existing["id"])
                old_link = self.store.get_link_by_server(book_id, "bookmark", old_sid)
                if old_link:
                    old_link["deleted"] = 2
                    old_link["acked_sig"] = None
                    old_link["pending_sig"] = None
                    self.store.save_link(old_link)
                self._client_call(self.client.delete_bookmark, old_sid)
                created = self._client_call(self.client.create_bookmark, body)
            sid = created.get("id") if isinstance(created, dict) else None
            if sid is None:
                raise BridgeError(502, "Grimmory no devolvió el id del marcador")
            server_id = int(sid)
            if isinstance(created, dict) and created.get("title") is not None:
                title = str(created.get("title"))[:self.MAX_BOOKMARK_TITLE]
        rec = {
            "book_id": book_id, "kind": "bookmark", "device_key": key,
            "server_id": server_id, "cfi": cfi, "pos0": pos, "pos1": pos,
            "datetime": datetime_value, "drawer": None, "color": None, "text": None,
            "note": str(change.get("note"))[:self.MAX_BOOKMARK_TITLE * 2]
                    if change.get("note") is not None else None,
            "chapter": str(change.get("chapter"))[:self.MAX_ANNOTATION_CHAPTER]
                    if change.get("chapter") else None,
            "title": title, "deleted": 0,
        }
        sig = self._bookmark_sig(rec)
        rec["acked_sig"] = sig
        rec["pending_sig"] = None
        self.store.save_link(rec)

    def _bookmark_pull(self, book_id: int, epub: EpubBook) -> dict:
        server = self._client_call(self.client.list_bookmarks, book_id)
        links = self.store.links(book_id, "bookmark")
        by_server = {int(l["server_id"]): l for l in links
                     if l.get("server_id") is not None and (l.get("deleted") or 0) != 2}
        alive = set()
        adds, deletes = [], []

        for bm in server:
            if not isinstance(bm, dict):
                continue
            sid = bm.get("id")
            cfi = bm.get("cfi")
            if sid is None or not cfi:
                continue
            sid = int(sid)
            alive.add(sid)
            title = str(bm.get("title") or "")[:self.MAX_BOOKMARK_TITLE]
            link = by_server.get(sid)
            if link:
                rec = dict(link)
                rec["title"] = title
                rec["cfi"] = cfi
                rec["server_id"] = sid
                rec["deleted"] = 0
            else:
                try:
                    pos, _ = cfi_to_xpointers(epub, cfi)
                except EpubError:
                    continue
                datetime_value = self._datetime_from_grimmory(bm.get("createdAt"))
                rec = {
                    "book_id": book_id, "kind": "bookmark",
                    "device_key": self._note_key(datetime_value, pos),
                    "server_id": sid, "cfi": cfi, "pos0": pos, "pos1": pos,
                    "datetime": datetime_value, "drawer": None, "color": None,
                    "text": None, "note": None, "chapter": None, "title": title,
                    "deleted": 0, "acked_sig": None, "pending_sig": None,
                }
            sig = self._bookmark_sig(rec)
            old_acked = link.get("acked_sig") if link else None
            if link is None:
                rec["pending_sig"] = sig
                self.store.save_link(rec)
                adds.append({"serverId": sid, "pos": rec["pos0"], "title": title})
                continue
            if old_acked == sig:
                if (link.get("deleted") or 0) == 1:
                    self.store.save_link(rec)
                continue
            adds.append({"serverId": sid, "pos": rec["pos0"], "title": title})
            rec["acked_sig"] = old_acked
            rec["pending_sig"] = sig
            self.store.save_link(rec)

        for link in self.store.links(book_id, "bookmark"):
            deleted = link.get("deleted") or 0
            if deleted == 2:
                continue
            sid = link.get("server_id")
            if sid is not None and int(sid) in alive:
                continue
            if link.get("acked_sig") is None:
                self.store.delete_link(book_id, "bookmark", link["device_key"])
                continue
            deletes.append({
                "serverId": int(sid) if sid is not None else None,
                "key": link["device_key"],
                "datetime": link.get("datetime"),
            })
            if sid is not None:
                link["deleted"] = 1
                link["pending_sig"] = None
                self.store.save_link(link)
            else:
                self.store.delete_link(book_id, "bookmark", link["device_key"])
        return {"add": adds, "delete": deletes}

    def bookmarks_ack(self, payload: dict) -> dict:
        for entry in payload.get("books") or []:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("hash")
            if not _is_hash(digest):
                continue
            info = self.store.lookup_hashes([digest.lower()]).get(digest.lower())
            if not info:
                continue
            book_id = info["book_id"]
            for item in entry.get("applied") or []:
                if not isinstance(item, dict) or item.get("serverId") is None:
                    continue
                link = self.store.get_link_by_server(book_id, "bookmark", int(item["serverId"]))
                if not link or (link.get("deleted") or 0) == 2:
                    continue
                if item.get("status") != "applied":
                    continue
                new_link = dict(link)
                pos = item.get("pos")
                if isinstance(pos, str) and pos.strip():
                    new_link["pos0"] = pos.strip()
                    new_link["pos1"] = new_link["pos0"]
                dt = item.get("datetime")
                if isinstance(dt, str) and self.DEVICE_DATETIME_RE.match(dt):
                    new_link["datetime"] = dt
                key = item.get("key")
                if _is_hash(key):
                    new_key = key.lower()
                else:
                    new_key = self._note_key(new_link["datetime"], new_link["pos0"])
                new_link["device_key"] = new_key
                new_link["acked_sig"] = self._bookmark_sig(new_link)
                new_link["pending_sig"] = None
                new_link["deleted"] = 0
                old_key = link["device_key"]
                if new_key != old_key:
                    self.store.delete_link(book_id, "bookmark", old_key)
                self.store.save_link(new_link)
            for item in entry.get("deleted") or []:
                if not isinstance(item, dict) or item.get("serverId") is None:
                    continue
                link = self.store.get_link_by_server(book_id, "bookmark", int(item["serverId"]))
                if link and item.get("status") == "applied":
                    link["deleted"] = 2
                    link["acked_sig"] = None
                    link["pending_sig"] = None
                    self.store.save_link(link)
        return {"ok": True}
