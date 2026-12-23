"""Pruebas del conversor xpointer de KOReader <-> CFI de EPUB."""
from __future__ import annotations

import unittest

from bridge.epubcfi import (
    EpubBook, EpubError, cfi_to_xpointers, load_epub_bytes, xpointer_to_cfi,
)
from bridge.tests.epub_fixture import make_epub


class EpubCfiTests(unittest.TestCase):
    def setUp(self):
        self.book = load_epub_bytes(make_epub())

    def test_point_with_text_offset(self):
        xp = "/body/DocFragment[1]/body/div/p[1]/text().6"
        cfi = xpointer_to_cfi(self.book, xp)
        self.assertEqual(cfi, "epubcfi(/6/2!/4/2/2:6)")
        self.assertEqual(cfi_to_xpointers(self.book, cfi), (xp, xp))

    def test_element_without_offset_and_body(self):
        xp = "/body/DocFragment[2]/body/section/p[2]"
        cfi = xpointer_to_cfi(self.book, xp)
        self.assertEqual(cfi, "epubcfi(/6/4!/4/2/4)")
        self.assertEqual(cfi_to_xpointers(self.book, cfi), (xp, xp))

        body_cfi = xpointer_to_cfi(self.book, "/body/DocFragment[1]/body")
        self.assertEqual(body_cfi, "epubcfi(/6/2!/4)")
        self.assertEqual(cfi_to_xpointers(self.book, body_cfi),
                         ("/body/DocFragment[1]/body", "/body/DocFragment[1]/body"))

    def test_range_same_element(self):
        start = "/body/DocFragment[1]/body/div/p[1]/text().6"
        end = "/body/DocFragment[1]/body/div/p[1]/text().15"
        cfi = xpointer_to_cfi(self.book, start, end)
        self.assertEqual(cfi, "epubcfi(/6/2!/4/2,/2:6,/2:15)")
        self.assertEqual(cfi_to_xpointers(self.book, cfi), (start, end))

    def test_range_different_elements(self):
        start = "/body/DocFragment[1]/body/div/p[1]/text().3"
        end = "/body/DocFragment[1]/body/div/p[2]/text().5"
        cfi = xpointer_to_cfi(self.book, start, end)
        self.assertEqual(cfi, "epubcfi(/6/2!/4/2,/2:3,/4:5)")
        self.assertEqual(cfi_to_xpointers(self.book, cfi), (start, end))

    def test_range_across_spines_legacy_and_inline(self):
        with self.assertRaises(EpubError):
            xpointer_to_cfi(
                self.book,
                "/body/DocFragment[1]/body/div/p[1]/text().0",
                "/body/DocFragment[2]/body/section/p[1]/text().1",
            )
        # Forma heredada de dos tramos completos.
        legacy = "epubcfi(/6/2!/4/2/2:3,/4/2/4:5)"
        self.assertEqual(cfi_to_xpointers(self.book, legacy), (
            "/body/DocFragment[1]/body/div/p[1]/text().3",
            "/body/DocFragment[1]/body/div/p[2]/text().5",
        ))
        # Desplazamiento dentro de un <em>: el xpointer apunta al párrafo.
        back = cfi_to_xpointers(self.book, "epubcfi(/6/2!/4/2/4:2)")
        self.assertEqual(back, (
            "/body/DocFragment[1]/body/div/p[2]/text().2",
            "/body/DocFragment[1]/body/div/p[2]/text().2",
        ))

    def test_cfi_with_body_step_and_assertions(self):
        self.assertEqual(
            cfi_to_xpointers(self.book, "epubcfi(/6/2[ch1]!/4[body01]/2[div01]/4:7)"),
            ("/body/DocFragment[1]/body/div/p[2]/text().7",
             "/body/DocFragment[1]/body/div/p[2]/text().7"),
        )

    def test_nested_index_is_sibling_index_not_global(self):
        # En crengine cada [N] cuenta hermanos del mismo tag bajo su padre;
        # no es el N-ésimo tag del documento entero.
        book = load_epub_bytes(make_epub([
            "<p>Intro</p><div><p>Primero del div</p><p>Segundo del div</p></div>",
        ]))
        xp = "/body/DocFragment[1]/body/div/p[1]/text().4"
        cfi = xpointer_to_cfi(book, xp)
        self.assertEqual(cfi, "epubcfi(/6/2!/4/4/2:4)")
        self.assertEqual(cfi_to_xpointers(book, cfi), (xp, xp))
        # p[2] del div es /4/4/4, no el segundo p global (que también es este,
        # pero el camino debe pasar por div).
        xp2 = "/body/DocFragment[1]/body/div/p[2]"
        self.assertEqual(xpointer_to_cfi(book, xp2), "epubcfi(/6/2!/4/4/4)")
        self.assertEqual(cfi_to_xpointers(book, "epubcfi(/6/2!/4/4/4)"), (xp2, xp2))
        with self.assertRaises(EpubError):
            xpointer_to_cfi(book, "/body/DocFragment[1]/body/div[2]/p[1]")

    def test_invalid_inputs(self):
        with self.assertRaises(EpubError):
            cfi_to_xpointers(self.book, "no-es-cfi")
        with self.assertRaises(EpubError):
            cfi_to_xpointers(self.book, "epubcfi(/6/2!/4/2")
        with self.assertRaises(EpubError):
            cfi_to_xpointers(self.book, "epubcfi(/6/99!/4/2)")
        with self.assertRaises(EpubError):
            xpointer_to_cfi(self.book, "/body/DocFragment[1]/body/div/p[9]")
        with self.assertRaises(EpubError):
            xpointer_to_cfi(self.book, "/body/DocFragment[9]/body", None)
        with self.assertRaises(EpubError):
            xpointer_to_cfi(self.book, "xpointer-raro")
        with self.assertRaises(EpubError):
            EpubBook(b"no es un zip")


if __name__ == "__main__":
    unittest.main()
