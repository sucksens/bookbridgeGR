#!/usr/bin/env python3
"""Renombra la bifurcación de BookOrbit a bookbridgeGR.

Uso:
    python tools/rebrand.py [--root koreader-plugin] [--dry-run]

Qué hace (idempotente: ejecutarlo dos veces no cambia nada la segunda):
  * En koreader-plugin/bookorbit.koplugin (salvo LICENSE, NOTICE y
    ADDITIONAL_TERMS.md), koreader-plugin/spec, koreader-plugin/l10n y
    koreader-plugin/tools:
      - protege los tokens que son contrato de red:
            x-bookorbit-*      (cabeceras HTTP)
            bookorbit-web      (centinela del reinicio hecho en la web)
      - sustituye la identidad:
            BookOrbit  -> bookbridgeGR
            bookorbit  -> bookbridgegr
            BOOKORBIT  -> BOOKBRIDGEGR
      - renombra archivos y carpetas cuyo nombre contiene «bookorbit».
  * No toca LICENSE, NOTICE ni ADDITIONAL_TERMS.md (avisos que exige la
    licencia) ni la documentación de procedencia.
"""
from __future__ import annotations

import argparse
import os
import sys

PROTECT_PATTERNS = [
    ("@@WIRE_X_HEADER@@", "x-bookorbit-"),
    ("@@WIRE_WEB_SENTINEL@@", "bookorbit-web"),
]
REPLACEMENTS = [
    ("BookOrbit", "bookbridgeGR"),
    ("bookorbit", "bookbridgegr"),
    ("BOOKORBIT", "BOOKBRIDGEGR"),
]
SKIP_FILES = {"LICENSE", "NOTICE", "ADDITIONAL_TERMS.md"}
BINARY_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".zip"}


def transform_text(text: str) -> tuple[str, int]:
    count = 0
    for placeholder, token in PROTECT_PATTERNS:
        n = text.count(token)
        count += n
        text = text.replace(token, placeholder)
    for old, new in REPLACEMENTS:
        n = text.count(old)
        count += n
        text = text.replace(old, new)
    for placeholder, token in PROTECT_PATTERNS:
        text = text.replace(placeholder, token)
    return text, count


def iter_target_files(root: str):
    source = os.path.join(root, "bookorbit.koplugin")
    target = os.path.join(root, "bookbridgegr.koplugin")
    if os.path.isdir(source):
        dirs_to_scan = [source, os.path.join(root, "spec"), os.path.join(root, "l10n"), os.path.join(root, "tools")]
    elif os.path.isdir(target):
        dirs_to_scan = [target, os.path.join(root, "spec"), os.path.join(root, "l10n"), os.path.join(root, "tools")]
    else:
        sys.exit(f"No existe {source} ni {target}")
    for base_dir in dirs_to_scan:
        if not os.path.isdir(base_dir):
            continue
        for base, dirs, files in os.walk(base_dir):
            dirs[:] = [d for d in dirs if d != ".git"]
            for fn in files:
                if fn in SKIP_FILES:
                    continue
                if os.path.splitext(fn)[1].lower() in BINARY_EXTS:
                    continue
                yield os.path.join(base, fn)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(os.path.dirname(__file__), "..", "koreader-plugin"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    changed_files, changed_count = [], 0
    for path in iter_target_files(root):
        try:
            raw = open(path, "rb").read()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new_text, count = transform_text(text)
        if new_text != text:
            changed_files.append(path)
            changed_count += count
            if not args.dry_run:
                with open(path, "wb") as fh:
                    fh.write(new_text.encode("utf-8"))

    renames = []
    for base, dirs, files in os.walk(root, topdown=False):
        for fn in files:
            if "bookorbit" in fn.lower():
                renames.append((os.path.join(base, fn), os.path.join(base, fn.replace("bookorbit", "bookbridgegr"))))
        for dn in dirs:
            if "bookorbit" in dn.lower():
                renames.append((os.path.join(base, dn), os.path.join(base, dn.replace("bookorbit", "bookbridgegr"))))
    renames.sort(key=lambda p: len(p[0]), reverse=True)
    if not args.dry_run:
        for src, dst in renames:
            os.rename(src, dst)

    print(f"archivos con texto cambiado: {len(changed_files)} (sustituciones: {changed_count})")
    for p in changed_files:
        print("  ", os.path.relpath(p, root))
    print(f"entradas renombradas: {len(renames)}")
    for src, dst in renames[:12]:
        print("  ", os.path.relpath(src, root), "->", os.path.relpath(dst, root))
    if len(renames) > 12:
        print(f"   … y {len(renames) - 12} más")
    if args.dry_run:
        print("(dry-run: no se escribió nada)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
