"""Pruebas del puente bookbridgeGR (F2): registro, enlace, auth, hash, progreso y estados."""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

from bridge.config import Config
from bridge.server import BridgeServer
from bridge.service import BridgeError, BridgeService
from bridge.store import Store, decrypt_secret, encrypt_secret

from bridge.tests.fakes import FakeGrimmory, http_json

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(REPO, "koreader-plugin", "bookbridgegr.koplugin")
KO_USER, KO_PASS = "koreader", "koreader-secret"
KO_MD5 = hashlib.md5(KO_PASS.encode()).hexdigest()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(os.path.join(self.tmp.name, "bridge.sqlite3"))
        self.addCleanup(self.store.close)

    def test_encrypt_roundtrip_and_wrong_secret(self):
        token = encrypt_secret("refresh-token-123", "secreto")
        self.assertNotIn("refresh-token-123", token)
        self.assertEqual(decrypt_secret(token, "secreto"), "refresh-token-123")
        with self.assertRaises(ValueError):
            decrypt_secret(token, "otro")
        self.assertNotEqual(token, encrypt_secret("refresh-token-123", "secreto"))

    def test_account_meta_and_index(self):
        self.assertIsNone(self.store.get_account())
        self.store.save_account("http://x", "admin", "ref", "secreto", KO_USER, KO_MD5.upper())
        acc = self.store.get_account()
        self.assertEqual(acc["grimmory_url"], "http://x")
        self.assertEqual(acc["koreader_password_md5"], KO_MD5)
        self.assertEqual(self.store.get_refresh_token("secreto"), "ref")
        self.store.update_refresh_token("ref2", "secreto")
        self.assertEqual(self.store.get_refresh_token("secreto"), "ref2")
        self.store.update_koreader_credentials("otro", "AA" * 16)
        self.assertEqual(self.store.get_account()["koreader_username"], "otro")

        self.store.replace_hash_index([("a" * 32, 1, 10, "a.epub", "/books/a.epub")], "lv-1", 100)
        self.assertEqual(self.store.lookup_hashes(["a" * 32])["a" * 32]["book_id"], 1)
        self.assertEqual(self.store.get_meta("library_version"), "lv-1")
        self.store.clear_account()
        self.assertIsNone(self.store.get_account())
        self.assertEqual(self.store.index_count(), 0)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeGrimmory().start()
        self.addCleanup(self.fake.stop)
        self.state = self.fake.state
        self.state.page_size_cap = 2
        self.state.add_book(1, "Uno", (b"libro-uno-" * 9000)[:70000])
        self.state.add_book(2, "Dos", (b"libro-dos-" * 5000)[:40000])
        self.state.add_book(3, "Tres", (b"libro-tres-" * 3000)[:24000])
        self.config = Config(
            data_dir=self.tmp.name, secret="secreto-de-prueba",
            grimmory_base_url=self.fake.base_url, plugin_dir=PLUGIN_DIR,
            index_ttl_seconds=60, index_refetch_min_seconds=0,
        )
        self.store = Store(os.path.join(self.tmp.name, "bridge.sqlite3"))
        self.addCleanup(self.store.close)
        self.service = BridgeService(self.config, self.store)
        self.service.link(self.fake.base_url, "admin", "admin-password", KO_USER, KO_PASS)
        self.ko_headers = {"x-auth-user": KO_USER, "x-auth-key": KO_MD5}

    # ------------------------------------------------------------- enlace
    def test_link_auth_and_token_refresh(self):
        self.assertTrue(self.service.auth_ok(self.ko_headers))
        self.assertEqual(self.service.auth_response(self.ko_headers), {"username": KO_USER})
        self.assertFalse(self.service.auth_ok({"x-auth-user": KO_USER, "x-auth-key": "0" * 32}))
        with self.assertRaises(BridgeError) as ctx:
            self.service.auth_response({"x-auth-user": "nadie", "x-auth-key": KO_MD5})
        self.assertEqual(ctx.exception.status, 401)

        # Grimmory cambia las credenciales KOReader: el puente las relee al fallar.
        new_pass = "nueva-clave"
        self.state.koreader_user["passwordMD5"] = hashlib.md5(new_pass.encode()).hexdigest()
        new_headers = {"x-auth-user": KO_USER, "x-auth-key": hashlib.md5(new_pass.encode()).hexdigest()}
        self.assertTrue(self.service.auth_ok(new_headers))
        self.assertFalse(self.service.auth_ok(self.ko_headers))

        # Access token caducado: se renueva con el refresh token rotado.
        old_refresh = self.state.refresh_token
        self.service.client._access_token = "caducado"
        self.state.access_token = "vigente"
        status, data, _ = self.service.client.request("GET", "/api/v1/books/page?size=1")
        self.assertEqual(status, 200)
        self.assertNotEqual(self.state.refresh_token, old_refresh)

    def test_link_errors(self):
        with self.assertRaises(BridgeError):
            self.service.link(self.fake.base_url, "admin", "mala", KO_USER, KO_PASS)
        with self.assertRaises(BridgeError):
            self.service.link("ftp://x", "admin", "admin-password", KO_USER, KO_PASS)

    # -------------------------------------------------------- versión/paquete
    def test_version_and_package(self):
        info = self.service.version_info()
        self.assertEqual(info["pluginVersion"], "0.9.2")
        self.assertEqual(info["serverVersion"], "0.9.0")
        for capability in ("bookStateEditTimes", "sidecarState", "annotationPendingBooks", "bookmarkSync"):
            self.assertIn(capability, info["capabilities"])
        self.assertTrue(info["serverVersion"])
        data = self.service.package_bytes()
        with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
            names = zf.namelist()
        self.assertIn("bookbridgegr.koplugin/main.lua", names)
        self.assertIn("bookbridgegr.koplugin/LICENSE", names)
        self.assertIn("bookbridgegr.koplugin/NOTICE", names)

    # ------------------------------------------------------------ hash/index
    def test_hash_index_by_ranges_and_match_check(self):
        h1, h2, h3 = (self.state.hash_of(i) for i in (1, 2, 3))
        result = self.service.match_check({"hashes": [h1.upper(), h2, h3, "f" * 32, "no-es-hash"]})
        by_hash = {m["hash"]: m for m in result["matches"]}
        self.assertEqual(by_hash[h1]["bookId"], 1)
        self.assertEqual(by_hash[h1]["bookFileId"], 10)
        self.assertTrue(by_hash[h1]["positionCompatible"])
        self.assertEqual(len(by_hash), 3)
        self.assertNotIn("f" * 32, by_hash)
        self.assertTrue(result["libraryVersion"].startswith("lv-"))
        self.assertEqual(self.store.index_count(), 3)

        # La paginación de la API (2 por página) se siguió: aparecen los 3 libros.
        page_calls = [r for r in self.state.requests if r[1] == "/api/v1/books/page"]
        self.assertGreaterEqual(len(page_calls), 2)

        # Un libro nuevo aparece sin esperar al TTL (refresco al no encontrar un hash).
        self.state.add_book(4, "Cuatro", b"libro-cuatro-" * 4000)
        h4 = self.state.hash_of(4)
        result2 = self.service.match_check({"hashes": [h4]})
        self.assertEqual(result2["matches"][0]["bookId"], 4)
        self.assertNotEqual(result2["libraryVersion"], result["libraryVersion"])

    def test_hash_index_skips_folder_based_and_survives_read_errors(self):
        self.state.add_book(4, "Carpeta", b"no-es-un-archivo")
        self.state.find_book(4)["primaryFile"]["folderBased"] = True
        self.state.add_book(5, "Roto", b"libro-roto-" * 4000)
        self.state.libraries.append({"id": 2, "name": "Audiolibros", "paths": []})
        self.state.add_book(6, "Audio", b"audio-" * 4000, book_type="AUDIOBOOK",
                            library_id=2, library_name="Audiolibros")
        self.state.add_book(7, "Ebook en audio", b"ebook-audio-" * 3000,
                            library_id=2, library_name="Audiolibros")
        # La primera lectura por rangos del libro 5 falla siempre tras los reintentos.
        self.state.add_failure("GET", "/api/v1/books/5/content", status=500, times=100)
        self.service.client._sleep = lambda _delay: None
        h1, h3 = self.state.hash_of(1), self.state.hash_of(3)
        self.state.requests.clear()
        result = self.service.match_check({"hashes": [h1, h3]})
        self.assertEqual({m["bookId"] for m in result["matches"]}, {1, 3})
        self.assertEqual(self.store.index_count(), 3)
        for skipped in (4, 6, 7):
            self.assertFalse(any(r[1] == f"/api/v1/books/{skipped}/content" for r in self.state.requests))
        self.assertTrue(any(r[1] == "/api/v1/books/5/content" for r in self.state.requests))

    def test_hash_index_deduplicates_identical_files(self):
        self.state.add_book(7, "Copia", self.state.find_book(1)["_content"])
        result = self.service.match_check({"hashes": [self.state.hash_of(1)]})
        self.assertEqual(result["matches"][0]["bookId"], 1)
        self.assertEqual(self.store.index_count(), 3)
        self.assertTrue(self.store.get_meta("library_version"))

    # ------------------------------------------------------------- progreso
    def test_progress_roundtrip_and_bulk(self):
        h1, h2 = self.state.hash_of(1), self.state.hash_of(2)
        out = self.service.put_progress({
            "document": h1, "percentage": 0.3, "progress": "/body/DocFragment[1]/body/div",
            "device": "Kindle", "device_id": "dev-1", "timestamp": 1798000000,
        })
        self.assertEqual(out, {"status": "progress updated"})
        got = self.service.get_progress(h1)
        self.assertEqual(got["percentage"], 0.3)
        self.assertEqual(got["progress"], "/body/DocFragment[1]/body/div")
        self.assertEqual(got["device"], "Kindle")
        self.assertEqual(got["device_id"], "dev-1")
        self.assertEqual(self.state.find_book(1)["readStatus"], "READING")

        with self.assertRaises(BridgeError) as ctx:
            self.service.get_progress("0" * 32)
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(BridgeError) as ctx:
            self.service.put_progress({"document": h1, "percentage": 3, "progress": "x"})
        self.assertEqual(ctx.exception.status, 400)

        bulk = self.service.bulk_progress({"items": [
            {"hash": h2, "percentage": 0.5, "progress": "/body/DocFragment[2]/body/div", "timestamp": 1798000001},
            {"hash": "1" * 32, "percentage": 0.1, "progress": ""},
        ]})
        self.assertEqual(bulk["unmatched"], ["1" * 32])
        self.assertEqual(self.service.get_progress(h2)["percentage"], 0.5)
        self.assertEqual(self.service.record_sweep({"booksMatched": 2})["libraryVersion"],
                         self.store.get_meta("library_version"))

    # --------------------------------------------------- estado / valoración
    def test_book_states_conflicts_and_rating(self):
        h1 = self.state.hash_of(1)
        today = datetime.now(timezone.utc).date()
        today_s = today.isoformat()
        tomorrow_s = (today + timedelta(days=1)).isoformat()

        def send(entry):
            return self.service.book_states({"books": [entry]})

        res = send({"hash": h1})
        self.assertEqual(res["unmatched"], [])
        first = res["results"][0]
        self.assertFalse(first["statusSet"])
        self.assertFalse(first["ratingSet"])
        self.assertFalse(first["reviewNoteSet"])

        res = send({"hash": h1, "status": "reading", "statusModified": today_s,
                    "rating": 4, "ratingEditedAt": int(time.time())})
        r = res["results"][0]
        self.assertTrue(r["statusSet"]); self.assertEqual(r["status"], "reading")
        self.assertTrue(r["ratingSet"]); self.assertEqual(r["rating"], 4)
        self.assertEqual(self.state.find_book(1)["readStatus"], "READING")
        self.assertEqual(self.state.find_book(1)["personalRating"], 4)

        # Mismo día: complete gana a reading.
        r = send({"hash": h1, "status": "complete", "statusModified": today_s})["results"][0]
        self.assertEqual(r["status"], "complete")
        self.assertEqual(self.state.find_book(1)["readStatus"], "READ")
        # Mismo día: reading NO pisa a complete (se queda el servidor).
        r = send({"hash": h1, "status": "reading", "statusModified": today_s})["results"][0]
        self.assertEqual(r["status"], "complete")
        self.assertEqual(self.state.find_book(1)["readStatus"], "READ")
        # Fecha posterior: reading sí gana.
        r = send({"hash": h1, "status": "reading", "statusModified": tomorrow_s})["results"][0]
        self.assertEqual(r["status"], "reading")
        self.assertEqual(self.state.find_book(1)["readStatus"], "READING")

        # Cambio hecho en la web (rating 2): el force-pull lo detecta y lo devuelve.
        self.state.find_book(1)["personalRating"] = 2
        r = send({"hash": h1})["results"][0]
        self.assertTrue(r["ratingSet"]); self.assertEqual(r["rating"], 2)
        # Borrar en el dispositivo el mismo día: empate, se queda el servidor.
        r = send({"hash": h1, "ratingCleared": True, "ratingEditedAt": today_s})["results"][0]
        self.assertTrue(r["ratingSet"]); self.assertEqual(r["rating"], 2)
        self.assertEqual(self.state.find_book(1)["personalRating"], 2)
        # Borrar con fecha posterior: gana el dispositivo.
        r = send({"hash": h1, "ratingCleared": True, "ratingEditedAt": tomorrow_s})["results"][0]
        self.assertFalse(r["ratingSet"])
        self.assertIsNone(self.state.find_book(1)["personalRating"])

        # hash desconocido
        res = send({"hash": "e" * 32})
        self.assertEqual(res["unmatched"], ["e" * 32])
        self.assertEqual(res["results"], [])

    # -------------------------------------------------- sesiones de lectura
    def test_page_stats_sessions_dedupe_and_discard(self):
        h1, h2 = self.state.hash_of(1), self.state.hash_of(2)
        base = 1798000000
        events = [
            {"page": 10, "startTime": base, "durationSeconds": 40, "totalPages": 100},
            {"page": 11, "startTime": base + 45, "durationSeconds": 50, "totalPages": 100},
            {"page": 12, "startTime": base + 500, "durationSeconds": 45, "totalPages": 100},
            {"page": 13, "startTime": base + 560, "durationSeconds": 10, "totalPages": 100},
            {"page": 14, "startTime": base + 1000, "durationSeconds": 10, "totalPages": 100},
        ]
        body = {"deviceId": "dev-1", "books": [
            {"hash": h1, "events": events},
            {"hash": "e" * 32, "events": events[:1]},
        ]}
        res = self.service.page_stats(body)
        self.assertEqual(res["unmatched"], ["e" * 32])
        self.assertEqual(res["results"], [{"hash": h1, "watermark": base + 1000}])

        sessions = self.state.reading_sessions
        self.assertEqual(len(sessions), 2, "dos sesiones válidas; la de 10 s se descarta")
        first, second = sessions
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(first["bookId"], 1)
        self.assertEqual(first["bookType"], "EPUB")
        self.assertEqual(first["durationSeconds"], 90)
        self.assertEqual(first["durationFormatted"], "1m 30s")
        self.assertEqual(first["startTime"], iso(base))
        self.assertEqual(first["endTime"], iso(base + 95))
        self.assertEqual(first["startProgress"], 10.0)
        self.assertEqual(first["endProgress"], 11.0)
        self.assertEqual(first["progressDelta"], 1.0)
        self.assertEqual(second["durationSeconds"], 55)
        self.assertEqual(second["startProgress"], 12.0)
        self.assertEqual(second["endProgress"], 13.0)

        # Reenviar el mismo lote (límite de lote / reintento) no duplica nada.
        res2 = self.service.page_stats(body)
        self.assertEqual(res2["results"], [{"hash": h1, "watermark": base + 1000}])
        self.assertEqual(len(self.state.reading_sessions), 2)

        # Evento nuevo: una sesión más; el descartado de 10 s no aparece.
        res3 = self.service.page_stats({"deviceId": "dev-1", "books": [{"hash": h1, "events": [
            {"page": 15, "startTime": base + 2000, "durationSeconds": 40, "totalPages": 100},
        ]}]})
        self.assertEqual(res3["results"][0]["watermark"], base + 2000)
        self.assertEqual(len(self.state.reading_sessions), 3)
        self.assertEqual(self.state.reading_sessions[-1]["durationSeconds"], 40)

        # Libro 2 con un solo evento corto: se descarta y no crea sesión.
        self.service.page_stats({"deviceId": "dev-2", "books": [{"hash": h2, "events": [
            {"page": 1, "startTime": base + 3000, "durationSeconds": 20, "totalPages": 100},
        ]}]})
        self.assertEqual(len(self.state.reading_sessions), 3)

    # ------------------------------------------------------------- servidor
    def test_http_server_endpoints(self):
        server = BridgeServer(("127.0.0.1", 0), self.service, self.config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        # Página y salud
        with urllib.request.urlopen(base + "/healthz", timeout=10) as r:
            self.assertEqual(r.status, 200)
        with urllib.request.urlopen(base + "/", timeout=10) as r:
            page = r.read().decode()
        self.assertIn("bookbridgeGR", page)
        self.assertIn("Cuenta enlazada", page)

        # Auth: sin cabeceras 401, con cabeceras 200
        self.assertEqual(http_json("GET", base + "/api/v1/koreader/users/auth")[0], 401)
        st, data, _ = http_json("GET", base + "/api/v1/koreader/users/auth", headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(data, {"username": KO_USER})
        st, _, _ = http_json("GET", base + "/api/v1/koreader/users/auth",
                             headers={"x-auth-user": KO_USER, "x-auth-key": "0" * 32})
        self.assertEqual(st, 401)

        # Versión y paquete
        st, version, _ = http_json("GET", base + "/api/v1/koreader/plugin/version", headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertIn("bookStateEditTimes", version["capabilities"])
        req = urllib.request.Request(base + "/api/v1/koreader/plugin/package", headers=self.ko_headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Content-Type"), "application/zip")
            self.assertTrue(r.read().startswith(b"PK"))

        # match-check, progreso, estados y sweeps
        h1 = self.state.hash_of(1)
        st, match, _ = http_json("POST", base + "/api/v1/koreader/plugin/match-check",
                                 {"hashes": [h1]}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(match["matches"][0]["bookId"], 1)
        st, out, _ = http_json("PUT", base + "/api/v1/koreader/syncs/progress",
                               {"document": h1, "percentage": 0.4, "progress": "/body/DocFragment[1]/body/div",
                                "device": "Kindle", "device_id": "d1", "timestamp": 1798000000},
                               headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(out, {"status": "progress updated"})
        st, prog, _ = http_json("GET", base + f"/api/v1/koreader/syncs/progress/{h1}", headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(prog["percentage"], 0.4)
        st, states, _ = http_json("POST", base + "/api/v1/koreader/plugin/book-states",
                                  {"books": [{"hash": h1}]}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertTrue(states["results"][0]["statusSet"])
        st, stats, _ = http_json("POST", base + "/api/v1/koreader/plugin/page-stats",
                                 {"deviceId": "d1", "books": [{"hash": h1, "events": [
                                     {"page": 5, "startTime": 1798000100, "durationSeconds": 60, "totalPages": 100},
                                 ]}]}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(stats["results"][0]["watermark"], 1798000100)
        self.assertEqual(len(self.state.reading_sessions), 1)
        st, sweep, _ = http_json("POST", base + "/api/v1/koreader/plugin/sweeps",
                                 {"booksMatched": 1}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertTrue(sweep["libraryVersion"].startswith("lv-"))
        st, root, _ = http_json("GET", base + "/api/v1/koreader/plugin/catalog/root", headers=self.ko_headers)
        self.assertEqual(st, 200)
        self.assertEqual([s["section"] for s in root["sections"]],
                         ["continue-reading", "recent", "all-books", "authors", "series", "shelves"])
        st, ex, _ = http_json("POST", base + "/api/v1/koreader/plugin/annotations/exchange",
                              {"books": []}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(ex["results"], [])
        st, ack, _ = http_json("POST", base + "/api/v1/koreader/plugin/annotations/exchange-ack",
                               {"books": []}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(ack, {"ok": True})
        st, pnd, _ = http_json("POST", base + "/api/v1/koreader/plugin/annotations/pending",
                               {"hashes": []}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(pnd, {"pending": []})
        st, bmx, _ = http_json("POST", base + "/api/v1/koreader/plugin/bookmarks/exchange",
                               {"books": []}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(bmx["results"], [])
        st, bma, _ = http_json("POST", base + "/api/v1/koreader/plugin/bookmarks/exchange-ack",
                               {"books": []}, headers=self.ko_headers)
        self.assertEqual(st, 200); self.assertEqual(bma, {"ok": True})
        self.assertEqual(http_json("POST", base + "/api/v1/koreader/plugin/annotations/exchange",
                                   {"books": []})[0], 401)


if __name__ == "__main__":
    unittest.main()
