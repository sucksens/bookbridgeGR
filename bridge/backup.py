"""Copia de seguridad, verificación y restauración del registro SQLite del puente.

Uso:
    python -m bridge.backup backup [--data-dir DIR] [--out ARCHIVO]
    python -m bridge.backup verify ARCHIVO
    python -m bridge.backup restore ARCHIVO [--data-dir DIR] [--yes]
    python -m bridge.backup list [--data-dir DIR]

La copia se hace en caliente con la API de backup de SQLite (segura con el puente
en marcha). La restauración exige parar antes el puente (`docker compose stop bridge`).
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone

DB_NAME = "bridge.sqlite3"


def _db_path(data_dir: str) -> str:
    return os.path.join(data_dir, DB_NAME)


def verify_database(path: str) -> tuple[bool, str]:
    if not os.path.isfile(path):
        return False, "el archivo no existe"
    try:
        conn = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
    except sqlite3.Error as err:
        return False, str(err)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return (bool(row) and str(row[0]).lower() == "ok"), str(row[0]) if row else "sin resultado"
    except sqlite3.Error as err:
        return False, str(err)
    finally:
        conn.close()


def backup_database(db_path: str, dest: str | None = None, data_dir: str | None = None) -> str:
    if not os.path.isfile(db_path):
        raise FileNotFoundError(f"no existe la base de datos: {db_path}")
    if not dest:
        directory = os.path.join(data_dir or os.path.dirname(os.path.abspath(db_path)), "backups")
        os.makedirs(directory, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest = os.path.join(directory, f"bridge-{stamp}.sqlite3")
        counter = 1
        while os.path.exists(dest):
            dest = os.path.join(directory, f"bridge-{stamp}-{counter}.sqlite3")
            counter += 1
    absolute = os.path.abspath(dest)
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    tmp = absolute + ".tmp"
    try:
        os.remove(tmp)
    except OSError:
        pass
    src = sqlite3.connect(db_path)
    try:
        src.execute("PRAGMA busy_timeout=5000")
        target = sqlite3.connect(tmp)
        try:
            src.backup(target)
            try:
                target.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.Error:
                pass
            check = target.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise RuntimeError("la copia de seguridad no pasó integrity_check")
        finally:
            target.close()
    finally:
        src.close()
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, absolute)
    return absolute


def restore_database(backup_path: str, db_path: str, confirm: bool = False) -> str:
    ok, detail = verify_database(backup_path)
    if not ok:
        raise RuntimeError(f"la copia de seguridad no es válida: {detail}")
    if not confirm:
        raise RuntimeError("restauración no confirmada: pasa --yes para sobrescribir el registro")
    db_path = os.path.abspath(db_path)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    saved = None
    if os.path.exists(db_path):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        saved = f"{db_path}.pre-restore-{stamp}"
        shutil.copy2(db_path, saved)
        for suffix in ("-wal", "-shm"):
            try:
                os.remove(db_path + suffix)
            except OSError:
                pass
    tmp = db_path + ".restore.tmp"
    shutil.copy2(backup_path, tmp)
    os.replace(tmp, db_path)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    return saved or ""


def mark_backup(db_path: str, dest: str) -> None:
    """Anota la copia en el registro (para que /healthz muestre el último backup)."""
    try:
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
            ).fetchone()
            if not exists:
                return
            now = datetime.now(timezone.utc)
            rows = {
                "last_backup_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "last_backup_epoch": str(int(time.time())),
                "last_backup_file": os.path.basename(dest),
            }
            for key, value in rows.items():
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


def list_backups(data_dir: str) -> list[str]:
    directory = os.path.join(data_dir, "backups")
    try:
        names = [n for n in os.listdir(directory)
                 if n.startswith("bridge-") and n.endswith(".sqlite3")]
    except OSError:
        return []
    return [os.path.join(directory, n) for n in sorted(names)]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bridge.backup")
    parser.add_argument("--data-dir", default=os.environ.get("BRIDGE_DATA_DIR", "data"))
    sub = parser.add_subparsers(dest="command", required=True)
    p_backup = sub.add_parser("backup", help="copia el registro en caliente")
    p_backup.add_argument("--out", default="")
    p_verify = sub.add_parser("verify", help="comprueba la integridad de una copia")
    p_verify.add_argument("file")
    p_restore = sub.add_parser("restore", help="restaura una copia (para antes el puente)")
    p_restore.add_argument("file")
    p_restore.add_argument("--yes", action="store_true")
    sub.add_parser("list", help="lista las copias del directorio de backups")
    args = parser.parse_args(argv)

    db_path = _db_path(args.data_dir)
    try:
        if args.command == "backup":
            dest = backup_database(db_path, args.out or None, args.data_dir)
            mark_backup(db_path, dest)
            print(dest)
            return 0
        if args.command == "verify":
            ok, detail = verify_database(args.file)
            print(("OK: " if ok else "ERROR: ") + detail)
            return 0 if ok else 1
        if args.command == "restore":
            if not args.yes:
                print("La restauración sobrescribe el registro. Pasa --yes y para antes el puente.",
                      file=sys.stderr)
                return 2
            saved = restore_database(args.file, db_path, confirm=True)
            print(f"restaurado {args.file} -> {db_path}" + (f" (copia previa: {saved})" if saved else ""))
            return 0
        if args.command == "list":
            for path in list_backups(args.data_dir):
                print(path)
            return 0
    except Exception as err:  # noqa: BLE001
        print(f"Error: {err}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
