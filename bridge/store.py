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
"""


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
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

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
            self._db.commit()

    # ------------------------------------------------------------ hash index
    def replace_hash_index(self, entries, library_version: str, now: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM hash_index")
            self._db.executemany(
                "INSERT INTO hash_index(hash, book_id, book_file_id, file_name, indexed_at) "
                "VALUES(?, ?, ?, ?, ?)",
                [(h.lower(), book_id, file_id, name, now) for h, book_id, file_id, name in entries],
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
                f"SELECT hash, book_id, book_file_id, file_name FROM hash_index WHERE hash IN ({marks})",
                hashes,
            ).fetchall()
        return {
            r["hash"]: {
                "book_id": r["book_id"],
                "book_file_id": r["book_file_id"],
                "file_name": r["file_name"],
            }
            for r in rows
        }

    def index_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM hash_index").fetchone()[0]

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
