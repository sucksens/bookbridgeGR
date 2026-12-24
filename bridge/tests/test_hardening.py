"""Pruebas de endurecimiento F6: reintentos, cola durable, caché, backups y servidor."""
from __future__ import annotations

import http.client
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from bridge.backup import (
    backup_database, list_backups, restore_database, verify_database,
)
from bridge.grimmory import GrimmoryError
from bridge.maintenance import MaintenanceWorker
from bridge.server import BridgeServer
from bridge.store import Store
from bridge.tests.test_catalog import CatalogTestBase


class RetryTests(CatalogTestBase):
    def setUp(self):
        super().setUp()
        self.sleeps = []
        self.service.client._sleep = self.sleeps.append
        self.config.upstream_retries = 2
        self.config.upstream_backoff_seconds = 0.01
        self.config.upstream_backoff_max_seconds = 0.05

    def test_get_retries_5xx_and_429_with_backoff(self):
        self.state.add_failure("GET", "/api/v1/books/page", status=503, times=1)
        status, data, _ = self.service.client.request("GET", "/api/v1/books/page?size=1")
        self.assertEqual(status, 200)
        self.assertEqual(len(self.sleeps), 1)

        self.sleeps.clear()
        self.config.upstream_backoff_max_seconds = 2.0
        self.state.add_failure("GET", "/api/v1/books/page", status=429, times=2,
                               headers={"Retry-After": "1"})
        self.state.requests_full.clear()
        status, _, _ = self.service.client.request("GET", "/api/v1/books/page?size=1")
        self.assertEqual(status, 200)
        self.assertEqual(len(self.sleeps), 2)
        self.assertTrue(all(delay >= 1.0 for delay in self.sleeps))
        calls = [r for r in self.state.requests_full if r[1].startswith("/api/v1/books/page")]
        self.assertEqual(len(calls), 3)

    def test_retries_stop_after_limit_and_post_is_not_retried(self):
        self.state.add_failure("GET", "/api/v1/books/page", status=503, times=5)
        self.state.requests_full.clear()
        status, _, _ = self.service.client.request("GET", "/api/v1/books/page?size=1")
        self.assertEqual(status, 503)
        calls = [r for r in self.state.requests_full if r[1].startswith("/api/v1/books/page")]
        self.assertEqual(len(calls), 3, "1 intento + 2 reintentos")

        self.state.add_failure("POST", "/api/v1/reading-sessions", status=503, times=2)
        self.state.requests_full.clear()
        with self.assertRaises(GrimmoryError) as ctx:
            self.service.client.create_reading_session({"bookId": 1, "bookType": "EPUB"})
        self.assertEqual(ctx.exception.status, 503)
        calls = [r for r in self.state.requests_full if r[0] == "POST"]
        self.assertEqual(len(calls), 1, "un POST que crea recurso no se reintenta")

    def test_put_is_retried(self):
        self.state.add_failure("PUT", "/api/v1/books/personal-rating", status=503, times=1)
        out = self.service.catalog_set_rating(1, {"rating": 4})
        self.assertEqual(out, {"rating": 4})
        self.assertEqual(self.state.find_book(1)["personalRating"], 4)

    def test_refresh_transient_error_is_not_reported_as_relink(self):
        self.service.client._access_token = None
        self.service.client._access_expires_at = 0
        self.state.add_failure("POST", "/api/v1/auth/refresh", status=503, times=1)
        with self.assertRaises(GrimmoryError) as ctx:
            self.service.client.request("GET", "/api/v1/books/1")
        self.assertEqual(ctx.exception.status, 503)
        self.assertNotIn("vuelve a enlazar", ctx.exception.message.lower())

    def test_incomplete_error_body_is_read_partially(self):
        class BadFp:
            def read(self, _amt=None):
                raise http.client.IncompleteRead(b'{"message":"error', 924)
            def close(self):
                pass

        err = urllib.error.HTTPError(
            "http://x/api/v1/books/1/content", 500, "Server Error",
            {"Content-Length": "1024"}, BadFp(),
        )
        with mock.patch("bridge.grimmory.urllib.request.urlopen", side_effect=err):
            status, payload, _ = self.service.client._http(
                "GET", "http://x/api/v1/books/1/content", raw=True)
        self.assertEqual(status, 500)
        self.assertEqual(payload, b'{"message":"error')


class SessionQueueTests(CatalogTestBase):
    def setUp(self):
        super().setUp()
        self.sleeps = []
        self.service.client._sleep = self.sleeps.append
        self.config.stats_retry_base_seconds = 15
        self.config.stats_retry_max_seconds = 3600
        self.h1 = self.state.hash_of(1)

    def _events(self, base):
        return [
            {"page": 10, "startTime": base, "durationSeconds": 40, "totalPages": 100},
            {"page": 11, "startTime": base + 45, "durationSeconds": 50, "totalPages": 100},
        ]

    def _body(self, base=1798000000):
        return {"deviceId": "dev-q", "books": [
            {"hash": self.h1, "events": self._events(base)}]}

    def test_page_stats_queues_and_drains_after_outage(self):
        self.state.add_failure("POST", "/api/v1/reading-sessions", status=503, times=1)
        result = self.service.page_stats(self._body())
        self.assertEqual(result["results"][0]["watermark"], 1798000045)
        self.assertEqual(self.state.reading_sessions, [])
        self.assertEqual(self.store.stats_queue_counts()["pending"], 1)
        pending = self.store.pending_stats_sessions()
        self.assertEqual(pending[0]["attempts"], 1)
        self.assertGreater(pending[0]["next_attempt_at"], int(time.time()))

        # Antes del vencimiento no se reintenta.
        early = self.service.drain_pending_sessions(now=pending[0]["next_attempt_at"] - 1)
        self.assertEqual(early["attempted"], 0)
        self.assertEqual(self.store.stats_queue_counts()["pending"], 1)

        recovered = self.service.drain_pending_sessions(now=pending[0]["next_attempt_at"])
        self.assertEqual(recovered["posted"], 1)
        self.assertEqual(recovered["pending"], 0)
        self.assertEqual(len(self.state.reading_sessions), 1)
        self.assertEqual(self.state.reading_sessions[0]["durationSeconds"], 90)

        # Reenviar el mismo lote no duplica nada.
        self.service.page_stats(self._body())
        self.assertEqual(len(self.state.reading_sessions), 1)
        self.assertEqual(self.store.stats_queue_counts()["pending"], 0)

    def test_ambiguous_retry_reconciles_without_duplicate(self):
        self.state.add_failure("POST", "/api/v1/reading-sessions", status=503, times=1)
        self.service.page_stats(self._body())
        pending = self.store.pending_stats_sessions()
        self.assertEqual(len(pending), 1)
        # Simula que el POST anterior sí llegó a Grimmory antes de fallar la respuesta.
        session = pending[0]
        payload = self.service._session_payload(1, "EPUB", session)
        self.state.reading_sessions.append(payload)

        outcome = self.service.drain_pending_sessions(now=session["next_attempt_at"])
        self.assertEqual(outcome["posted"], 1)
        self.assertEqual(outcome["pending"], 0)
        self.assertEqual(len(self.state.reading_sessions), 1, "no debe duplicar la sesión")

    def test_permanent_error_goes_dead(self):
        self.state.add_failure("POST", "/api/v1/reading-sessions", status=400, times=1)
        self.service.page_stats(self._body())
        counts = self.store.stats_queue_counts()
        self.assertEqual(counts["pending"], 0)
        self.assertEqual(counts["dead"], 1)
        self.assertEqual(self.store.pending_stats_sessions(), [])

    def test_worker_drains_and_backs_up(self):
        self.config.stats_retry_base_seconds = 0
        self.config.backup_interval_seconds = 1
        self.config.backup_keep = 2
        self.state.add_failure("POST", "/api/v1/reading-sessions", status=503, times=1)
        self.service.page_stats(self._body())
        session = self.store.pending_stats_sessions()[0]
        worker = MaintenanceWorker(self.service, interval=0.2)
        self.service._worker = worker
        outcome = worker.run_once(now=session["next_attempt_at"])
        self.assertEqual(outcome["sessions"]["posted"], 1)
        self.assertIsNotNone(outcome["backup"])
        backup = outcome["backup"]
        self.assertTrue(os.path.isfile(backup["path"]))
        ok, detail = verify_database(backup["path"])
        self.assertTrue(ok, detail)
        # Segunda ejecución antes del intervalo no crea otra copia.
        second = worker.run_once(now=backup["epoch"] + 0)
        self.assertIsNone(second["backup"])

        # El hilo del worker arranca y se detiene limpiamente.
        worker.start()
        try:
            time.sleep(0.3)
        finally:
            worker.stop()
        self.assertFalse(worker._thread and worker._thread.is_alive())


class BackupTests(CatalogTestBase):
    def test_migrates_old_stats_session_schema(self):
        old_path = os.path.join(self.tmp.name, "vieja.sqlite3")
        conn = sqlite3.connect(old_path)
        try:
            conn.executescript("""
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE stats_session (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, book_id INTEGER NOT NULL,
                    device_id TEXT NOT NULL, start_time INTEGER NOT NULL, end_time INTEGER NOT NULL,
                    duration_seconds INTEGER NOT NULL, start_progress REAL, end_progress REAL,
                    progress_delta REAL, start_location TEXT, end_location TEXT,
                    posted INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL
                );
            """)
            conn.commit()
        finally:
            conn.close()
        migrated = Store(old_path)
        try:
            self.assertEqual(migrated.stats_queue_counts()["pending"], 0)
            with migrated._lock:
                cols = {r["name"] for r in migrated._db.execute("PRAGMA table_info(stats_session)")}
            for name in ("attempts", "next_attempt_at", "last_error", "last_attempt_at"):
                self.assertIn(name, cols)
        finally:
            migrated.close()

    def test_backup_verify_restore_and_rotation(self):
        self.store.set_meta("prueba_backup", "valor-1")
        self.config.backup_interval_seconds = 10
        self.config.backup_keep = 2
        first = self.service.backup_now()
        ok, detail = verify_database(first["path"])
        self.assertTrue(ok, detail)
        self.assertFalse(os.path.exists(first["path"] + "-wal"))
        self.assertFalse(os.path.exists(first["path"] + "-shm"))
        readonly = sqlite3.connect(f"file:{first['path']}?mode=ro", uri=True)
        try:
            row = readonly.execute("SELECT value FROM meta WHERE key = 'prueba_backup'").fetchone()
            self.assertEqual(row[0], "valor-1")
        finally:
            readonly.close()
        self.assertFalse(os.path.exists(first["path"] + "-wal"))
        self.assertFalse(os.path.exists(first["path"] + "-shm"))

        # No toca antes del intervalo y rota conservando las últimas `keep`.
        self.assertIsNone(self.service.backup_if_due(now=first["epoch"] + 5))
        second = self.service.backup_if_due(now=first["epoch"] + 11)
        self.assertIsNotNone(second)
        self.assertNotEqual(first["path"], second["path"])
        third = self.service.backup_if_due(now=second["epoch"] + 11)
        self.assertIsNotNone(third)
        backups = list_backups(self.tmp.name)
        self.assertLessEqual(len(backups), 2)

        # Modifica el registro en vivo y restaura la copia en una ruta nueva.
        self.store.set_meta("prueba_backup", "valor-2")
        target = os.path.join(self.tmp.name, "restaurado", "bridge.sqlite3")
        saved = restore_database(second["path"], target, confirm=True)
        self.assertEqual(saved, "")
        check = Store(target)
        try:
            self.assertEqual(check.get_meta("prueba_backup"), "valor-1")
        finally:
            check.close()

        # Restaurar sobre un registro existente pide confirmación y guarda copia previa.
        with self.assertRaises(RuntimeError):
            restore_database(second["path"], target, confirm=False)
        saved = restore_database(second["path"], target, confirm=True)
        self.assertTrue(os.path.isfile(saved))

        bad = os.path.join(self.tmp.name, "roto.sqlite3")
        with open(bad, "wb") as fh:
            fh.write(b"esto no es sqlite")
        ok, _ = verify_database(bad)
        self.assertFalse(ok)
        with self.assertRaises(RuntimeError):
            restore_database(bad, target, confirm=True)

    def test_backup_database_function_without_service(self):
        source = os.path.join(self.tmp.name, "bridge.sqlite3")
        dest = os.path.join(self.tmp.name, "copias", "manual.sqlite3")
        written = backup_database(source, dest, self.tmp.name)
        self.assertEqual(written, dest)
        self.assertTrue(verify_database(written)[0])


class CacheTests(CatalogTestBase):
    def setUp(self):
        super().setUp()
        self.config.catalog_cache_ttl_seconds = 30.0

    def _count(self, method, prefix):
        return sum(1 for m, path in self.state.requests_full
                   if m == method and path.startswith(prefix))

    def test_repeated_catalog_reads_hit_cache(self):
        self.state.requests_full.clear()
        first = self.service.catalog_books({"size": "10"})
        second = self.service.catalog_books({"size": "10"})
        self.assertEqual(first, second)
        self.assertEqual(self._count("GET", "/api/v1/books/page"), 1)

        before = len(self.state.requests_full)
        device1 = self.service.catalog_device_books({"ids": [1, 2]})
        after_first = len(self.state.requests_full)
        device2 = self.service.catalog_device_books({"ids": [1, 2]})
        self.assertEqual(device1, device2)
        self.assertGreater(after_first, before)
        self.assertEqual(len(self.state.requests_full), after_first,
                         "la segunda pasada de books/device no debe llamar a Grimmory")

    def test_cache_bypass_when_ttl_zero_and_expiry(self):
        self.config.catalog_cache_ttl_seconds = 0.0
        self.state.requests_full.clear()
        self.service.catalog_books({"size": "10"})
        self.service.catalog_books({"size": "10"})
        self.assertEqual(self._count("GET", "/api/v1/books/page"), 2)

        self.config.catalog_cache_ttl_seconds = 0.02
        self.service.catalog.invalidate_all()
        self.state.requests_full.clear()
        self.service.catalog_books({"size": "10"})
        self.service.catalog_books({"size": "10"})
        self.assertEqual(self._count("GET", "/api/v1/books/page"), 1)
        time.sleep(0.04)
        self.service.catalog_books({"size": "10"})
        self.assertEqual(self._count("GET", "/api/v1/books/page"), 2)

    def test_actions_invalidate_catalog_and_reading_cache(self):
        self.service.catalog_books({"size": "10"})
        self.service.catalog_set_read_status(3, {"status": "want_to_read"})
        listed = self.service.catalog_books({"size": "20"})
        by_id = {b["id"]: b for b in listed["items"]}
        self.assertEqual(by_id[3]["readStatus"], "want_to_read")
        collections = self.service.catalog_section("collections", {"size": "20"})
        self.assertTrue(any(c["title"] == "Quiero leer" for c in collections["items"]))

        self.service.catalog_set_rating(1, {"rating": 5})
        self.assertEqual(self.service.catalog_book(1, {})["rating"], 5)

        # book_states y put_progress invalidan; page_stats invalida el snapshot del tablero.
        self.service.catalog_dashboard()
        h1 = self.state.hash_of(1)
        h3 = self.state.hash_of(3)
        self.service.put_progress({"document": h3, "percentage": 0.5, "progress": "x"})
        self.assertEqual(self.service.catalog_book(3, {})["readStatus"], "reading")
        self.state.reading_sessions.clear()
        result = self.service.page_stats({"deviceId": "dev-c", "books": [
            {"hash": h1, "events": [
                {"page": 1, "startTime": 1798000000, "durationSeconds": 120, "totalPages": 100}]}]})
        self.assertIn("results", result)
        self.assertEqual(len(self.state.reading_sessions), 1)

    def test_cache_invalidates_on_index_version_change_and_link(self):
        self.service.catalog_books({"size": "10"})
        old_version = self.store.get_meta("library_version")
        self.state.add_book(7, "Libro nuevo", b"nuevo-contenido-" * 100)
        new_version = self.service.rebuild_index()
        self.assertNotEqual(old_version, new_version)
        listed = self.service.catalog_books({"size": "20"})
        self.assertIn(7, [b["id"] for b in listed["items"]])
        self.service.unlink()
        self.service.link(self.fake.base_url, "admin", "admin-password", "koreader", "koreader-secret")
        listed = self.service.catalog_books({"size": "20"})
        self.assertIn(7, [b["id"] for b in listed["items"]])

    def test_concurrent_cold_loads_single_flight(self):
        self.service.catalog.invalidate_all()
        self.state.requests_full.clear()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _i: len(self.service.catalog_books({"size": "10"})["items"]),
                                    range(4)))
        self.assertEqual(results, [6, 6, 6, 6])
        self.assertEqual(self._count("GET", "/api/v1/books/page"), 1)


class ServerHardeningTests(CatalogTestBase):
    def setUp(self):
        super().setUp()
        self.server = BridgeServer(("127.0.0.1", 0), self.service, self.config)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_healthz_reports_queue_and_backup(self):
        self.service.backup_now()
        with urllib.request.urlopen(self.base + "/healthz", timeout=10) as r:
            self.assertEqual(r.status, 200)
            data = json.loads(r.read())
        self.assertTrue(data["ok"])
        self.assertTrue(data["linked"])
        self.assertEqual(data["pendingSessions"], 0)
        self.assertEqual(data["deadSessions"], 0)
        self.assertIn("lastBackupAt", data)

    def test_server_header_and_body_limits(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.getheader("Server"), "bookbridgeGR/0.9.0")
            self.assertIsNone(resp.getheader("X-Powered-By"))
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        finally:
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            conn.putrequest("POST", "/api/v1/koreader/plugin/page-stats")
            for key, value in self.ko_headers.items():
                conn.putheader(key, value)
            conn.putheader("Content-Length", str(3 * 1024 * 1024))
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 413)
            body = json.loads(resp.read())
            self.assertIn("message", body)
        finally:
            conn.close()

    def test_safe_book_file_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            inside_path = os.path.join(root, "libro.epub")
            outside_path = os.path.join(outside, "secreto.epub")
            with open(inside_path, "wb") as fh:
                fh.write(b"epub")
            with open(outside_path, "wb") as fh:
                fh.write(b"secreto")
            self.config.books_dir = root
            self.assertEqual(self.service._safe_book_file(inside_path, ""), os.path.realpath(inside_path))
            self.assertIsNone(self.service._safe_book_file(os.path.join(outside, "x.epub"), ""))
            self.assertIsNone(self.service._safe_book_file(outside_path, ""))
            # file_name se reduce a basename dentro de la raíz permitida.
            self.assertEqual(
                self.service._safe_book_file("../fuera.epub", "libro.epub"),
                os.path.realpath(inside_path),
            )

    def test_index_uses_stale_version_when_refresh_fails(self):
        version = self.store.get_meta("library_version")
        self.store.set_meta("library_indexed_at", "0")
        self.sleeps = []
        self.service.client._sleep = self.sleeps.append
        self.config.index_ttl_seconds = 0
        self.state.add_failure("GET", "/api/v1/books/page", status=503, times=20)
        self.assertEqual(self.service.ensure_index(), version)
        self.assertEqual(self.service.match_check({"hashes": [self.state.hash_of(1)]})
                         ["libraryVersion"], version)


if __name__ == "__main__":
    unittest.main()
