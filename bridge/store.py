"""Registro propio del puente (SQLite): cuenta enlazada, índice hash y estado conocido."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    grimmory_url TEXT NOT NULL,
    username TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    koreader_username TEXT NOT NULL,
    koreader_password_md5 TEXT NOT NULL,
    linked_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS hash_index (
    hash TEXT PRIMARY KEY,
    book_id INTEGER NOT NULL,
    book_file_id INTEGER NOT NULL,
    file_name TEXT,
    file_path TEXT,
    book_type TEXT,
    indexed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS book_state (
    book_id INTEGER PRIMARY KEY,
    status TEXT,
    status_set INTEGER NOT NULL DEFAULT 0,
    status_updated_at TEXT,
    rating INTEGER,
    rating_set INTEGER NOT NULL DEFAULT 0,
    rating_updated_at TEXT,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stats_event (
    book_id INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    start_time INTEGER NOT NULL,
    page INTEGER NOT NULL,
    total_pages INTEGER NOT NULL,
    duration_seconds INTEGER NOT NULL,
    session_id INTEGER,
    PRIMARY KEY (book_id, device_id, start_time, page, total_pages)
);
CREATE TABLE IF NOT EXISTS stats_session (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    start_time INTEGER NOT NULL,
    end_time INTEGER NOT NULL,
    duration_seconds INTEGER NOT NULL,
    start_progress REAL,
    end_progress REAL,
    progress_delta REAL,
    start_location TEXT,
    end_location TEXT,
    posted INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_attempt_at INTEGER
);
CREATE TABLE IF NOT EXISTS note_link (
    book_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    device_key TEXT NOT NULL,
    server_id INTEGER,
    cfi TEXT,
    pos0 TEXT,
    pos1 TEXT,
    datetime TEXT,
    drawer TEXT,
    color TEXT,
    text TEXT,
    note TEXT,
    chapter TEXT,
    title TEXT,
    acked_sig TEXT,
    pending_sig TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (book_id, kind, device_key)
);
"""

STATS_EVENT_KEY = "book_id = ? AND device_id = ? AND start_time = ? AND page = ? AND total_pages = ?"


def _keystream(secret: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(secret, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str, secret: str) -> str:
    """Cifra un secreto (XOR con flujo HMAC-SHA256 + etiqueta HMAC)."""
    key = secret.encode("utf-8")
    raw = plaintext.encode("utf-8")
    nonce = os.urandom(16)
    stream = _keystream(key, nonce, len(raw))
    ct = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(key, b"mac" + nonce + ct, hashlib.sha256).digest()
    return base64.b64encode(nonce + tag + ct).decode("ascii")


def decrypt_secret(token: str, secret: str) -> str:
    key = secret.encode("utf-8")
    blob = base64.b64decode(token.encode("ascii"))
    if len(blob) < 16 + 32:
        raise ValueError("secreto cifrado inválido")
    nonce, tag, ct = blob[:16], blob[16:48], blob[48:]
    expected = hmac.new(key, b"mac" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("secreto cifrado alterado o BRIDGE_SECRET incorrecto")
    stream = _keystream(key, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")


class Store:
    """Acceso al registro SQLite del puente (seguro entre hilos)."""

    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        with self._lock:
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            columns = {row["name"] for row in self._db.execute("PRAGMA table_info(hash_index)")}
            if "file_path" not in columns:
                self._db.execute("ALTER TABLE hash_index ADD COLUMN file_path TEXT")
            if "book_type" not in columns:
                self._db.execute("ALTER TABLE hash_index ADD COLUMN book_type TEXT")
            session_columns = {row["name"] for row in self._db.execute("PRAGMA table_info(stats_session)")}
            if "attempts" not in session_columns:
                self._db.execute("ALTER TABLE stats_session ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if "next_attempt_at" not in session_columns:
                self._db.execute("ALTER TABLE stats_session ADD COLUMN next_attempt_at INTEGER NOT NULL DEFAULT 0")
            if "last_error" not in session_columns:
                self._db.execute("ALTER TABLE stats_session ADD COLUMN last_error TEXT")
            if "last_attempt_at" not in session_columns:
                self._db.execute("ALTER TABLE stats_session ADD COLUMN last_attempt_at INTEGER")
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS idx_stats_session_due "
                "ON stats_session(posted, next_attempt_at)"
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self._db.close()

    def ping(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            row = self._db.execute("SELECT 1 AS ok").fetchone()
        return bool(row and row["ok"] == 1)

    def backup_to(self, dest_path: str) -> None:
        """Copia consistente en caliente con la API de backup de SQLite (verifica integridad)."""
        absolute = os.path.abspath(dest_path)
        os.makedirs(os.path.dirname(absolute), exist_ok=True)
        tmp = absolute + ".tmp"
        for leftover in (tmp, tmp + "-journal", tmp + "-wal", tmp + "-shm"):
            try:
                os.remove(leftover)
            except OSError:
                pass
        dest = sqlite3.connect(tmp)
        try:
            with self._lock:
                self._db.backup(dest)
            try:
                dest.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.Error:
                pass
            check = dest.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise RuntimeError("la copia de seguridad no pasó integrity_check")
        except Exception:
            dest.close()
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        dest.close()
        os.replace(tmp, absolute)
        try:
            os.chmod(absolute, 0o600)
        except OSError:
            pass

    def pending_stats_sessions(self, limit: int | None = None):
        sql = "SELECT * FROM stats_session WHERE posted = 0 ORDER BY start_time, id"
        params = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (max(1, int(limit)),)
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def pending_stats_count(self) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) AS n FROM stats_session WHERE posted = 0"
            ).fetchone()
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._db.commit()

    def delete_meta(self, key: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM meta WHERE key = ?", (key,))
            self._db.commit()

    # --------------------------------------------------------------- account
    def get_account(self):
        with self._lock:
            row = self._db.execute("SELECT * FROM account WHERE id = 1").fetchone()
        return dict(row) if row else None

    def save_account(self, grimmory_url, username, refresh_token, secret,
                     koreader_username, koreader_password_md5) -> None:
        encrypted = encrypt_secret(refresh_token, secret)
        with self._lock:
            self._db.execute(
                "INSERT INTO account(id, grimmory_url, username, refresh_token, koreader_username, "
                "koreader_password_md5, linked_at) VALUES(1, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET grimmory_url = excluded.grimmory_url, "
                "username = excluded.username, refresh_token = excluded.refresh_token, "
                "koreader_username = excluded.koreader_username, "
                "koreader_password_md5 = excluded.koreader_password_md5, "
                "linked_at = excluded.linked_at",
                (grimmory_url, username, encrypted, koreader_username,
                 koreader_password_md5.lower(), int(time.time())),
            )
            self._db.commit()

    def get_refresh_token(self, secret: str) -> str:
        account = self.get_account()
        if not account:
            raise KeyError("no hay cuenta enlazada")
        return decrypt_secret(account["refresh_token"], secret)

    def update_refresh_token(self, refresh_token: str, secret: str) -> None:
        encrypted = encrypt_secret(refresh_token, secret)
        with self._lock:
            self._db.execute("UPDATE account SET refresh_token = ? WHERE id = 1", (encrypted,))
            self._db.commit()

    def update_koreader_credentials(self, username: str, password_md5: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE account SET koreader_username = ?, koreader_password_md5 = ? WHERE id = 1",
                (username, password_md5.lower()),
            )
            self._db.commit()

    def clear_account(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM account")
            self._db.execute("DELETE FROM book_state")
            self._db.execute("DELETE FROM hash_index")
            self._db.execute("DELETE FROM meta")
            self._db.execute("DELETE FROM note_link")
            self._db.execute("DELETE FROM stats_event")
            self._db.execute("DELETE FROM stats_session")
            self._db.commit()

    # ------------------------------------------------------------ hash index
    def replace_hash_index(self, entries, library_version: str, now: int) -> None:
        rows = []
        for entry in entries:
            h, book_id, file_id, name, path = entry[:5]
            book_type = entry[5] if len(entry) > 5 else None
            rows.append((h.lower(), book_id, file_id, name, path or "",
                         str(book_type).upper() if book_type else None, now))
        with self._lock:
            self._db.execute("DELETE FROM hash_index")
            self._db.executemany(
                "INSERT INTO hash_index(hash, book_id, book_file_id, file_name, file_path, book_type, indexed_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            self._db.execute(
                "INSERT INTO meta(key, value) VALUES('library_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (library_version,),
            )
            self._db.execute(
                "INSERT INTO meta(key, value) VALUES('library_indexed_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(now),),
            )
            self._db.commit()

    def lookup_hashes(self, hashes):
        hashes = [h.lower() for h in hashes]
        if not hashes:
            return {}
        with self._lock:
            marks = ",".join("?" for _ in hashes)
            rows = self._db.execute(
                f"SELECT hash, book_id, book_file_id, file_name, file_path, book_type "
                f"FROM hash_index WHERE hash IN ({marks})",
                hashes,
            ).fetchall()
        return {
            r["hash"]: {
                "book_id": r["book_id"],
                "book_file_id": r["book_file_id"],
                "file_name": r["file_name"],
                "file_path": r["file_path"],
                "book_type": r["book_type"],
            }
            for r in rows
        }

    def index_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM hash_index").fetchone()[0]

    def hash_for_file(self, file_id: int):
        with self._lock:
            row = self._db.execute(
                "SELECT hash, book_id, file_name FROM hash_index WHERE book_file_id = ? LIMIT 1",
                (int(file_id),),
            ).fetchone()
        return dict(row) if row else None

    def hash_for_book(self, book_id: int):
        with self._lock:
            row = self._db.execute(
                "SELECT hash, book_id, book_file_id, file_name FROM hash_index "
                "WHERE book_id = ? ORDER BY book_file_id LIMIT 1",
                (int(book_id),),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------ book state
    def get_book_state(self, book_id: int):
        with self._lock:
            row = self._db.execute("SELECT * FROM book_state WHERE book_id = ?", (book_id,)).fetchone()
        return dict(row) if row else None

    def upsert_book_state(self, rec: dict) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO book_state(book_id, status, status_set, status_updated_at, rating, "
                "rating_set, rating_updated_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(book_id) DO UPDATE SET status = excluded.status, "
                "status_set = excluded.status_set, status_updated_at = excluded.status_updated_at, "
                "rating = excluded.rating, rating_set = excluded.rating_set, "
                "rating_updated_at = excluded.rating_updated_at, updated_at = excluded.updated_at",
                (
                    rec["book_id"], rec.get("status"), int(bool(rec.get("status_set"))),
                    rec.get("status_updated_at"), rec.get("rating"),
                    int(bool(rec.get("rating_set"))), rec.get("rating_updated_at"),
                    int(time.time()),
                ),
            )
            self._db.commit()

    def clear_book_states(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM book_state")
            self._db.commit()

    # --------------------------------------------------------------- stats
    @staticmethod
    def _event_params(book_id, device_id, ev):
        return (book_id, device_id, ev["start_time"], ev["page"], ev["total_pages"])

    def record_stats_events(self, book_id: int, device_id: str, events):
        """Guarda los eventos nuevos (idempotente) y devuelve solo los insertados."""
        inserted = []
        with self._lock:
            for ev in events:
                exists = self._db.execute(
                    f"SELECT 1 FROM stats_event WHERE {STATS_EVENT_KEY}",
                    self._event_params(book_id, device_id, ev),
                ).fetchone()
                if exists:
                    continue
                self._db.execute(
                    "INSERT INTO stats_event(book_id, device_id, start_time, page, total_pages, "
                    "duration_seconds, session_id) VALUES(?, ?, ?, ?, ?, ?, NULL)",
                    self._event_params(book_id, device_id, ev) + (ev["duration_seconds"],),
                )
                inserted.append(ev)
            self._db.commit()
        return inserted

    def unassigned_stats_events(self, book_id: int, device_id: str):
        with self._lock:
            rows = self._db.execute(
                "SELECT start_time, page, total_pages, duration_seconds FROM stats_event "
                "WHERE book_id = ? AND device_id = ? AND session_id IS NULL "
                "ORDER BY start_time, page",
                (book_id, device_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def assign_stats_events(self, book_id: int, device_id: str, events, session_id: int) -> None:
        with self._lock:
            for ev in events:
                self._db.execute(
                    f"UPDATE stats_event SET session_id = ? WHERE {STATS_EVENT_KEY}",
                    (session_id,) + self._event_params(book_id, device_id, ev),
                )
            self._db.commit()

    def create_stats_session(self, book_id: int, device_id: str, events, fields: dict):
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO stats_session(book_id, device_id, start_time, end_time, duration_seconds, "
                "start_progress, end_progress, progress_delta, start_location, end_location, posted, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    book_id, device_id, fields["start_time"], fields["end_time"],
                    fields["duration_seconds"], fields.get("start_progress"),
                    fields.get("end_progress"), fields.get("progress_delta"),
                    fields.get("start_location"), fields.get("end_location"), int(time.time()),
                ),
            )
            session_id = cur.lastrowid
            for ev in events:
                self._db.execute(
                    f"UPDATE stats_event SET session_id = ? WHERE {STATS_EVENT_KEY}",
                    (session_id,) + self._event_params(book_id, device_id, ev),
                )
            self._db.commit()
        return session_id

    def discard_stats_events(self, book_id: int, device_id: str, events) -> None:
        self.assign_stats_events(book_id, device_id, events, -1)

    def unposted_stats_sessions(self, book_id: int):
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM stats_session WHERE book_id = ? AND posted = 0 ORDER BY start_time, id",
                (book_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def due_stats_sessions(self, now: int, limit: int | None = None, book_id: int | None = None):
        sql = ("SELECT * FROM stats_session WHERE posted = 0 AND next_attempt_at <= ? "
               + ("AND book_id = ? " if book_id is not None else "")
               + "ORDER BY start_time, id")
        params = [int(now)]
        if book_id is not None:
            params.append(int(book_id))
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(1, int(limit)))
        with self._lock:
            rows = self._db.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def mark_stats_session_posted(self, session_id: int) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE stats_session SET posted = 1, last_error = NULL, last_attempt_at = ? WHERE id = ?",
                (int(time.time()), session_id),
            )
            self._db.commit()

    def record_stats_session_failure(self, session_id: int, error: str, next_attempt_at: int,
                                     dead: bool = False, now: int | None = None) -> None:
        with self._lock:
            if dead:
                self._db.execute(
                    "UPDATE stats_session SET posted = 2, attempts = attempts + 1, "
                    "last_error = ?, last_attempt_at = ? WHERE id = ?",
                    (str(error)[:500], int(now or time.time()), session_id),
                )
            else:
                self._db.execute(
                    "UPDATE stats_session SET attempts = attempts + 1, next_attempt_at = ?, "
                    "last_error = ?, last_attempt_at = ? WHERE id = ?",
                    (int(next_attempt_at), str(error)[:500], int(now or time.time()), session_id),
                )
            self._db.commit()

    def stats_queue_counts(self) -> dict:
        now = int(time.time())
        with self._lock:
            row = self._db.execute(
                "SELECT "
                "SUM(CASE WHEN posted = 0 THEN 1 ELSE 0 END) AS pending, "
                "SUM(CASE WHEN posted = 0 AND next_attempt_at <= ? THEN 1 ELSE 0 END) AS due, "
                "SUM(CASE WHEN posted = 2 THEN 1 ELSE 0 END) AS dead, "
                "MIN(CASE WHEN posted = 0 THEN start_time END) AS oldest_pending "
                "FROM stats_session",
                (now,),
            ).fetchone()
        return {
            "pending": int(row["pending"] or 0) if row else 0,
            "due": int(row["due"] or 0) if row else 0,
            "dead": int(row["dead"] or 0) if row else 0,
            "oldest_pending": int(row["oldest_pending"]) if row and row["oldest_pending"] is not None else None,
        }

    def book_type_for_book(self, book_id: int):
        with self._lock:
            row = self._db.execute(
                "SELECT book_type FROM hash_index WHERE book_id = ? AND book_type IS NOT NULL LIMIT 1",
                (int(book_id),),
            ).fetchone()
        return str(row["book_type"]).upper() if row and row["book_type"] else None

    # ---------------------------------------------- anotaciones/marcadores
    LINK_COLUMNS = (
        "book_id", "kind", "device_key", "server_id", "cfi", "pos0", "pos1", "datetime",
        "drawer", "color", "text", "note", "chapter", "title", "acked_sig", "pending_sig",
        "deleted", "updated_at",
    )

    def get_link(self, book_id: int, kind: str, device_key: str):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM note_link WHERE book_id = ? AND kind = ? AND device_key = ?",
                (book_id, kind, device_key)).fetchone()
        return dict(row) if row else None

    def get_link_by_server(self, book_id: int, kind: str, server_id: int):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM note_link WHERE book_id = ? AND kind = ? AND server_id = ?",
                (book_id, kind, int(server_id))).fetchone()
        return dict(row) if row else None

    def links(self, book_id: int, kind: str):
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM note_link WHERE book_id = ? AND kind = ? ORDER BY updated_at, device_key",
                (book_id, kind)).fetchall()
        return [dict(r) for r in rows]

    def save_link(self, rec: dict) -> None:
        rec = dict(rec)
        rec["updated_at"] = int(time.time())
        rec.setdefault("deleted", 0)
        cols = self.LINK_COLUMNS
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("book_id", "kind", "device_key"))
        with self._lock:
            self._db.execute(
                f"INSERT INTO note_link({','.join(cols)}) VALUES({placeholders}) "
                f"ON CONFLICT(book_id, kind, device_key) DO UPDATE SET {updates}",
                tuple(rec.get(c) for c in cols),
            )
            self._db.commit()

    def delete_link(self, book_id: int, kind: str, device_key: str) -> None:
        with self._lock:
            self._db.execute(
                "DELETE FROM note_link WHERE book_id = ? AND kind = ? AND device_key = ?",
                (book_id, kind, device_key))
            self._db.commit()
