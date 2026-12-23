"""Conversor xpointer de KOReader (crengine) <-> CFI de EPUB.

Portado de org.booklore.util.koreader.CfiConverter / CfiParser / EpubCfiService
de Grimmory 3.7.0 (AGPL-3.0). Usa xml.etree en lugar de jsoup; sirve para XHTML
bien formado, que es lo habitual en EPUB.
"""
from __future__ import annotations

import io
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "dfn", "em", "i", "kbd",
    "mark", "q", "rp", "rt", "ruby", "s", "samp", "small", "span", "strong",
    "sub", "sup", "time", "u", "var", "wbr",
}
XPOINTER_PREFIX = "/body/DocFragment["
XPOINTER_BODY_SUFFIX = "]/body"


class EpubError(Exception):
    pass


def _local(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


class Node:
    __slots__ = ("tag", "text", "tail", "children", "parent")

    def __init__(self, tag, text, tail, parent=None):
        self.tag = tag
        self.text = text or ""
        self.tail = tail or ""
        self.children = []
        self.parent = parent


_NAMED_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]+);")
_XML_BUILTINS = {"amp", "lt", "gt", "quot", "apos"}


def _fix_named_entities(text: str) -> str:
    import html
    def repl(m):
        name = m.group(1)
        if name in _XML_BUILTINS:
            return m.group(0)
        value = html.entities.html5.get(name + ";")
        return value if value is not None else m.group(0)
    return _NAMED_ENTITY_RE.sub(repl, text)


def _to_node(elem, parent=None) -> Node:
    node = Node(_local(elem.tag), elem.text, elem.tail, parent)
    for child in list(elem):
        if not isinstance(child.tag, str):
            continue
        node.children.append(_to_node(child, node))
    return node


def _find_first(node: Node, tag: str):
    if node.tag == tag:
        return node
    for child in node.children:
        found = _find_first(child, tag)
        if found:
            return found
    return None


class EpubBook:
    def __init__(self, data: bytes):
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as err:
            raise EpubError(f"EPUB inválido: {err}")
        names = set(self._zip.namelist())
        try:
            container = self._zip.read("META-INF/container.xml").decode("utf-8", "replace")
            croot = ET.fromstring(container)
        except Exception as err:  # noqa: BLE001
            raise EpubError(f"EPUB sin container.xml legible: {err}")
        rootfile = self._find_by_tag(croot, "rootfile")
        if rootfile is None or not rootfile.attrib.get("full-path"):
            raise EpubError("EPUB sin rootfile en container.xml")
        opf_path = urllib.parse.unquote(rootfile.attrib["full-path"])
        if opf_path not in names:
            raise EpubError(f"EPUB sin OPF en {opf_path}")
        opf_dir = posixpath.dirname(opf_path)
        raw_opf = self._zip.read(opf_path).decode("utf-8", "replace")
        try:
            opf = ET.fromstring(raw_opf)
        except ET.ParseError:
            opf = ET.fromstring(_fix_named_entities(raw_opf))
        manifest, spine = {}, []
        for el in opf.iter():
            tag = _local(el.tag)
            if tag == "item" and el.attrib.get("id") and el.attrib.get("href"):
                manifest[el.attrib["id"]] = el.attrib["href"]
            elif tag == "itemref" and el.attrib.get("idref"):
                spine.append(el.attrib["idref"])
        self.spine_hrefs = []
        for idref in spine:
            href = manifest.get(idref)
            if not href:
                continue
            path = posixpath.normpath(posixpath.join(opf_dir, urllib.parse.unquote(href)))
            self.spine_hrefs.append(path.lstrip("./"))
        if not self.spine_hrefs:
            raise EpubError("EPUB sin spine")
        self._docs = {}

    @staticmethod
    def _find_by_tag(elem, tag):
        for el in elem.iter():
            if _local(el.tag) == tag:
                return el
        return None

    def spine_count(self) -> int:
        return len(self.spine_hrefs)

    def spine_document(self, index: int):
        if index < 0 or index >= len(self.spine_hrefs):
            raise EpubError(f"spine {index} fuera de rango (0..{len(self.spine_hrefs) - 1})")
        if index not in self._docs:
            path = self.spine_hrefs[index]
            try:
                raw = self._zip.read(path).decode("utf-8", "replace")
            except KeyError:
                raise EpubError(f"falta el recurso {path} en el EPUB")
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                try:
                    root = ET.fromstring(_fix_named_entities(raw))
                except ET.ParseError as err:
                    raise EpubError(f"XHTML inválido en {path}: {err}")
            dom = _to_node(root)
            body = _find_first(dom, "body")
            if body is None:
                raise EpubError(f"sin <body> en {path}")
            self._docs[index] = (body, dom)
        return self._docs[index]


def _collect_text(node: Node, out: list):
    if node.text:
        out.append(node.text)
    for child in node.children:
        _collect_text(child, out)
        if child.tail:
            out.append(child.tail)


def _get_elements_by_tag(root: Node, tag: str):
    out = []
    tag = tag.lower()
    def walk(node):
        if node.tag == tag:
            out.append(node)
        for child in node.children:
            walk(child)
    walk(root)
    return out


class _TagRef:
    __slots__ = ("tag", "index")

    def __init__(self, segment: str):
        bracket = segment.find("[")
        if bracket >= 0:
            close = segment.find("]", bracket)
            num = segment[bracket + 1: close if close >= 0 else len(segment)]
            self.tag = segment[:bracket]
            try:
                self.index = int(num) - 1
            except ValueError:
                raise EpubError(f"segmento xpointer inválido: {segment}")
        else:
            self.tag = segment
            self.index = -1


class SpineConverter:
    def __init__(self, book: EpubBook, spine_index: int):
        self.book = book
        self.spine_index = spine_index
        self.body, self.html_root = book.spine_document(spine_index)

    # ---- CFI -> XPointer
    def cfi_to_xpointer(self, steps, offset):
        node = self.body
        for position, _id in steps:
            idx = position // 2 - 1
            children = node.children
            if idx < 0 or idx >= len(children):
                break
            node = children[idx]
        if offset is not None:
            return self._map_character_offset(node, offset)
        return self._element_to_xpointer(node)

    def _map_character_offset(self, element: Node, offset: int) -> str:
        fragments = []
        _collect_text(element, fragments)
        accumulated = 0
        local_offset = 0
        located = False
        for fragment in fragments:
            if accumulated + len(fragment) >= offset:
                local_offset = offset - accumulated
                located = True
                break
            accumulated += len(fragment)
        if not located:
            return self._element_to_xpointer(element)
        block = element
        while block is not None and block.tag in INLINE_TAGS:
            if block.parent is None:
                break
            block = block.parent
        return self._element_to_xpointer(block or element) + f"/text().{local_offset}"

    def _element_to_xpointer(self, target: Node) -> str:
        segments = []
        cur = target
        html_root = self.body.parent
        while cur is not None and cur is not html_root:
            parent = cur.parent
            if parent is None:
                break
            same_before = 0
            same_total = 0
            for sibling in parent.children:
                if sibling.tag == cur.tag:
                    if sibling is cur:
                        same_before = same_total
                    same_total += 1
            segments.insert(0, cur.tag if same_total == 1 else f"{cur.tag}[{same_before + 1}]")
            cur = parent
        if segments and segments[0].startswith("body"):
            segments.pop(0)
        suffix = "/" + "/".join(segments) if segments else ""
        return f"/body/DocFragment[{self.spine_index + 1}]/body{suffix}"

    # ---- XPointer -> CFI
    def xpointer_to_cfi(self, start: str, end: str | None = None) -> str:
        element, offset = self._decompose_xpointer(start)
        start_steps = self._dom_to_cfi_steps(element)
        start_path = _format_content_path(start_steps, offset)
        if not end:
            return self._wrap_cfi(start_path)
        end_element, end_offset = self._decompose_xpointer(end)
        end_steps = self._dom_to_cfi_steps(end_element)
        end_path = _format_content_path(end_steps, end_offset)
        if start_path == end_path:
            return self._wrap_cfi(start_path)
        # CFI de rango estándar (P,S,E): prefijo común, tramo inicial, tramo final.
        prefix = 0
        while (prefix < len(start_steps) and prefix < len(end_steps)
               and start_steps[prefix][0] == end_steps[prefix][0]):
            prefix += 1
        # Si ambos extremos caen en el mismo elemento, el prefijo común es su
        # padre y cada tramo lleva el paso del elemento con su desplazamiento.
        if prefix == len(start_steps) and prefix == len(end_steps):
            prefix = max(0, prefix - 1)
        # Un tramo sin pasos ni desplazamiento (extremo en un elemento sin
        # text().N) se quedaría vacío: se retrocede un paso para que lo lleve.
        if prefix > 0 and prefix == len(start_steps) and offset is None:
            prefix -= 1
        if prefix > 0 and prefix == len(end_steps) and end_offset is None:
            prefix -= 1
        shared = start_steps[:prefix]
        start_part = _format_content_path(start_steps[prefix:], offset)
        end_part = _format_content_path(end_steps[prefix:], end_offset)
        return self._wrap_cfi(f"{_format_steps(shared)},{start_part},{end_part}")

    def _decompose_xpointer(self, xpointer: str):
        offset = None
        path = xpointer.strip()
        marker = path.find("/text().")
        if marker >= 0:
            digits = path[marker + len("/text()."):]
            try:
                offset = int(digits)
            except ValueError:
                raise EpubError(f"offset de texto inválido en {xpointer}")
            path = path[:marker]
        element = self._locate_xpointer_element(path)
        return element, offset

    def _locate_xpointer_element(self, path: str) -> Node:
        body_start = path.find(XPOINTER_BODY_SUFFIX)
        if body_start < 0:
            raise EpubError(f"xpointer sin DocFragment: {path}")
        element_path = path[body_start + len(XPOINTER_BODY_SUFFIX):]
        if not element_path:
            return self.body
        segments = [s for s in element_path.split("/") if s]
        if not segments:
            return self.body
        return self._walk_hierarchical(self.body, segments)

    @staticmethod
    def _walk_hierarchical(root: Node, segments) -> Node:
        current = root
        for segment in segments:
            ref = _TagRef(segment)
            target_idx = max(ref.index, 0)
            match_count = 0
            found = None
            for child in current.children:
                if child.tag.lower() == ref.tag.lower():
                    if match_count == target_idx:
                        found = child
                        break
                    match_count += 1
            if found is None:
                raise EpubError(f"no se encuentra hijo {ref.tag}[{target_idx + 1}]")
            current = found
        return current

    def _dom_to_cfi_steps(self, element: Node):
        steps = []
        cur = element
        while cur is not None and cur.tag.lower() != "body":
            parent = cur.parent
            if parent is None:
                break
            ordinal = 0
            for sibling in parent.children:
                ordinal += 1
                if sibling is cur:
                    break
            steps.insert(0, (ordinal * 2, None))
            cur = parent
        steps.insert(0, (4, None))
        return steps

    def _wrap_cfi(self, content_path: str) -> str:
        spine_step = (self.spine_index + 1) * 2
        return f"epubcfi(/6/{spine_step}!{content_path})"


def _format_steps(steps):
    return "".join(f"/{position}" + (f"[{ident}]" if ident else "") for position, ident in steps)


def _format_content_path(steps, offset):
    text = _format_steps(steps)
    if offset is not None:
        text += f":{offset}"
    return text


def _parse_cfi(cfi: str):
    if not cfi:
        raise EpubError("CFI vacío")
    inner = cfi.strip()
    if not (inner.startswith("epubcfi(") and inner.endswith(")")):
        raise EpubError(f"no es un epubcfi(): {cfi}")
    inner = inner[len("epubcfi("):-1]
    bang = inner.find("!")
    if bang < 0:
        raise EpubError(f"CFI sin '!': {cfi}")
    base, after = inner[:bang], inner[bang + 1:]
    tokens = base.split("/")
    if len(tokens) < 3:
        raise EpubError(f"CFI sin spine: {cfi}")
    spine_token = tokens[2]
    bracket = spine_token.find("[")
    if bracket >= 0:
        spine_token = spine_token[:bracket]
    try:
        spine_position = int(spine_token)
    except ValueError:
        raise EpubError(f"CFI con spine no numérico: {cfi}")
    spine_index = (spine_position - 2) // 2

    first = after.find(",")
    if first < 0:
        steps, offset = _parse_segment(after)
        return spine_index, _strip_body_step(steps), offset, None, None
    second = after.find(",", first + 1)
    if second < 0:
        # Forma heredada de dos tramos completos (start,end) que emitía el
        # CfiConverter de Grimmory al convertir un rango.
        start_steps, start_offset = _parse_segment(after[:first])
        end_steps, end_offset = _parse_segment(after[first + 1:])
        return (spine_index, _strip_body_step(start_steps), start_offset,
                _strip_body_step(end_steps), end_offset)
    shared_steps, _ = _parse_segment(after[:first])
    start_steps, start_offset = _parse_segment(after[first + 1:second])
    end_steps, end_offset = _parse_segment(after[second + 1:])
    return (spine_index, _strip_body_step(shared_steps + start_steps), start_offset,
            _strip_body_step(shared_steps + end_steps), end_offset)


def _strip_body_step(steps):
    """El /4 inicial apunta al propio body; el recorrido ya parte de él."""
    if steps and steps[0][0] == 4:
        return steps[1:]
    return steps


def _parse_segment(segment: str):
    offset = None
    path = segment
    last_colon = segment.rfind(":")
    if last_colon >= 0:
        after = segment[last_colon + 1:]
        bracket = after.find("[")
        num = after[:bracket] if bracket >= 0 else after
        try:
            offset = int(num)
            path = segment[:last_colon]
        except ValueError:
            offset = None
    steps = []
    for token in path.split("/"):
        if not token:
            continue
        ident = None
        num_str = token
        open_bracket = token.find("[")
        if open_bracket >= 0:
            close = token.find("]", open_bracket)
            if close > open_bracket:
                ident = token[open_bracket + 1:close]
            num_str = token[:open_bracket]
        try:
            steps.append((int(num_str), ident))
        except ValueError:
            raise EpubError(f"paso CFI inválido: {token}")
    return steps, offset


def extract_xpointer_spine(xpointer: str) -> int:
    if not isinstance(xpointer, str) or not xpointer.startswith(XPOINTER_PREFIX):
        raise EpubError(f"xpointer inválido: {xpointer}")
    open_i = xpointer.find("[", len(XPOINTER_PREFIX) - 1)
    close_i = xpointer.find("]", open_i)
    if open_i < 0 or close_i < 0:
        raise EpubError(f"xpointer sin DocFragment: {xpointer}")
    try:
        return int(xpointer[open_i + 1:close_i]) - 1
    except ValueError:
        raise EpubError(f"DocFragment no numérico: {xpointer}")


def xpointer_to_cfi(book: EpubBook, start: str, end: str | None = None) -> str:
    spine = extract_xpointer_spine(start)
    if end:
        if extract_xpointer_spine(end) != spine:
            raise EpubError("los dos xpointers de un rango deben estar en el mismo DocFragment")
    converter = SpineConverter(book, spine)
    return converter.xpointer_to_cfi(start, end)


def cfi_to_xpointers(book: EpubBook, cfi: str):
    spine, start_steps, start_offset, end_steps, end_offset = _parse_cfi(cfi)
    converter = SpineConverter(book, spine)
    pos0 = converter.cfi_to_xpointer(start_steps, start_offset)
    pos1 = converter.cfi_to_xpointer(end_steps, end_offset) if end_steps is not None else pos0
    return pos0, pos1


def load_epub_file(path: str) -> EpubBook:
    try:
        with open(path, "rb") as fh:
            return EpubBook(fh.read())
    except OSError as err:
        raise EpubError(f"No se pudo leer el EPUB {path}: {err}")


def load_epub_bytes(data: bytes) -> EpubBook:
    return EpubBook(data)
