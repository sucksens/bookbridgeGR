"""Reglas y operaciones del puente bookbridgeGR (sin HTTP)."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import time
import zipfile
from datetime import datetime, timezone

from .config import SERVER_VERSION, read_plugin_version
from .grimmory import GrimmoryClient, GrimmoryError, NotLinkedError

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

# Capacidades que el puente anuncia ya (F2). Las demás llegarán en F3/F4/F5.
CAPABILITIES = ["bookStateEditTimes"]


class BridgeError(Exception):
    def __init__(self, status: int, message: str, data=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data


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

    # --------------------------------------------------------------- cuenta
    def status(self) -> dict:
        account = self.store.get_account()
        if not account:
            return {"linked": False, "default_grimmory_url": self.config.grimmory_base_url}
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
        return result

    def unlink(self) -> None:
        self.client.unlink()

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
        try:
            books = self.client.list_all_books()
            entries = []
            for book in books:
                book_id = book.get("id")
                primary = book.get("primaryFile") or {}
                file_id = primary.get("id")
                if book_id is None or file_id is None:
                    continue
                digest = self.client.partial_md5_content(book_id)
                entries.append((digest, int(book_id), int(file_id), primary.get("fileName") or ""))
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            raise BridgeError(502, err.message, err.data)
        payload = "\n".join(sorted(f"{h}|{bid}|{fid}" for h, bid, fid, _ in entries))
        version = "lv-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        self.store.replace_hash_index(entries, version, int(time.time()))
        return version

    def ensure_index(self, force: bool = False) -> str:
        version = self.store.get_meta("library_version")
        if not force and version and self._index_age() <= self.config.index_ttl_seconds:
            return version
        return self.rebuild_index()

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
                    "positionCompatible": True,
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
                continue
            if status == 404:
                unmatched.append(document.lower())
                continue
            if status in (401, 403):
                raise BridgeError(502, "Grimmory rechazó las credenciales KOReader del puente", data)
            raise BridgeError(502, self._native_error(data, f"Grimmory respondió {status}"), data)
        return {"unmatched": unmatched}

    def record_sweep(self, payload: dict) -> dict:
        try:
            version = self.ensure_index()
        except BridgeError:
            version = self.store.get_meta("library_version")
        self.store.set_meta("last_sweep", json.dumps(payload or {}, ensure_ascii=False))
        return {"libraryVersion": version} if version else {}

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

    def _apply_status(self, book_id: int, rec: dict, incoming: str, date_in: str) -> None:
        server_set = bool(rec.get("status_set")) and rec.get("status") is not None
        server = rec.get("status") if server_set else None
        if incoming == server:
            return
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
            return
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

    def _apply_rating(self, book_id: int, rec: dict, incoming, date_in: str) -> None:
        server_set = bool(rec.get("rating_set")) and rec.get("rating") is not None
        server = rec.get("rating") if server_set else None
        if incoming == server:
            return
        if not server_set:
            wins = True
        else:
            server_date = rec.get("rating_updated_at") or ""
            wins = date_in > server_date
        if not wins:
            return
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

    def book_states(self, payload: dict) -> dict:
        books = payload.get("books")
        if not isinstance(books, list):
            raise BridgeError(400, "books debe ser una lista")
        results, unmatched = [], []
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
                self._apply_status(book_id, rec, incoming_status, date_in)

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
                    self._apply_rating(book_id, rec, incoming_rating, date_in)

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

        return {"results": results, "unmatched": unmatched}
