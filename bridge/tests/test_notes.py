"""Pruebas del intercambio de subrayados y marcadores (F3) contra Grimmory falsa."""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest

from bridge.config import Config
from bridge.service import BridgeService
from bridge.store import Store
from bridge.tests.epub_fixture import make_epub
from bridge.tests.fakes import FakeGrimmory

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(REPO, "koreader-plugin", "bookbridgegr.koplugin")
KO_USER, KO_PASS = "koreader", "koreader-secret"
KO_MD5 = hashlib.md5(KO_PASS.encode()).hexdigest()

XP_P1_6 = "/body/DocFragment[1]/body/div/p[1]/text().6"
XP_P1_15 = "/body/DocFragment[1]/body/div/p[1]/text().15"
XP_P1 = "/body/DocFragment[1]/body/div/p[1]"
XP_P2 = "/body/DocFragment[1]/body/div/p[2]"
XP_P2_3 = "/body/DocFragment[1]/body/div/p[2]/text().3"
CFI_RANGE = "epubcfi(/6/2!/4/2,/2:6,/2:15)"
CFI_P1 = "epubcfi(/6/2!/4/2/2)"
CFI_P2 = "epubcfi(/6/2!/4/2/4)"
CFI_P2_3 = "epubcfi(/6/2!/4/2/4:3)"


def note_key(datetime_value, pos0):
    return hashlib.md5(f"{datetime_value}|{pos0}".encode("utf-8")).hexdigest()


class NotesTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeGrimmory().start()
        self.addCleanup(self.fake.stop)
        self.state = self.fake.state
        self.state.add_book(1, "Uno", make_epub())
        self.state.add_book(2, "Pdf", b"%PDF-1.4 documento", book_type="PDF")
        self.config = Config(
            data_dir=self.tmp.name, secret="secreto-de-prueba",
            grimmory_base_url=self.fake.base_url, plugin_dir=PLUGIN_DIR,
            index_ttl_seconds=60, index_refetch_min_seconds=0,
        )
        self.store = Store(os.path.join(self.tmp.name, "bridge.sqlite3"))
        self.addCleanup(self.store.close)
        self.service = BridgeService(self.config, self.store)
        self.service.link(self.fake.base_url, "admin", "admin-password", KO_USER, KO_PASS)
        self.h1 = self.state.hash_of(1)
        self.h2 = self.state.hash_of(2)

    def exchange(self, changes=None, keys=None, keys_complete=True,
                 sidecar_state="known", digest=None):
        book = {"hash": digest or self.h1, "changes": changes or []}
        if keys is not None:
            book["keys"] = keys
        if keys_complete:
            book["keysComplete"] = True
        if sidecar_state is not None:
            book["sidecarState"] = sidecar_state
        result = self.service.annotations_exchange({"books": [book]})
        return result

    def bookmarks_exchange(self, changes=None, keys=None, keys_complete=True,
                           sidecar_state="known", digest=None):
        book = {"hash": digest or self.h1, "changes": changes or []}
        if keys is not None:
            book["keys"] = keys
        if keys_complete:
            book["keysComplete"] = True
        if sidecar_state is not None:
            book["sidecarState"] = sidecar_state
        return self.service.bookmarks_exchange({"books": [book]})

    def ack(self, applied=None, deleted=None, digest=None):
        return self.service.annotations_ack({"books": [{
            "hash": digest or self.h1,
            "applied": applied or [],
            "deleted": deleted or [],
        }]})

    def bm_ack(self, applied=None, deleted=None, digest=None):
        return self.service.bookmarks_ack({"books": [{
            "hash": digest or self.h1,
            "applied": applied or [],
            "deleted": deleted or [],
        }]})


class AnnotationExchangeTests(NotesTestBase):
    def _annotation_change(self, **overrides):
        change = {
            "datetime": "2026-12-23 10:00:00",
            "drawer": "lighten",
            "color": "#ff8800",
            "text": "First paragraph",
            "note": "nota inicial",
            "chapter": "Capítulo 1",
            "pageno": 2,
            "posFormat": "xpointer",
            "pos0": XP_P1_6,
            "pos1": XP_P1_15,
        }
        change.update(overrides)
        return change

    def test_upload_update_delete_roundtrip(self):
        change = self._annotation_change()
        key = note_key(change["datetime"], change["pos0"])
        book = {"hash": self.h1, "changes": [change], "keys": [{"k": key, "dt": change["datetime"]}],
                "keysComplete": True, "sidecarState": "known"}
        result = self.service.annotations_exchange({"books": [book]})
        res = result["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        self.assertEqual(len(self.state.annotations), 1)
        ann = self.state.annotations[0]
        self.assertEqual(ann["bookId"], 1)
        self.assertEqual(ann["cfi"], CFI_RANGE)
        self.assertEqual(ann["text"], "First paragraph")
        self.assertEqual(ann["color"], "#FF8800")
        self.assertEqual(ann["style"], "highlight")
        self.assertEqual(ann["note"], "nota inicial")
        self.assertEqual(ann["chapterTitle"], "Capítulo 1")
        sid = ann["id"]

        # Reenviar lo mismo no duplica ni rebota.
        before = len(self.state.requests)
        # Segunda petición solo con claves (el plugin ya no reenvía el cambio).
        res = self.service.annotations_exchange({"books": [{
            "hash": self.h1, "changes": [], "keys": [{"k": key, "dt": change["datetime"]}],
            "keysComplete": True, "sidecarState": "known"}]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(len(self.state.annotations), 1)
        writes = [r for r in self.state.requests[before:] if r[0] in ("POST", "PUT", "DELETE")]
        self.assertEqual(writes, [])
        self.assertEqual(self.store.get_link(1, "annotation", key)["server_id"], sid)

        # Edición en la web: color/estilo/nota -> llega como edit al dispositivo.
        ann["color"] = "#00ff00"
        ann["style"] = "underline"
        ann["note"] = "nota web"
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.service.annotations_exchange({"books": [{
            "hash": self.h1, "changes": [], "keys": [{"k": key}],
            "keysComplete": True, "sidecarState": "known"}]})["results"][0]
        edits = res["toApply"]["edit"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["serverId"], sid)
        self.assertEqual(edits[0]["datetime"], "2026-12-23 10:00:00")
        self.assertEqual(edits[0]["drawer"], "underscore")
        self.assertEqual(edits[0]["color"], "#00FF00")
        self.assertEqual(edits[0]["note"], "nota web")
        self.assertEqual(edits[0]["pos0"], XP_P1_6)
        self.assertEqual(edits[0]["pos1"], XP_P1_15)
        self.assertEqual(edits[0]["posFormat"], "xpointer")
        self.assertEqual(res["toApply"]["add"], [])
        # Hasta que el dispositivo no acuse verificado, sigue pendiente.
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        self.ack(applied=[{"serverId": sid, "status": "applied", "verified": True,
                           "pos0": XP_P1_6, "pos1": XP_P1_15}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.service.annotations_exchange({"books": [{
            "hash": self.h1, "changes": [], "keys": [{"k": key}],
            "keysComplete": True, "sidecarState": "known"}]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})

        # Edición del dispositivo: estilo, color y nota vacía -> PUT (sin recrear).
        edit = self._annotation_change(drawer="strikeout", color="#00ff00", note=None, datetime=change["datetime"])
        res = self.service.annotations_exchange({"books": [{"hash": self.h1, "changes": [edit],
                                                          "keys": [{"k": key}], "keysComplete": True,
                                                          "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(len(self.state.annotations), 1)
        self.assertEqual(self.state.annotations[0]["id"], sid)
        self.assertEqual(self.state.annotations[0]["style"], "strikethrough")
        self.assertEqual(self.state.annotations[0]["note"], "")
        self.assertEqual(self.state.annotations[0]["chapterTitle"], "Capítulo 1")
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Cambiar el texto obliga a borrar y recrear (Grimmory no edita text/cfi).
        moved = self._annotation_change(text="Texto corregido")
        res = self.service.annotations_exchange({"books": [{"hash": self.h1, "changes": [moved],
                                                          "keys": [{"k": key}], "keysComplete": True,
                                                          "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(len(self.state.annotations), 1)
        self.assertNotEqual(self.state.annotations[0]["id"], sid)
        self.assertEqual(self.state.annotations[0]["text"], "Texto corregido")
        self.assertEqual(self.state.annotations[0]["cfi"], CFI_RANGE)

        # Borrado en el dispositivo: keys completo sin la clave -> DELETE en Grimmory.
        res = self.service.annotations_exchange({"books": [{"hash": self.h1, "changes": [], "keys": [],
                                                          "keysComplete": True, "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(self.state.annotations, [])
        self.assertEqual(self.store.get_link(1, "annotation", key)["deleted"], 2)
        # Túmulo: reenviar la subida vieja no la resucita.
        self.service.annotations_exchange({"books": [{"hash": self.h1, "changes": [change],
                                                     "keys": [{"k": key}], "keysComplete": True,
                                                     "sidecarState": "known"}]})
        self.assertEqual(self.state.annotations, [])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

    def test_server_created_annotation_pull_ack_and_delete(self):
        self.state.annotations.append({
            "id": 50, "userId": 1, "bookId": 1, "cfi": CFI_P2_3,
            "text": "Second", "color": "#abcdef", "style": "squiggly",
            "note": "desde web", "chapterTitle": "Web",
            "createdAt": "2026-12-23T09:30:00.000", "updatedAt": "2026-12-23T09:30:00.000",
        })
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=[], keys_complete=True, sidecar_state="known")["results"][0]
        adds = res["toApply"]["add"]
        self.assertEqual(len(adds), 1)
        entry = adds[0]
        self.assertEqual(entry["serverId"], 50)
        self.assertEqual(entry["datetime"], "2026-12-23 09:30:00")
        self.assertEqual(entry["pos0"], XP_P2_3)
        self.assertEqual(entry["pos1"], XP_P2_3)
        self.assertEqual(entry["posFormat"], "xpointer")
        self.assertEqual(entry["drawer"], "underscore")  # squiggly -> underscore
        self.assertEqual(entry["color"], "#ABCDEF")
        self.assertEqual(entry["text"], "Second")
        self.assertEqual(entry["note"], "desde web")
        self.assertEqual(entry["chapter"], "Web")
        # La nota del subrayado también se espeja en la pestaña Notes.
        self.assertEqual(len(self.state.book_notes), 1)
        self.assertEqual(self.state.book_notes[0]["title"], "Second")
        self.assertEqual(self.state.book_notes[0]["content"], "desde web")

        # Ack sin verificar (sidecar cerrado): no se da por entregada.
        self.ack(applied=[{"serverId": 50, "status": "applied", "verified": False,
                           "pos0": XP_P2_3, "pos1": XP_P2_3}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=[], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(len(res["toApply"]["add"]), 1)

        # Ack verificado con posición corregida: el enlace adopta esa identidad.
        corrected = "/body/DocFragment[1]/body/div/p[2]/text().5"
        self.ack(applied=[{"serverId": 50, "status": "applied", "verified": True,
                           "corrected": True, "pos0": corrected, "pos1": corrected}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        new_key = note_key("2026-12-23 09:30:00", corrected)
        link = self.store.get_link(1, "annotation", new_key)
        self.assertIsNotNone(link)
        self.assertEqual(link["server_id"], 50)
        self.assertIsNone(self.store.get_link(1, "annotation", note_key("2026-12-23 09:30:00", XP_P2_3)))
        res = self.exchange(keys=[{"k": new_key}], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})

        # Borrado en la web: llega como delete con los datos que el plugin busca.
        self.state.annotations = [a for a in self.state.annotations if a["id"] != 50]
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=[{"k": new_key}], keys_complete=True, sidecar_state="known")["results"][0]
        deletes = res["toApply"]["delete"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(deletes[0]["serverId"], 50)
        self.assertEqual(deletes[0]["datetime"], "2026-12-23 09:30:00")
        self.assertEqual(deletes[0]["pos0"], corrected)
        self.assertEqual(deletes[0]["text"], "Second")
        # Se reenvía hasta que el dispositivo lo confirme.
        res = self.exchange(keys=[{"k": new_key}], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(len(res["toApply"]["delete"]), 1)
        self.ack(deleted=[{"serverId": 50, "status": "applied"}])
        res = self.exchange(keys=[{"k": new_key}], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        self.assertEqual(self.store.get_link(1, "annotation", new_key)["deleted"], 2)
        self.assertEqual(self.state.book_notes, [])

    def test_notes_tab_mirror_bidirectional(self):
        change = self._annotation_change()
        key = note_key(change["datetime"], change["pos0"])
        keys = [{"k": key, "dt": change["datetime"]}]
        res = self.exchange(changes=[change], keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(len(self.state.book_notes), 1)
        bn = self.state.book_notes[0]
        self.assertEqual(bn["bookId"], 1)
        self.assertEqual(bn["title"], "First paragraph")
        self.assertEqual(bn["content"], "nota inicial")
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Editar la nota en la web (Notes) -> se adopta en la anotación y llega como edit.
        bn["content"] = "editado en web"
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=keys)["results"][0]
        edits = res["toApply"]["edit"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["note"], "editado en web")
        self.assertEqual(self.state.annotations[0]["note"], "editado en web")
        self.ack(applied=[{"serverId": self.state.annotations[0]["id"], "status": "applied",
                           "verified": True, "pos0": change["pos0"], "pos1": change["pos1"]}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.exchange(keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})

        # Borrar la nota en la web -> se limpia la nota del subrayado (sigue el subrayado).
        self.state.book_notes = []
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=keys)["results"][0]
        edits = res["toApply"]["edit"]
        self.assertEqual(len(edits), 1)
        self.assertNotIn("note", edits[0])
        self.assertEqual(self.state.annotations[0]["note"], "")
        self.ack(applied=[{"serverId": self.state.annotations[0]["id"], "status": "applied",
                           "verified": True, "pos0": change["pos0"], "pos1": change["pos1"]}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.exchange(keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})

        # Nota libre creada en la web (sin subrayado): se ignora, no hay pending.
        self.state.book_notes.append({
            "id": 500, "userId": 1, "bookId": 1, "title": "Suelta",
            "content": "solo web", "createdAt": "2026-12-23T09:00:00",
            "updatedAt": "2026-12-23T09:00:00",
        })
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.exchange(keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual([n["title"] for n in self.state.book_notes], ["Suelta"])

        # El dispositivo vuelve a poner nota -> se recrea el espejo en Notes.
        with_note = self._annotation_change(note="nueva nota")
        res = self.exchange(changes=[with_note], keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        mirrored = [n for n in self.state.book_notes if n["id"] != 500]
        self.assertEqual(len(mirrored), 1)
        self.assertEqual(mirrored[0]["content"], "nueva nota")
        self.assertEqual(mirrored[0]["title"], "First paragraph")
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Borrar la nota desde el dispositivo borra el espejo; la nota libre sigue.
        cleared = self._annotation_change(note=None)
        res = self.exchange(changes=[cleared], keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual([n["id"] for n in self.state.book_notes], [500])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Enlace antiguo sin espejo: pendientes lo detecta y el intercambio lo crea.
        with_note2 = self._annotation_change(note="backfill")
        self.exchange(changes=[with_note2], keys=keys)
        link = self.store.get_link(1, "annotation", key)
        link["book_note_id"] = None
        link["mirror_content"] = None
        self.store.save_link(link)
        self.state.book_notes = [n for n in self.state.book_notes if n["id"] == 500]
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=keys)["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        mirrored = [n for n in self.state.book_notes if n["id"] != 500]
        self.assertEqual(len(mirrored), 1)
        self.assertEqual(mirrored[0]["content"], "backfill")
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

    def test_new_sidecar_does_not_delete_server_annotations(self):
        self.state.annotations.append({
            "id": 70, "userId": 1, "bookId": 1, "cfi": CFI_P1,
            "text": "First paragraph", "color": "#FFFF00", "style": "highlight",
            "note": None, "chapterTitle": None,
            "createdAt": "2026-12-23T08:00:00", "updatedAt": "2026-12-23T08:00:00",
        })
        res = self.exchange(keys=[], keys_complete=True, sidecar_state="new")["results"][0]
        self.assertEqual([a["id"] for a in self.state.annotations], [70])
        self.assertEqual(len(res["toApply"]["add"]), 1)
        self.assertEqual(res["toApply"]["delete"], [])
        self.assertEqual(res["toApply"]["edit"], [])

    def test_sidecar_edit_acks_unverified_and_incompatible_pdf(self):
        self.state.annotations.append({
            "id": 80, "userId": 1, "bookId": 1, "cfi": "epubcfi(/6/2!/4/2/2:6)",
            "text": "First paragraph", "color": "#FFFF00", "style": "highlight",
            "note": "n", "chapterTitle": "c",
            "createdAt": "2026-12-23T08:00:00", "updatedAt": "2026-12-23T08:00:00",
        })
        res = self.exchange(keys=[], keys_complete=True, sidecar_state="known")["results"][0]
        key = note_key("2026-12-23 08:00:00", XP_P1_6)
        self.assertEqual(res["toApply"]["add"][0]["pos0"], XP_P1_6)
        self.assertEqual(res["toApply"]["add"][0]["note"], "n")
        # Sidecar cerrado: aplica sin verificar; el servidor sigue sin darlo por confirmado.
        self.ack(applied=[{"serverId": 80, "status": "applied", "verified": False,
                           "pos0": XP_P1_6, "pos1": XP_P1_6}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        # Edición web mientras tanto: llega como add (aún no había acuse verificado).
        self.state.annotations[0]["note"] = "n2"
        res = self.exchange(keys=[], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(len(res["toApply"]["add"]), 1)
        self.assertEqual(res["toApply"]["add"][0]["note"], "n2")
        self.assertEqual(res["toApply"]["edit"], [])
        self.ack(applied=[{"serverId": 80, "status": "applied", "verified": False,
                           "pos0": XP_P1_6, "pos1": XP_P1_6}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.exchange(keys=[{"k": key}], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(len(res["toApply"]["add"]), 1)
        self.ack(applied=[{"serverId": 80, "status": "applied", "verified": True,
                           "pos0": XP_P1_6, "pos1": XP_P1_6}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.exchange(keys=[{"k": key}], keys_complete=True, sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})

        # PDF fuera de alcance: match-check incompatible y exchange lo declara.
        match = self.service.match_check({"hashes": [self.h1, self.h2]})
        compat = {m["hash"]: m["positionCompatible"] for m in match["matches"]}
        self.assertEqual(compat, {self.h1: True, self.h2: False})
        out = self.service.annotations_exchange({"books": [{"hash": self.h2, "changes": []}]})
        self.assertEqual(out["positionIncompatible"], [self.h2])
        self.assertEqual(out["results"], [])
        out = self.service.bookmarks_exchange({"books": [{"hash": self.h2, "changes": []}]})
        self.assertEqual(out["positionIncompatible"], [self.h2])

    def test_duplicate_cfi_conflict_is_replaced(self):
        # Otra anotación ya ocupa el CFI (sin enlace en el puente): 409 -> se reemplaza.
        self.state.annotations.append({
            "id": 90, "userId": 1, "bookId": 1, "cfi": CFI_RANGE,
            "text": "Vieja", "color": "#FFFF00", "style": "highlight",
            "note": None, "chapterTitle": None,
            "createdAt": "2026-12-23T07:00:00", "updatedAt": "2026-12-23T07:00:00",
        })
        change = self._annotation_change()
        key = note_key(change["datetime"], change["pos0"])
        res = self.exchange(changes=[change], keys=[{"k": key}], keys_complete=True,
                            sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "edit": [], "delete": []})
        self.assertEqual(len(self.state.annotations), 1)
        self.assertEqual(self.state.annotations[0]["text"], "First paragraph")
        self.assertEqual(self.state.annotations[0]["cfi"], CFI_RANGE)


class BookmarkExchangeTests(NotesTestBase):
    def _bookmark_change(self, **overrides):
        change = {
            "datetime": "2026-12-23 11:00:00",
            "pos": XP_P1,
            "pageno": 7,
            "chapter": "Cap 1",
            "note": "mi favorito",
        }
        change.update(overrides)
        return change

    def test_upload_rename_pull_ack_delete(self):
        change = self._bookmark_change()
        key = note_key(change["datetime"], change["pos"])
        book = {"hash": self.h1, "changes": [change], "keys": [{"k": key, "dt": change["datetime"]}],
                "keysComplete": True, "sidecarState": "known"}
        res = self.service.bookmarks_exchange({"books": [book]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})
        self.assertEqual(len(self.state.bookmarks), 1)
        bm = self.state.bookmarks[0]
        sid = bm["id"]
        self.assertEqual(bm["bookId"], 1)
        self.assertEqual(bm["cfi"], CFI_P1)
        self.assertEqual(bm["title"], "mi favorito")
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Reenviar lo mismo no duplica ni hace POST/PUT.
        before = len(self.state.requests)
        res = self.service.bookmarks_exchange({"books": [book]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})
        self.assertEqual(len(self.state.bookmarks), 1)
        writes = [r for r in self.state.requests[before:] if r[0] in ("POST", "PUT", "DELETE")]
        self.assertEqual(writes, [])

        # Renombrar en el dispositivo: PUT de title, mismo id.
        renamed = self._bookmark_change(note="nuevo")
        res = self.service.bookmarks_exchange({"books": [{"hash": self.h1, "changes": [renamed],
                                                        "keys": [{"k": key}], "keysComplete": True,
                                                        "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "delete": []})
        self.assertEqual(len(self.state.bookmarks), 1)
        self.assertEqual(self.state.bookmarks[0]["id"], sid)
        self.assertEqual(self.state.bookmarks[0]["title"], "nuevo")

        # Edición web del título: llega como add con la posición del dispositivo.
        self.state.bookmarks[0]["title"] = "Título web"
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        keys_only = {"hash": self.h1, "changes": [], "keys": [{"k": key}],
                     "keysComplete": True, "sidecarState": "known"}
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        adds = res["toApply"]["add"]
        self.assertEqual(adds, [{"serverId": sid, "pos": XP_P1, "title": "Título web"}])
        self.bm_ack(applied=[{"serverId": sid, "status": "applied", "key": key,
                              "datetime": change["datetime"], "pos": XP_P1}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})

        # Marcador creado en la web: el ack del dispositivo trae su propia identidad.
        self.state.bookmarks.append({
            "id": 50, "userId": 1, "bookId": 1, "cfi": CFI_P2, "positionMs": None,
            "trackIndex": None, "pageNumber": None, "title": "Nuevo web", "color": None,
            "notes": None, "priority": 3,
            "createdAt": "2026-12-23T08:00:00", "updatedAt": "2026-12-23T08:00:00",
        })
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        adds = res["toApply"]["add"]
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["serverId"], 50)
        self.assertEqual(adds[0]["pos"], XP_P2)
        self.assertEqual(adds[0]["title"], "Nuevo web")
        dev_dt = "2026-12-23 12:34:56"
        dev_key = note_key(dev_dt, XP_P2)
        self.bm_ack(applied=[{"serverId": 50, "status": "applied", "key": dev_key,
                              "datetime": dev_dt, "pos": XP_P2}])
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})
        link = self.store.get_link(1, "bookmark", dev_key)
        self.assertIsNotNone(link)
        self.assertEqual(link["server_id"], 50)
        self.assertIsNone(self.store.get_link(1, "bookmark", note_key("2026-12-23 08:00:00", XP_P2)))
        # Con la identidad adoptada, la clave del dispositivo protege el marcador.
        keys = [{"k": key}, {"k": dev_key}]
        res = self.service.bookmarks_exchange({"books": [{"hash": self.h1, "changes": [], "keys": keys,
                                                        "keysComplete": True, "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "delete": []})
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # El dispositivo borra el marcador web (keys sin dev_key) -> DELETE servidor.
        res = self.service.bookmarks_exchange({"books": [{"hash": self.h1, "changes": [],
                                                        "keys": [{"k": key}], "keysComplete": True,
                                                        "sidecarState": "known"}]})
        self.assertEqual(res["results"][0]["toApply"], {"add": [], "delete": []})
        self.assertEqual([b["id"] for b in self.state.bookmarks], [sid])
        self.assertEqual(self.store.get_link(1, "bookmark", dev_key)["deleted"], 2)

        # Borrado en la web del restante: delete con key/datetime y acuse.
        self.state.bookmarks = []
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": [self.h1]})
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        deletes = res["toApply"]["delete"]
        self.assertEqual(deletes, [{"serverId": sid, "key": key, "datetime": change["datetime"]}])
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        self.assertEqual(len(res["toApply"]["delete"]), 1)
        self.bm_ack(deleted=[{"serverId": sid, "status": "applied"}])
        res = self.service.bookmarks_exchange({"books": [keys_only]})["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})
        self.assertEqual(self.service.annotations_pending({"hashes": [self.h1]}), {"pending": []})

        # Túmulo del marcador borrado: no resucita.
        self.service.bookmarks_exchange({"books": [book]})
        self.assertEqual(self.state.bookmarks, [])

    def test_bookmark_title_from_chapter_or_page_and_new_sidecar(self):
        self.state.bookmarks.append({
            "id": 60, "userId": 1, "bookId": 1, "cfi": CFI_P1, "positionMs": None,
            "trackIndex": None, "pageNumber": None, "title": "Cap 1", "color": None,
            "notes": None, "priority": 3,
            "createdAt": "2026-12-23T08:00:00", "updatedAt": "2026-12-23T08:00:00",
        })
        res = self.bookmarks_exchange(keys=[], keys_complete=True, sidecar_state="new")["results"][0]
        self.assertEqual([b["id"] for b in self.state.bookmarks], [60])
        self.assertEqual(len(res["toApply"]["add"]), 1)
        key60 = note_key("2026-12-23 08:00:00", XP_P1)
        self.bm_ack(applied=[{"serverId": 60, "status": "applied", "key": key60,
                              "datetime": "2026-12-23 08:00:00", "pos": XP_P1}])

        # Sin nota ni capítulo: título "page N" o "bookmark".
        c1 = self._bookmark_change(datetime="2026-12-23 12:00:00", pos=XP_P2, note=None,
                                   chapter=None, pageno=9)
        c2 = self._bookmark_change(datetime="2026-12-23 12:00:01", pos=XP_P2_3, note="",
                                   chapter=None, pageno=None)
        keys = [{"k": key60}, {"k": note_key(c1["datetime"], c1["pos"])},
                {"k": note_key(c2["datetime"], c2["pos"])}]
        res = self.bookmarks_exchange(changes=[c1, c2], keys=keys, keys_complete=True,
                                      sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})
        titles = sorted(b["title"] for b in self.state.bookmarks if b["id"] != 60)
        self.assertEqual(titles, ["bookmark", "page 9"])

    def test_note_cleared_on_upload_updates_title_to_chapter(self):
        change = self._bookmark_change()
        key = note_key(change["datetime"], change["pos"])
        self.bookmarks_exchange(changes=[change], keys=[{"k": key}], keys_complete=True,
                                sidecar_state="known")
        self.assertEqual(self.state.bookmarks[0]["title"], "mi favorito")
        cleared = self._bookmark_change(note=None)
        res = self.bookmarks_exchange(changes=[cleared], keys=[{"k": key}], keys_complete=True,
                                      sidecar_state="known")["results"][0]
        self.assertEqual(res["toApply"], {"add": [], "delete": []})
        self.assertEqual(len(self.state.bookmarks), 1)
        self.assertEqual(self.state.bookmarks[0]["title"], "Cap 1")


if __name__ == "__main__":
    unittest.main()
