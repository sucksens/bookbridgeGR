"""Pruebas del catálogo F4 del puente contra Grimmory falsa."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone

from bridge.config import Config
from bridge.grimmory import partial_md5_bytes
from bridge.server import BridgeServer
from bridge.service import BridgeError, BridgeService
from bridge.store import Store
from bridge.tests.fakes import FakeGrimmory

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(REPO, "koreader-plugin", "bookbridgegr.koplugin")
KO_USER, KO_PASS = "koreader", "koreader-secret"
KO_MD5 = hashlib.md5(KO_PASS.encode()).hexdigest()


class CatalogTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeGrimmory().start()
        self.addCleanup(self.fake.stop)
        self.state = self.fake.state
        self.contents = {
            1: b"dune-content-" * 300,
            2: b"dune-messiah--" * 240,
            3: b"bosque-oscuro-" * 200,
            4: b"ovejas-glennkill-" * 180,
            5: b"protocolo-rebelde-" * 160,
            6: b"%PDF-1.4 manual pdf " * 140,
        }
        self.state.add_book(
            1, "Dune", self.contents[1], read_status="READING", rating=4,
            authors=["Frank Herbert"], series_name="Dune", series_number=1,
            published_date="1965-08-01", language="en", publisher="Chilton",
            categories=["Science Fiction"], tags=["classic"],
            added_on="2026-01-01T00:00:00Z", last_read_time="2026-12-01T10:00:00Z",
            description="<p>Arrakis</p>", isbn10="0441172717", isbn13="9780441172719",
            page_count=412, progress=42.0,
        )
        self.state.add_book(
            2, "Dune Messiah", self.contents[2], read_status="READ",
            rating=5, authors=["Frank Herbert"], series_name="Dune", series_number=2,
            published_date="1969-10-15", language="en", publisher="Chilton",
            categories=["Science Fiction"], added_on="2026-01-02T00:00:00Z",
            last_read_time="2026-11-01T10:00:00Z", progress=100.0,
        )
        self.state.add_book(
            3, "El bosque oscuro", self.contents[3], read_status="UNSET",
            authors=["Cixin Liu"], series_name="Remembrance of Earth's Past",
            series_number=2, published_date="2008-01-01", language="es",
            categories=["Ciencia ficción"], added_on="2026-02-01T00:00:00Z",
        )
        self.state.add_book(
            4, "Las ovejas de Glennkill", self.contents[4], read_status="PAUSED",
            authors=["Leonie Swann"], published_date="2005-01-01", language="de",
            categories=["Intriga"], added_on="2026-03-01T00:00:00Z", progress=15.0,
        )
        self.state.add_book(
            5, "Protocolo rebelde", self.contents[5], read_status="ABANDONED",
            authors=["Martha Wells"], series_name="Los diarios de Matabot",
            series_number=3, published_date="2018-01-01", language="es",
            publisher="ePubLibre", tags=["sci-fi"], added_on="2026-04-01T00:00:00Z",
            progress=7.0,
        )
        self.state.add_book(
            6, "Manual PDF", self.contents[6], read_status="UNSET",
            authors=["Martha Wells"], book_type="PDF", added_on="2026-05-01T00:00:00Z",
        )
        self.state.add_shelf("Favorites", [1, 4])
        self.state.magic_shelves = [{"id": 1, "name": "SciFi Picks"}]
        self.state.magic_books = {1: {1, 2}}
        self.config = Config(
            data_dir=self.tmp.name, secret="secreto-de-prueba",
            grimmory_base_url=self.fake.base_url, plugin_dir=PLUGIN_DIR,
            index_ttl_seconds=60, index_refetch_min_seconds=0,
            want_to_read_shelf="Quiero leer",
        )
        self.store = Store(os.path.join(self.tmp.name, "bridge.sqlite3"))
        self.addCleanup(self.store.close)
        self.service = BridgeService(self.config, self.store)
        self.service.link(self.fake.base_url, "admin", "admin-password", KO_USER, KO_PASS)
        self.service.rebuild_index()
        self.ko_headers = {"x-auth-user": KO_USER, "x-auth-key": KO_MD5}

    def ids(self, body):
        return [item["id"] for item in body["items"]]


class CatalogTests(CatalogTestBase):
    def test_audiobook_libraries_are_excluded(self):
        self.state.libraries.append({"id": 2, "name": "Audiolibros", "paths": [{"id": 2, "path": "/audiobooks"}]})
        self.state.add_book(7, "Audio libro", b"audio-file-" * 2000, book_type="AUDIOBOOK",
                            library_id=2, library_name="Audiolibros", authors=["Autor Audio"])
        self.state.add_book(8, "Ebook dentro de audiolibros", b"ebook-audio-" * 2000,
                            library_id=2, library_name="Audiolibros", authors=["Autor Audio"])
        self.state.add_shelf("AudioFav", [7])
        self.state.reading_sessions.append({
            "bookId": 8, "bookType": "EPUB",
            "startTime": "2026-12-23T18:00:00Z", "endTime": "2026-12-23T18:20:00Z",
            "durationSeconds": 1200,
        })
        self.state.notebook_entries = [
            {"id": 1, "type": "HIGHLIGHT", "bookId": 8, "bookTitle": "Ebook dentro de audiolibros",
             "text": "solo audio", "createdAt": "2026-12-23T18:00:00"},
        ]
        self.service.catalog.invalidate_all()

        books = self.service.catalog_books({"size": "50"})
        self.assertEqual(sorted(self.ids(books)), [1, 2, 3, 4, 5, 6])
        self.assertEqual(books["total"], 6)
        discover_ids = {b["id"] for b in self.service.catalog_dashboard_discover()["discover"]}
        self.assertTrue(discover_ids.isdisjoint({7, 8}))

        self.assertEqual([l["id"] for l in self.service.catalog_section("libraries")["items"]], [1])
        author_names = [a["title"] for a in self.service.catalog_section("authors", {"size": "50"})["items"]]
        self.assertNotIn("Autor Audio", author_names)
        collections = self.service.catalog_section("collections")
        audio_fav = next(c for c in collections["items"] if c["title"] == "AudioFav")
        self.assertEqual(audio_fav["count"], 0)

        dashboard = self.service.catalog_dashboard()
        self.assertEqual(dashboard["totalBooks"], 6)
        self.assertEqual(dashboard["libraries"], [{"id": 1, "title": "Pruebas"}])
        self.assertEqual(dashboard["browseCounts"]["libraries"], 1)
        self.assertTrue({b["id"] for b in dashboard["discover"]}.isdisjoint({7, 8}))
        self.assertNotIn("highlightOfTheDay", dashboard)
        self.assertEqual(sum(dashboard["readingYear"]["minutes"]), 0)

        manifest = self.service.catalog_manifest({"size": "100"})
        self.assertEqual({item["id"] for item in manifest["items"]}, {1, 2, 3, 4, 5, 6})
        device = self.service.catalog_device_books({"ids": [1, 7, 8]})
        self.assertEqual([e["id"] for e in device["items"]], [1])
        self.assertEqual(device["shelves"]["libraries"], [{"id": 1, "name": "Pruebas"}])

        for call in (
            lambda: self.service.catalog_book(7, {}),
            lambda: self.service.catalog_book(8, {}),
            lambda: self.service.catalog_book_thumbnail(7),
            lambda: self.service.catalog_author_photo(self.state.author_ids["Autor Audio"]),
            lambda: self.service.catalog_set_read_status(7, {"status": "reading"}),
            lambda: self.service.catalog_set_rating(7, {"rating": 5}),
            lambda: self.service.catalog_file_download(70),
        ):
            with self.assertRaises(BridgeError) as ctx:
                call()
            self.assertEqual(ctx.exception.status, 404)

        h7, h8 = self.state.hash_of(7), self.state.hash_of(8)
        match = self.service.match_check({"hashes": [h7, h8]})
        self.assertEqual(match["matches"], [])
        self.assertEqual(self.store.index_count(), 6)

        self.config.skip_audiobook_libraries = False
        self.service.catalog.invalidate_all()
        all_ids = {b["id"] for b in self.service.catalog_books({"size": "50"})["items"]}
        self.assertTrue({7, 8}.issubset(all_ids))
        self.assertEqual(len(self.service.catalog_section("libraries")["items"]), 2)

    def test_capabilities_and_root(self):
        info = self.service.version_info()
        self.assertEqual(info["pluginVersion"], "0.9.2")
        cap = info["capabilities"]
        for name in ("catalogListsV2", "catalogPublishedSort", "catalogBooksQuery",
                     "catalogDeviceBooks", "catalogBulkManifest", "catalogDashboardSections"):
            self.assertIn(name, cap)
        root = self.service.catalog_root()
        self.assertEqual([s["section"] for s in root["sections"]],
                         ["continue-reading", "recent", "all-books", "authors", "series", "shelves"])
        self.assertTrue(all(s["title"] for s in root["sections"]))

    def test_books_sort_filter_and_pagination(self):
        out = self.service.catalog_books({"sort": "title", "order": "asc", "page": "1",
                                          "size": "10", "buckets": "1"})
        self.assertEqual(self.ids(out), [1, 2, 3, 4, 6, 5])
        titles = [item["title"] for item in out["items"]]
        self.assertEqual(titles, ["Dune", "Dune Messiah", "El bosque oscuro",
                                  "Las ovejas de Glennkill", "Manual PDF", "Protocolo rebelde"])
        self.assertEqual(out["total"], 6)
        self.assertEqual(out["page"], 1)
        self.assertEqual(out["size"], 10)
        self.assertFalse(out["hasNext"])
        self.assertEqual([b["key"] for b in out["buckets"]], ["D", "E", "L", "M", "P"])
        self.assertEqual([b["index"] for b in out["buckets"]], [0, 2, 3, 4, 5])
        first = out["items"][0]
        self.assertEqual(first["authors"], ["Frank Herbert"])
        self.assertEqual(first["formats"], ["epub"])
        self.assertEqual(first["readStatus"], "reading")
        self.assertEqual(first["progressPercentage"], 42.0)
        self.assertEqual(first["rating"], 4)
        self.assertTrue(first["hasCover"])
        self.assertEqual(first["coverVersion"], "2026-01-01T00:00:00Z")
        self.assertEqual(first["seriesName"], "Dune")
        self.assertEqual(first["seriesIndex"], 1)
        self.assertIsInstance(first["seriesId"], int)
        by_id = {item["id"]: item for item in out["items"]}
        self.assertEqual(by_id[2]["readStatus"], "read")
        self.assertEqual(by_id[3]["readStatus"], "unread")
        self.assertEqual(by_id[4]["readStatus"], "on_hold")
        self.assertEqual(by_id[5]["readStatus"], "abandoned")
        self.assertEqual(by_id[5]["progressPercentage"], 7.0)
        self.assertEqual(by_id[2]["seriesId"], by_id[1]["seriesId"])

        # Orden por autor y buckets
        out = self.service.catalog_books({"sort": "author", "order": "asc", "size": "10", "buckets": "1"})
        self.assertEqual(self.ids(out), [3, 1, 2, 4, 5, 6])
        first_authors = [out["items"][i]["authors"][0] for i in (0, 1, 3, 4)]
        self.assertEqual(first_authors, ["Cixin Liu", "Frank Herbert", "Leonie Swann", "Martha Wells"])
        self.assertEqual([b["key"] for b in out["buckets"]], ["C", "F", "L", "M"])
        self.assertEqual([b["index"] for b in out["buckets"]], [0, 1, 3, 4])

        # recently_read deja al final los nunca abiertos
        out = self.service.catalog_books({"sort": "recently_read", "order": "desc", "size": "10"})
        self.assertEqual(self.ids(out)[:2], [1, 2])
        self.assertEqual(sorted(self.ids(out)[2:]), [3, 4, 5, 6])

        # recently_added y published
        out = self.service.catalog_books({"sort": "recently_added", "order": "asc", "size": "10"})
        self.assertEqual(self.ids(out), [1, 2, 3, 4, 5, 6])
        out = self.service.catalog_books({"sort": "published", "order": "asc", "size": "10"})
        self.assertEqual(self.ids(out)[:5], [1, 2, 4, 3, 5])
        self.assertEqual(self.ids(out)[5], 6)

        # series: agrupadas y sin serie al final
        out = self.service.catalog_books({"sort": "series", "order": "asc", "size": "10"})
        self.assertEqual(self.ids(out), [1, 2, 5, 3, 4, 6])

        # paginación por page y por offset
        out = self.service.catalog_books({"sort": "title", "order": "asc", "page": "2", "size": "2"})
        self.assertEqual(self.ids(out), [3, 4])
        self.assertTrue(out["hasNext"])
        self.assertTrue(out["hasPrevious"])
        self.assertNotIn("offset", out)
        out = self.service.catalog_books({"sort": "title", "order": "asc", "offset": "4", "size": "2",
                                          "buckets": "1"})
        self.assertEqual(self.ids(out), [6, 5])
        self.assertEqual(out["offset"], 4)
        self.assertEqual(out["hasNext"], False)
        self.assertEqual(out["hasPrevious"], True)
        # buckets son índices de la lista completa, no de la página
        self.assertEqual([b["index"] for b in out["buckets"]], [0, 2, 3, 4, 5])

    def test_books_filters_query_and_exclude(self):
        def ids(**params):
            params.setdefault("sort", "title")
            params.setdefault("order", "asc")
            params.setdefault("size", "20")
            return self.ids(self.service.catalog_books(params))

        self.assertEqual(ids(readStatus="reading"), [1, 4])    # READING + PAUSED
        self.assertEqual(ids(readStatus="finished"), [2, 5])   # READ + ABANDONED
        self.assertEqual(ids(readStatus="unread"), [3, 6])
        self.assertEqual(ids(format="pdf"), [6])
        self.assertEqual(ids(libraryId="1"), [1, 2, 3, 4, 6, 5])
        self.assertEqual(ids(libraryId="99"), [])
        self.assertEqual(ids(collectionId="1"), [1, 4])
        self.assertEqual(ids(smartScopeId="1"), [1, 2])
        self.assertEqual(ids(ids="5,2"), [2, 5])
        self.assertEqual(ids(q="dune"), [1, 2])
        self.assertEqual(ids(q="herbert"), [1, 2])
        self.assertEqual(ids(q="9780441172719"), [1])
        self.assertEqual(ids(q="martha"), [6, 5])
        out = self.service.catalog_books({"author": "Frank Herbert", "sort": "title", "order": "asc",
                                          "size": "20"})
        self.assertEqual([i["id"] for i in out["items"]], [1, 2])
        self.assertEqual(out["authorSummary"]["name"], "Frank Herbert")
        self.assertTrue(out["authorSummary"]["hasPhoto"])
        self.assertIn("Biografía", out["authorSummary"]["description"])
        # también acepta el id numérico del autor
        author_id = out["authorSummary"]["id"]
        out = self.service.catalog_books({"author": str(author_id), "sort": "title", "order": "asc"})
        self.assertEqual([i["id"] for i in out["items"]], [1, 2])

        # serie por nombre o por id sintético, con resumen
        out = self.service.catalog_books({"series": "Dune", "sort": "series", "order": "asc",
                                          "size": "100"})
        self.assertEqual([i["id"] for i in out["items"]], [1, 2])
        self.assertEqual(out["seriesSummary"], {"total": 2, "finished": 1, "reading": 1, "bookCount": 2})
        series_id = out["items"][0]["seriesId"]
        out2 = self.service.catalog_books({"seriesId": str(series_id), "sort": "series", "order": "asc"})
        self.assertEqual([i["id"] for i in out2["items"]], [1, 2])

        # exclusión (POST /books/query) y orden descendente
        out = self.service.catalog_books({"excludeIds": "1,3", "sort": "title", "order": "asc",
                                          "size": "20"})
        self.assertEqual([i["id"] for i in out["items"]], [2, 4, 6, 5])
        out = self.service.catalog_books({"sort": "title", "order": "desc", "size": "20"})
        self.assertEqual([i["id"] for i in out["items"]], [5, 6, 4, 3, 2, 1])

    def test_sections_and_device_books(self):
        authors = self.service.catalog_section("authors", {"size": "20"})
        self.assertEqual(authors["section"], "authors")
        self.assertEqual(authors["total"], 4)
        names = [e["title"] for e in authors["items"]]
        self.assertEqual(names, ["Cixin Liu", "Frank Herbert", "Leonie Swann", "Martha Wells"])
        frank = next(e for e in authors["items"] if e["title"] == "Frank Herbert")
        self.assertEqual(frank["id"], "Frank Herbert")
        self.assertEqual(frank["count"], 2)
        self.assertEqual(frank["readingCount"], 1)
        self.assertEqual(frank["finishedCount"], 1)
        self.assertTrue(frank["hasPhoto"])
        self.assertIsInstance(frank["authorId"], int)
        self.assertEqual(frank["seriesName"], "Dune")
        self.assertEqual(len(frank["previewBooks"]), 2)
        self.assertEqual([b["key"] for b in authors["buckets"]], ["C", "F", "L", "M"])
        # filtros y orden de autores
        reading = self.service.catalog_section("authors", {"filter": "reading", "size": "20"})
        self.assertEqual([e["title"] for e in reading["items"]], ["Frank Herbert", "Leonie Swann"])
        finished = self.service.catalog_section("authors", {"filter": "finished", "size": "20"})
        self.assertEqual([e["title"] for e in finished["items"]], ["Frank Herbert", "Martha Wells"])
        by_books = self.service.catalog_section("authors", {"sort": "books", "size": "20"})
        self.assertEqual([e["title"] for e in by_books["items"]],
                         ["Frank Herbert", "Martha Wells", "Cixin Liu", "Leonie Swann"])
        self.assertNotIn("buckets", by_books)
        q = self.service.catalog_section("authors", {"q": "martha", "size": "20"})
        self.assertEqual([e["title"] for e in q["items"]], ["Martha Wells"])
        page = self.service.catalog_section("authors", {"size": "2", "offset": "2"})
        self.assertEqual([e["title"] for e in page["items"]], ["Leonie Swann", "Martha Wells"])
        self.assertEqual(page["offset"], 2)
        self.assertTrue(page["hasPrevious"])
        self.assertFalse(page["hasNext"])

        series = self.service.catalog_section("series", {"size": "20"})
        self.assertEqual([e["title"] for e in series["items"]],
                         ["Dune", "Los diarios de Matabot", "Remembrance of Earth's Past"])
        dune = series["items"][0]
        self.assertEqual(dune["id"], "Dune")
        self.assertIsInstance(dune["seriesId"], int)
        self.assertEqual(dune["count"], 2)
        self.assertEqual(dune["memberStates"], ["reading", "finished"])
        self.assertEqual(dune["readingCount"], 1)
        self.assertEqual(dune["finishedCount"], 1)
        self.assertEqual(dune["authorNames"], ["Frank Herbert"])
        self.assertEqual([b["id"] for b in dune["previewBooks"]], [1, 2])
        reading = self.service.catalog_section("series", {"filter": "reading", "size": "20"})
        self.assertEqual([e["title"] for e in reading["items"]], ["Dune"])
        finished = self.service.catalog_section("series", {"filter": "finished", "size": "20"})
        self.assertEqual([e["title"] for e in finished["items"]], ["Los diarios de Matabot"])

        libraries = self.service.catalog_section("libraries")
        self.assertEqual(len(libraries["items"]), 1)
        lib = libraries["items"][0]
        self.assertEqual(lib["id"], 1)
        self.assertEqual(lib["title"], "Pruebas")
        self.assertEqual(lib["count"], 6)
        self.assertEqual(len(lib["previewBooks"]), 3)

        collections = self.service.catalog_section("collections")
        self.assertEqual(len(collections["items"]), 1)
        fav = collections["items"][0]
        self.assertEqual(fav["title"], "Favorites")
        self.assertEqual(fav["count"], 2)
        self.assertEqual(fav["readingCount"], 2)
        self.assertEqual([b["id"] for b in fav["previewBooks"]], [1, 4])

        scopes = self.service.catalog_section("smart-scopes")
        self.assertEqual(len(scopes["items"]), 1)
        scope = scopes["items"][0]
        self.assertEqual(scope["title"], "SciFi Picks")
        self.assertEqual(scope["count"], 2)
        self.assertEqual(scope["readingCount"], 1)

        device = self.service.catalog_device_books({"ids": [1, 3, 5]})
        self.assertEqual([e["id"] for e in device["items"]], [1, 3, 5])
        dune_device = device["items"][0]
        self.assertEqual(dune_device["titleKey"], "dune")
        self.assertEqual(dune_device["authorEntries"][0]["name"], "Frank Herbert")
        self.assertEqual(dune_device["authorEntries"][0]["sortKey"], "frank herbert")
        self.assertTrue(dune_device["authorEntries"][0]["hasPhoto"])
        self.assertEqual(dune_device["authorEntries"][0]["id"], frank["authorId"])
        self.assertEqual(dune_device["authorKey"], "frank herbert")
        self.assertEqual(dune_device["seriesEntries"][0]["name"], "Dune")
        self.assertEqual(dune_device["seriesEntries"][0]["seriesIndex"], 1)
        self.assertEqual(dune_device["seriesEntries"][0]["bookCount"], 2)
        self.assertEqual(dune_device["collectionIds"], [1])
        self.assertEqual(dune_device["smartScopeIds"], [1])
        self.assertEqual(device["shelves"]["libraries"], [{"id": 1, "name": "Pruebas"}])
        self.assertEqual(device["shelves"]["collections"], [{"id": 1, "name": "Favorites"}])
        self.assertEqual(device["shelves"]["smartScopes"], [{"id": 1, "name": "SciFi Picks"}])
        bosque = device["items"][1]
        self.assertEqual(bosque["seriesEntries"][0]["bookCount"], 1)
        self.assertEqual(bosque["collectionIds"], [])
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_device_books({"ids": "no-lista"})
        self.assertEqual(ctx.exception.status, 400)

    def test_detail_files_download_and_media(self):
        detail = self.service.catalog_book(1, {"deviceId": "dev"})
        self.assertEqual(detail["id"], 1)
        self.assertEqual(detail["title"], "Dune")
        self.assertEqual(detail["authors"], ["Frank Herbert"])
        self.assertEqual(detail["description"], "<p>Arrakis</p>")
        self.assertEqual(detail["genres"], ["Science Fiction"])
        self.assertEqual(detail["tags"], ["classic"])
        self.assertEqual(detail["pageCount"], 412)
        self.assertEqual(detail["language"], "en")
        self.assertEqual(detail["publisher"], "Chilton")
        self.assertEqual(detail["publishedDate"], "1965-08-01")
        self.assertEqual(detail["publishedYear"], 1965)
        self.assertEqual(detail["isbn10"], "0441172717")
        self.assertEqual(detail["isbn13"], "9780441172719")
        self.assertEqual(detail["libraryName"], "Pruebas")
        self.assertEqual(detail["readStatus"], "reading")
        self.assertEqual(detail["progressPercentage"], 42.0)
        self.assertEqual(detail["rating"], 4)
        self.assertEqual(detail["formats"], ["epub"])
        self.assertTrue(detail["hasCover"])
        self.assertEqual(detail["collections"], [{"id": 1, "name": "Favorites"}])
        self.assertEqual([b["id"] for b in detail["seriesMembers"]], [1, 2])
        related = {sec["id"]: [b["id"] for b in sec["books"]] for sec in detail["relatedSections"]}
        self.assertEqual(related["series"], [1, 2])
        self.assertEqual(related["author"], [2])
        files = detail["files"]
        self.assertEqual(len(files), 1)
        f = files[0]
        self.assertEqual(f["id"], 10)
        self.assertEqual(f["format"], "epub")
        self.assertEqual(f["role"], "primary")
        self.assertEqual(f["sizeBytes"], len(self.contents[1]))
        self.assertEqual(f["fileHash"], partial_md5_bytes(self.contents[1]))
        self.assertEqual(f["sourceSizeBytes"], max(1, len(self.contents[1]) // 1024) * 1024)
        self.assertEqual(f["devicePath"], "Dune.epub")
        self.assertFalse(f["sourceMediaOverlayAvailable"])

        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_book(999, {})
        self.assertEqual(ctx.exception.status, 404)

        dl = self.service.catalog_file_download(10)
        self.assertEqual(dl["body"], self.contents[1])
        self.assertEqual(dl["content_type"], "application/epub+zip")
        self.assertEqual(dl["headers"]["x-bookbridgegr-file-hash"], partial_md5_bytes(self.contents[1]))
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_file_download(9999)
        self.assertEqual(ctx.exception.status, 404)

        thumb = self.service.catalog_book_thumbnail(1)
        self.assertEqual(thumb["body"], self.state.thumbnail_bytes)
        self.assertEqual(thumb["content_type"], "image/jpeg")
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_book_thumbnail(999)
        self.assertEqual(ctx.exception.status, 404)
        photo = self.service.catalog_author_photo(1)
        self.assertEqual(photo["body"], self.state.author_photo_bytes)
        author = next(a for a in self.state.authors if a["name"] == "Leonie Swann")
        author["hasPhoto"] = False
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_author_photo(author["id"])
        self.assertEqual(ctx.exception.status, 404)
        # La lista de autores refleja hasPhoto=false.
        authors = self.service.catalog_section("authors", {"size": "20"})
        swann = next(e for e in authors["items"] if e["title"] == "Leonie Swann")
        self.assertFalse(swann["hasPhoto"])

    def test_read_status_want_to_read_and_rating(self):
        out = self.service.catalog_set_read_status(3, {"status": "want_to_read"})
        self.assertEqual(out, {"readStatus": "want_to_read"})
        shelves = self.state.shelves
        want = next(s for s in shelves if s["name"] == "Quiero leer")
        self.assertIn(3, self.state.shelf_books[want["id"]])
        self.assertEqual(self.state.find_book(3)["readStatus"], "UNSET")
        listed = self.service.catalog_books({"readStatus": "unread", "sort": "title", "order": "asc"})
        by_id = {i["id"]: i for i in listed["items"]}
        self.assertEqual(by_id[3]["readStatus"], "want_to_read")
        detail = self.service.catalog_book(3, {})
        self.assertEqual(detail["readStatus"], "want_to_read")

        # Pasar a reading lo saca de la estantería y actualiza Grimmory.
        out = self.service.catalog_set_read_status(3, {"status": "reading"})
        self.assertEqual(out, {"readStatus": "reading"})
        self.assertNotIn(3, self.state.shelf_books[want["id"]])
        self.assertEqual(self.state.find_book(3)["readStatus"], "READING")

        cases = {"on_hold": "PAUSED", "read": "READ", "abandoned": "ABANDONED",
                 "unread": "UNSET"}
        for plugin_status, grim_status in cases.items():
            out = self.service.catalog_set_read_status(1, {"status": plugin_status})
            self.assertEqual(out, {"readStatus": plugin_status})
            self.assertEqual(self.state.find_book(1)["readStatus"], grim_status)
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_set_read_status(1, {"status": "bogus"})
        self.assertEqual(ctx.exception.status, 400)

        out = self.service.catalog_set_rating(1, {"rating": 5})
        self.assertEqual(out, {"rating": 5})
        self.assertEqual(self.state.find_book(1)["personalRating"], 5)
        detail = self.service.catalog_book(1, {})
        self.assertEqual(detail["rating"], 5)
        out = self.service.catalog_set_rating(1, {"rating": None})
        self.assertEqual(out, {"rating": None})
        self.assertIsNone(self.state.find_book(1)["personalRating"])
        self.assertIsNone(self.service.catalog_book(1, {})["rating"])
        for bad in (0, 6, "4", True):
            with self.assertRaises(BridgeError) as ctx:
                self.service.catalog_set_rating(1, {"rating": bad})
            self.assertEqual(ctx.exception.status, 400)

    def test_manifest_pagination_and_restart(self):
        manifest_version = self.store.get_meta("library_version")
        first = self.service.catalog_manifest({"size": "2"})
        self.assertEqual([i["id"] for i in first["items"]], [1, 2])
        self.assertTrue(first["hasNext"])
        self.assertTrue(first["nextCursor"])
        self.assertEqual(first["manifestVersion"], manifest_version)
        self.assertFalse(first["restartRequired"])
        item = first["items"][0]
        self.assertEqual(item["title"], "Dune")
        self.assertEqual(item["formats"], ["epub"])
        f = item["files"][0]
        self.assertEqual(f["id"], 10)
        self.assertEqual(f["format"], "epub")
        self.assertEqual(f["role"], "primary")
        self.assertEqual(f["sizeBytes"], len(self.contents[1]))
        self.assertEqual(f["fileHash"], partial_md5_bytes(self.contents[1]))
        self.assertEqual(f["devicePath"], "Dune.epub")
        second = self.service.catalog_manifest({"size": "2", "cursor": first["nextCursor"]})
        self.assertEqual([i["id"] for i in second["items"]], [3, 4])
        third = self.service.catalog_manifest({"size": "2", "cursor": second["nextCursor"]})
        self.assertEqual([i["id"] for i in third["items"]], [6, 5])
        self.assertFalse(third["hasNext"])
        self.assertIsNone(third["nextCursor"])

        # ids, filtros y author/series funcionan sobre el manifiesto
        out = self.service.catalog_manifest({"ids": "5,2", "size": "5"})
        self.assertEqual([i["id"] for i in out["items"]], [2, 5])
        self.assertFalse(out["hasNext"])
        out = self.service.catalog_manifest({"format": "pdf", "size": "5"})
        self.assertEqual([i["id"] for i in out["items"]], [6])
        out = self.service.catalog_manifest({"author": "Frank Herbert", "size": "5"})
        self.assertEqual([i["id"] for i in out["items"]], [1, 2])
        out = self.service.catalog_manifest({"series": "Dune", "size": "5"})
        self.assertEqual([i["id"] for i in out["items"]], [1, 2])

        # El cursor queda ligado a la consulta: otra consulta pide reiniciar.
        other = self.service.catalog_manifest({"size": "2", "cursor": first["nextCursor"], "format": "epub"})
        self.assertTrue(other["restartRequired"])
        self.assertEqual(other["items"], [])
        other = self.service.catalog_manifest({"size": "2", "cursor": first["nextCursor"], "author": "Frank Herbert"})
        self.assertTrue(other["restartRequired"])
        # La instantánea ordenada también: si cambia la membresía de la consulta
        # sin cambiar library_version, el cursor viejo reinicia.
        reading = self.service.catalog_manifest({"readStatus": "reading", "size": "1"})
        self.assertEqual([i["id"] for i in reading["items"]], [1])
        self.assertTrue(reading["hasNext"])
        self.service.catalog_set_read_status(4, {"status": "unread"})
        stale_filter = self.service.catalog_manifest({
            "readStatus": "reading", "size": "1", "cursor": reading["nextCursor"]})
        self.assertTrue(stale_filter["restartRequired"])
        fresh = self.service.catalog_manifest({"readStatus": "reading", "size": "1"})
        self.assertEqual([i["id"] for i in fresh["items"]], [1])
        self.assertFalse(fresh["hasNext"])
        self.assertFalse(fresh["restartRequired"])
        self.assertEqual(fresh["manifestVersion"], manifest_version)
        # Un cursor de la versión anterior (sin firma ni instantánea) reinicia.
        legacy_cursor = base64.urlsafe_b64encode(
            json.dumps({"v": manifest_version, "o": 2}).encode("utf-8")
        ).decode("ascii").rstrip("=")
        legacy = self.service.catalog_manifest({"cursor": legacy_cursor, "size": "2"})
        self.assertTrue(legacy["restartRequired"])
        self.assertEqual(legacy["items"], [])

        bad = self.service.catalog_manifest({"cursor": "no-es-cursor"})
        self.assertTrue(bad["restartRequired"])
        self.assertEqual(bad["items"], [])
        self.assertEqual(bad["manifestVersion"], manifest_version)
        self.store.set_meta("library_version", "lv-otra")
        stale = self.service.catalog_manifest({"cursor": first["nextCursor"], "size": "2"})
        self.assertTrue(stale["restartRequired"])
        self.assertEqual(stale["manifestVersion"], "lv-otra")
        self.assertEqual(stale["items"], [])

    def test_manifest_and_detail_only_expose_primary_file(self):
        book = self.state.find_book(1)
        book["alternativeFormats"] = [{
            "id": 110, "bookId": 1, "fileName": "Dune.pdf", "filePath": "/books/Dune.pdf",
            "bookType": "PDF", "extension": "pdf", "fileSizeKb": 3,
        }]
        manifest = self.service.catalog_manifest({"ids": "1", "size": "5"})
        self.assertFalse(manifest["restartRequired"])
        self.assertEqual([i["id"] for i in manifest["items"]], [1])
        files = manifest["items"][0]["files"]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["id"], 10)
        self.assertEqual(files[0]["format"], "epub")
        self.assertEqual(files[0]["role"], "primary")
        self.assertEqual(files[0]["sizeBytes"], len(self.contents[1]))
        self.assertEqual(files[0]["fileHash"], partial_md5_bytes(self.contents[1]))
        detail = self.service.catalog_book(1, {})
        self.assertEqual([f["id"] for f in detail["files"]], [10])
        # El formato alternativo sigue en metadatos, pero no se ofrece como archivo.
        self.assertEqual(detail["formats"], ["epub", "pdf"])

    def test_dashboard_and_dashboard_sections(self):
        today = datetime.now(timezone.utc).date().isoformat()
        self.state.days_stats = {
            "rows": [{"day": today, "sessions": 2}],
            "streaks": {"current": 1, "longest": 4, "readingDays": 1},
        }
        dashboard = self.service.catalog_dashboard()
        self.assertEqual(dashboard["displayName"], "Admin")
        self.assertTrue(dashboard["generatedAt"].endswith("Z"))
        self.assertEqual([s["id"] for s in dashboard["continueReading"]], [1, 4])
        self.assertEqual([s["id"] for s in dashboard["finishedThisYear"]], [2])
        self.assertEqual(dashboard["finishedThisYear"][0]["finishedOn"], "2026-11-01")
        self.assertEqual(len(dashboard["discover"]), 6)
        self.assertEqual(dashboard["totalBooks"], 6)
        self.assertEqual(dashboard["bookCount"], 6)
        self.assertEqual(dashboard["browseCounts"], {
            "series": 3, "authors": 4, "collections": 1, "smartScopes": 1,
            "libraries": 1, "inProgress": 2,
        })
        self.assertEqual(dashboard["libraries"], [{"id": 1, "title": "Pruebas"}])
        self.assertEqual(dashboard["readingStreak"], {
            "currentStreak": 1, "longestStreak": 4,
            "lastSevenDays": [False, False, False, False, False, False, True],
        })
        for book in dashboard["continueReading"]:
            self.assertIn("progressPercentage", book)
            self.assertTrue(book["hasCover"])
            self.assertIn("coverVersion", book)

        discover = self.service.catalog_dashboard_discover()
        self.assertEqual({b["id"] for b in discover["discover"]}, {1, 2, 3, 4, 5, 6})

        up = self.service.catalog_dashboard_section("up-next-in-series")
        self.assertEqual(up["section"]["type"], "up-next-in-series")
        self.assertEqual([b["id"] for b in up["section"]["books"]], [1])
        self.service.catalog_set_read_status(3, {"status": "want_to_read"})
        want = self.service.catalog_dashboard_section("want-to-read")
        self.assertEqual(want["section"]["type"], "want-to-read")
        self.assertEqual([b["id"] for b in want["section"]["books"]], [3])
        with self.assertRaises(BridgeError) as ctx:
            self.service.catalog_dashboard_section("inventada")
        self.assertEqual(ctx.exception.status, 404)

    def test_http_catalog_routes_and_binary(self):
        server = BridgeServer(("127.0.0.1", 0), self.service, self.config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}/api/v1/koreader"

        def call(method, path, body=None, headers=None, raw=False):
            data = json.dumps(body).encode() if body is not None else None
            req = urllib.request.Request(
                base + path, data=data, method=method,
                headers=self.ko_headers if headers is None else headers,
            )
            if body is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    payload = r.read()
                    return r.status, (payload if raw else json.loads(payload)), dict(r.headers)
            except urllib.error.HTTPError as e:
                payload = e.read()
                try:
                    parsed = json.loads(payload)
                except ValueError:
                    parsed = payload
                return e.code, parsed, dict(e.headers)

        st, data, _ = call("GET", "/plugin/catalog/root")
        self.assertEqual(st, 200)
        self.assertEqual([s["section"] for s in data["sections"]][0], "continue-reading")
        st, data, _ = call("GET", "/plugin/catalog/books?sort=title&order=asc&page=1&size=2&buckets=1")
        self.assertEqual(st, 200)
        self.assertEqual([i["id"] for i in data["items"]], [1, 2])
        self.assertEqual(data["total"], 6)
        self.assertEqual([b["key"] for b in data["buckets"]], ["D", "E", "L", "M", "P"])
        st, data, _ = call("POST", "/plugin/catalog/books/query",
                           {"sort": "title", "order": "asc", "page": "1", "size": "20",
                            "excludeIds": "1,3"})
        self.assertEqual(st, 200)
        self.assertEqual([i["id"] for i in data["items"]], [2, 4, 6, 5])
        st, data, _ = call("POST", "/plugin/catalog/books/device", {"ids": [1]})
        self.assertEqual(st, 200)
        self.assertEqual(data["items"][0]["titleKey"], "dune")
        st, data, _ = call("GET", "/plugin/catalog/sections/series?size=20")
        self.assertEqual(st, 200)
        self.assertEqual(data["items"][0]["title"], "Dune")
        st, data, _ = call("GET", "/plugin/catalog/books/1?deviceId=d")
        self.assertEqual(st, 200)
        self.assertEqual(data["files"][0]["sizeBytes"], len(self.contents[1]))

        st, body, headers = call("GET", "/plugin/catalog/books/1/thumbnail", raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(body, self.state.thumbnail_bytes)
        self.assertEqual(headers.get("Content-Type"), "image/jpeg")
        st, body, headers = call("GET", "/plugin/catalog/files/10/download", raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(body, self.contents[1])
        self.assertEqual(headers.get("Content-Length"), str(len(self.contents[1])))
        self.assertEqual(headers.get("x-bookbridgegr-file-hash"), partial_md5_bytes(self.contents[1]))
        st, body, headers = call("GET", "/plugin/catalog/authors/1/photo", raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(body, self.state.author_photo_bytes)
        st, data = call("PUT", "/plugin/catalog/books/1/rating", {"rating": 3})[:2]
        self.assertEqual(st, 200)
        self.assertEqual(data, {"rating": 3})
        st, data = call("PUT", "/plugin/catalog/books/1/read-status", {"status": "on_hold"})[:2]
        self.assertEqual(st, 200)
        self.assertEqual(data, {"readStatus": "on_hold"})
        st, data = call("PUT", "/plugin/catalog/books/1/rating", {"rating": None})[:2]
        self.assertEqual(st, 200)
        self.assertEqual(data, {"rating": None})

        st, data, _ = call("GET", "/plugin/catalog/manifest?size=2")
        self.assertEqual(st, 200)
        self.assertEqual([i["id"] for i in data["items"]], [1, 2])
        self.assertTrue(data["hasNext"])
        self.assertTrue(data["nextCursor"])
        st, data, _ = call("GET", "/plugin/catalog/dashboard")
        self.assertEqual(st, 200)
        self.assertEqual([b["id"] for b in data["continueReading"]], [1, 4])
        self.assertIn("browseCounts", data)
        st, data, _ = call("GET", "/plugin/catalog/dashboard/discover")
        self.assertEqual(st, 200)
        self.assertEqual(len(data["discover"]), 6)
        st, data, _ = call("GET", "/plugin/catalog/dashboard/sections/up-next-in-series")
        self.assertEqual(st, 200)
        self.assertEqual(data["section"]["type"], "up-next-in-series")
        self.assertEqual([b["id"] for b in data["section"]["books"]], [1])
        st, _, _ = call("GET", "/plugin/catalog/dashboard/sections/inventada")
        self.assertEqual(st, 404)

        # Página a la que apunta el QR del plugin (sin credenciales): enlaza con Grimmory.
        self.config.grimmory_public_url = "http://grimmory.example:6060"
        import urllib.request as _request
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        with _request.urlopen(origin + "/settings/koreader", timeout=20) as r:
            page = r.read().decode("utf-8")
            self.assertEqual(r.status, 200)
            self.assertIn("text/html", r.headers.get("Content-Type", ""))
            self.assertIn("http://grimmory.example:6060/settings/koreader", page)
            self.assertIn("KOReader", page)
        with _request.urlopen(origin + "/settings/koreader/", timeout=20) as r:
            self.assertEqual(r.status, 200)

        # Sin credenciales no se expone nada.
        st, _, _ = call("GET", "/plugin/catalog/root", headers={})
        self.assertEqual(st, 401)
        st, _, _ = call("GET", "/plugin/catalog/books", headers={})
        self.assertEqual(st, 401)


if __name__ == "__main__":
    unittest.main()
