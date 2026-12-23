"""EPUB mínimo en memoria para las pruebas del conversor y del intercambio."""
from __future__ import annotations

import io
import zipfile

DEFAULT_BODIES = [
    """<div class="chapter">
    <p>First paragraph text here.</p>
    <p>Second <em>para</em> text.</p>
  </div>""",
    """<section><p>Capítulo dos.</p><p>Otra línea.</p></section>""",
]


def make_epub(bodies=None) -> bytes:
    bodies = list(bodies or DEFAULT_BODIES)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles>"
            '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        items = []
        refs = []
        for index in range(1, len(bodies) + 1):
            items.append(
                f'<item id="ch{index}" href="ch{index}.xhtml" media-type="application/xhtml+xml"/>'
            )
            refs.append(f'<itemref idref="ch{index}"/>')
            zf.writestr(
                f"OEBPS/ch{index}.xhtml",
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Capítulo</title></head>'
                f"<body>{bodies[index - 1]}</body></html>",
            )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            f"<manifest>{''.join(items)}</manifest>"
            f"<spine>{''.join(refs)}</spine>"
            "</package>",
        )
    return buf.getvalue()
