"""Catálogo del puente bookbridgeGR (F4–F5) sobre la API de Grimmory 3.7.0."""
from __future__ import annotations

import base64
import hashlib
import json
import random
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from .clock import (
    local_date_of, now_local, parse_iso_datetime, resolve_tz, split_interval_minutes,
)
from .errors import BridgeError
from .grimmory import GrimmoryError, NotLinkedError, partial_md5_bytes

PLUGIN_STATUS_BY_GRIM = {
    "UNSET": "unread",
    "UNREAD": "unread",
    "READING": "reading",
    "RE_READING": "rereading",
    "PARTIALLY_READ": "reading",
    "READ": "read",
    "PAUSED": "on_hold",
    "ABANDONED": "abandoned",
    "WONT_READ": "abandoned",
}
GRIM_STATUS_BY_PLUGIN = {
    "unread": "UNSET",
    "reading": "READING",
    "on_hold": "PAUSED",
    "read": "READ",
    "abandoned": "ABANDONED",
    "rereading": "RE_READING",
    "skimmed": "READ",
    "finished": "READ",
}
READING_STATUSES = {"reading", "rereading", "on_hold"}
FINISHED_STATUSES = {"read", "skimmed", "abandoned"}
SETTABLE_STATUSES = {"unread", "want_to_read", "reading", "on_hold", "read", "abandoned"}
NATURAL_ORDER = {
    "title": "asc", "author": "asc", "series": "asc", "published": "asc",
    "recently_added": "desc", "recently_updated": "desc", "recently_read": "desc",
}
WANT_SHELF_DEFAULT = "Quiero leer"

AUDIOBOOK_TYPES = frozenset({"AUDIOBOOK", "AUDIOBOOKS", "AUDIO"})
AUDIOBOOK_EXTENSIONS = frozenset({
    "mp3", "m4a", "m4b", "aac", "flac", "ogg", "oga", "opus", "wav", "wma", "aiff", "alac",
})


def _int_id(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _file_is_audiobook(file_obj) -> bool:
    if not isinstance(file_obj, dict):
        return False
    kind = str(file_obj.get("bookType") or file_obj.get("fileType") or "").strip().upper()
    if kind in AUDIOBOOK_TYPES:
        return True
    ext = str(file_obj.get("extension") or "").strip().lower().lstrip(".")
    if not ext:
        name = str(file_obj.get("fileName") or file_obj.get("filePath") or "")
        if "." in name:
            ext = name.rsplit(".", 1)[1].strip().lower()
    return ext in AUDIOBOOK_EXTENSIONS


def is_audiobook_book(book) -> bool:
    """True si el libro tiene algún archivo de audio (principal o alternativo)."""
    if not isinstance(book, dict):
        return False
    if _file_is_audiobook(book.get("primaryFile")):
        return True
    for key in ("alternativeFormats", "supplementaryFiles"):
        items = book.get(key)
        if isinstance(items, list) and any(_file_is_audiobook(item) for item in items):
            return True
    return False


def _first(value):
    if isinstance(value, list):
        return value[0] if value else ""
    return value


def _text(params: dict, key: str, default: str = "") -> str:
    value = _first(params.get(key))
    if value is None:
        return default
    return str(value).strip()


def _int(params: dict, key: str, default=None):
    text = _text(params, key)
    if text == "":
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _truthy(value) -> bool:
    value = _first(value)
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _csv_ints(value):
    value = _first(value)
    if isinstance(value, (list, tuple)):
        value = ",".join(str(v) for v in value)
    out = []
    for part in str(value or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


def _fold(text) -> str:
    raw = unicodedata.normalize("NFKD", str(text or ""))
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return " ".join(raw.casefold().split())


def _letter(text) -> str:
    stripped = str(text or "").lstrip()
    if not stripped:
        return "#"
    first = stripped[0]
    if ("a" <= first <= "z") or ("A" <= first <= "Z"):
        return first.upper()
    return "#"


def _series_id(name: str) -> int:
    digest = hashlib.sha1(("series:" + str(name)).encode("utf-8")).hexdigest()
    value = int(digest[:8], 16) & 0x7FFFFFFF
    return value or 1


def _clean_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if float(value).is_integer():
        return int(value)
    return round(float(value), 4)


def _published_year(date_text):
    text = str(date_text or "")
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    return None


def _header(headers, name: str) -> str:
    for key, value in (headers or {}).items():
        if key.lower() == name.lower():
            return str(value)
    return ""


def _bucket_of_status(status: str) -> str:
    if status in READING_STATUSES:
        return "reading"
    if status in FINISHED_STATUSES:
        return "finished"
    return "unread"


def _bucket_of_book(summary: dict) -> str:
    return _bucket_of_status(summary.get("readStatus") or "unread")


class Catalog:
    def __init__(self, service):
        self.service = service
        self.client = service.client
        self.store = service.store
        self.config = service.config
        self._lock = threading.RLock()
        self._cache = {}
        self._load_locks = {}
        self._size_cache = {}
        self._reading_cache = {}

    # ----------------------------------------------------------- utilidades
    def _call(self, fn, *args):
        try:
            return fn(*args)
        except NotLinkedError:
            raise BridgeError(503, "No hay cuenta de Grimmory enlazada")
        except GrimmoryError as err:
            status = err.status if err.status in (400, 404, 409) else 502
            raise BridgeError(status, err.message, err.data)

    def _catalog_ttl(self) -> float:
        try:
            return max(0.0, float(getattr(self.config, "catalog_cache_ttl_seconds", 0.0) or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def invalidate_catalog(self) -> None:
        with self._lock:
            self._cache.clear()

    def invalidate_reading_cache(self) -> None:
        with self._lock:
            self._reading_cache.clear()
            self._cache.pop("books", None)
            self._cache.pop("all_books", None)

    def invalidate_all(self) -> None:
        with self._lock:
            self._cache.clear()
            self._reading_cache.clear()
            self._size_cache.clear()

    def _cached(self, key, loader):
        ttl = self._catalog_ttl()
        if ttl <= 0:
            return loader()
        now = time.monotonic()
        with self._lock:
            item = self._cache.get(key)
            if item is not None and now - item[0] < ttl:
                return item[1]
            load_lock = self._load_locks.get(key)
            if load_lock is None:
                load_lock = threading.Lock()
                self._load_locks[key] = load_lock
        with load_lock:
            now = time.monotonic()
            with self._lock:
                item = self._cache.get(key)
                if item is not None and now - item[0] < ttl:
                    return item[1]
            value = loader()
            with self._lock:
                self._cache[key] = (time.monotonic(), value)
            return value

    def all_books(self):
        def load():
            books = self._call(self.client.list_all_books)
            return tuple(b for b in books
                         if isinstance(b, dict) and isinstance(b.get("id"), int))
        return self._cached("all_books", load)

    def _skip_audiobook_libraries(self) -> bool:
        return bool(getattr(self.config, "skip_audiobook_libraries", True))

    def excluded_library_ids(self, books=None):
        """Bibliotecas que contienen al menos un libro de audio (se ocultan enteras)."""
        if not self._skip_audiobook_libraries():
            return frozenset()
        books = self.all_books() if books is None else books
        excluded = set()
        for book in books:
            if not is_audiobook_book(book):
                continue
            library_id = _int_id(book.get("libraryId"))
            if library_id is not None:
                excluded.add(library_id)
        return frozenset(excluded)

    @staticmethod
    def _book_is_visible(book, excluded) -> bool:
        library_id = _int_id(book.get("libraryId")) if isinstance(book, dict) else None
        return library_id is None or library_id not in excluded

    def _books(self):
        def load():
            all_books = self.all_books()
            excluded = self.excluded_library_ids(all_books)
            if not excluded:
                return all_books
            return tuple(b for b in all_books if self._book_is_visible(b, excluded))
        return self._cached("books", load)

    def index_books(self, fresh: bool = False):
        if fresh:
            raw = self._call(self.client.list_all_books)
            books = tuple(b for b in raw
                          if isinstance(b, dict) and isinstance(b.get("id"), int))
        else:
            books = self.all_books()
        excluded = self.excluded_library_ids(books)
        if not excluded:
            return books
        return tuple(b for b in books if self._book_is_visible(b, excluded))

    def visible_book(self, book_id):
        target = _int_id(book_id)
        if target is None:
            return None
        for book in self._books():
            if int(book["id"]) == target:
                return book
        return None

    def _require_visible_book(self, book_id):
        book = self.visible_book(book_id)
        if not book:
            raise BridgeError(404, "Libro no encontrado")
        return book

    def _authors(self):
        def load():
            authors = self._call(self.client.list_authors)
            used = set()
            for book in self._books():
                meta = book.get("metadata") or {}
                for name in meta.get("authors") or []:
                    used.add(_fold(name))
            return tuple(a for a in authors
                         if isinstance(a, dict) and a.get("name")
                         and _fold(a.get("name")) in used)
        return self._cached("authors", load)

    def _shelves(self):
        def load():
            shelves = self._call(self.client.list_shelves)
            return tuple(s for s in shelves
                         if isinstance(s, dict) and s.get("id") is not None)
        return self._cached("shelves", load)

    def _libraries(self):
        def load():
            libraries = self._call(self.client.list_libraries)
            excluded = self.excluded_library_ids()
            return tuple(l for l in libraries
                         if isinstance(l, dict) and l.get("id") is not None
                         and _int_id(l.get("id")) not in excluded)
        return self._cached("libraries", load)

    def _magic_shelves(self):
        def load():
            scopes = self._call(self.client.list_magic_shelves)
            return tuple(s for s in scopes
                         if isinstance(s, dict) and s.get("id") is not None)
        return self._cached("magic_shelves", load)

    def _shelf_ids(self, shelf_id: int):
        sid = int(shelf_id)
        return self._cached(("shelf_ids", sid),
                            lambda: frozenset(self._call(self.client.shelf_book_ids, sid)))

    def _magic_ids(self, scope_id: int):
        sid = int(scope_id)
        return self._cached(("magic_ids", sid),
                            lambda: frozenset(self._call(self.client.magic_shelf_book_ids, sid)))

    def _want_shelf_name(self) -> str:
        return str(getattr(self.config, "want_to_read_shelf", "") or WANT_SHELF_DEFAULT).strip() or WANT_SHELF_DEFAULT

    def _want_shelf(self, shelves):
        wanted = _fold(self._want_shelf_name())
        for shelf in shelves:
            if _fold(shelf.get("name")) == wanted:
                return shelf
        return None

    def _want_ids(self, shelves):
        shelf = self._want_shelf(shelves)
        if not shelf:
            return set(), None
        ids = set(self._shelf_ids(int(shelf["id"])))
        return ids, int(shelf["id"])

    def _shelf_memberships(self, shelves, want_ids=None, want_shelf_id=None):
        mapping = {}
        for shelf in shelves:
            sid = int(shelf["id"])
            if want_shelf_id is not None and sid == int(want_shelf_id) and want_ids is not None:
                mapping[sid] = set(want_ids)
            else:
                mapping[sid] = set(self._shelf_ids(sid))
        return mapping

    def _authors_lookup(self, authors):
        by_id = {}
        by_name = {}
        for author in authors:
            if author.get("id") is not None:
                by_id[int(author["id"])] = author
            by_name[_fold(author.get("name"))] = author
        return by_id, by_name

    def _formats(self, book) -> list:
        formats = []

        def add(file_obj):
            if not isinstance(file_obj, dict):
                return
            ext = str(file_obj.get("extension") or file_obj.get("bookType") or "").strip().lower()
            if ext and ext not in formats:
                formats.append(ext)

        add(book.get("primaryFile"))
        for item in book.get("alternativeFormats") or []:
            add(item)
        return formats

    def _progress_percentage(self, book) -> float:
        for key in ("koreaderProgress", "epubProgress", "pdfProgress", "cbxProgress", "audiobookProgress"):
            prog = book.get(key)
            if isinstance(prog, dict):
                value = prog.get("percentage")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return round(float(value), 2)
        return 0

    def _plugin_status(self, book, want_ids) -> str:
        book_id = book.get("id")
        raw = str(book.get("readStatus") or "UNSET").upper()
        if book_id in want_ids and raw in ("UNSET", "UNREAD"):
            return "want_to_read"
        return PLUGIN_STATUS_BY_GRIM.get(raw, "unread")

    @staticmethod
    def _latest_iso(*values):
        clean = [str(v) for v in values if isinstance(v, str) and v]
        return max(clean) if clean else ""

    def _updated_at(self, book) -> str:
        meta = book.get("metadata") or {}
        return self._latest_iso(
            book.get("lastReadTime"), book.get("dateFinished"),
            meta.get("coverUpdatedOn"), book.get("addedOn"), ""
        ) or ""

    def _collections_for(self, book_id, ctx):
        shelves = ctx.get("shelves") or []
        shelf_map = ctx.get("shelf_map")
        if shelf_map is None:
            return []
        out = []
        for shelf in shelves:
            sid = int(shelf["id"])
            if book_id in (shelf_map.get(sid) or set()):
                out.append({"id": sid, "name": str(shelf.get("name") or "")})
        return out

    def _summary(self, book, ctx):
        meta = book.get("metadata") or {}
        title = meta.get("title") or book.get("title")
        if not title:
            title = (book.get("primaryFile") or {}).get("fileName") or "Untitled"
        authors = [str(a) for a in (meta.get("authors") or []) if a is not None]
        series_name = meta.get("seriesName")
        series_index = _clean_number(meta.get("seriesNumber"))
        published_date = meta.get("publishedDate")
        published_year = _published_year(published_date)
        book_id = int(book["id"])
        summary = {
            "id": book_id,
            "title": str(title),
            "authors": authors,
            "formats": self._formats(book),
            "hasCover": True,
            "coverVersion": str(meta.get("coverUpdatedOn") or book.get("addedOn") or ""),
            "updatedAt": self._updated_at(book),
            "addedAt": str(book.get("addedOn") or ""),
            "readStatus": self._plugin_status(book, ctx.get("want_ids") or set()),
            "progressPercentage": self._progress_percentage(book),
            "rating": book.get("personalRating"),
            "libraryId": book.get("libraryId"),
            "publishedDate": published_date,
            "publishedYear": published_year,
            "isbn13": meta.get("isbn13"),
            "isbn10": meta.get("isbn10"),
        }
        if isinstance(book.get("lastReadTime"), str) and book["lastReadTime"]:
            summary["lastReadAt"] = book["lastReadTime"]
        if series_name:
            summary["seriesId"] = _series_id(str(series_name))
            summary["seriesName"] = str(series_name)
            if series_index is not None:
                summary["seriesIndex"] = series_index
        if book.get("libraryName"):
            summary["libraryName"] = str(book["libraryName"])
        collections = self._collections_for(book_id, ctx)
        if collections:
            summary["collections"] = collections
        plugin_status = summary["readStatus"]
        finished_raw = book.get("dateFinished") or (
            book.get("lastReadTime") if plugin_status in ("read", "skimmed") else None
        )
        finished_day = local_date_of(finished_raw, self._tz())
        if finished_day is not None:
            summary["finishedOn"] = finished_day.isoformat()
        return summary

    def _tz(self):
        return resolve_tz(getattr(self.config, "timezone", "Etc/UTC"))

    def _tz_name(self) -> str:
        return str(getattr(self.config, "timezone", "") or "Etc/UTC").strip() or "Etc/UTC"

    # ---------------------------------------------------------------- root
    def root(self) -> dict:
        return {"sections": [
            {"section": "continue-reading", "title": "Continue reading"},
            {"section": "recent", "title": "Recently added"},
            {"section": "all-books", "title": "All books"},
            {"section": "authors", "title": "Authors"},
            {"section": "series", "title": "Series"},
            {"section": "shelves", "title": "Shelves"},
        ]}

    # ------------------------------------------------------------ tablero F5
    def _summaries_ctx(self):
        books = self._books()
        shelves = self._shelves()
        want_ids, want_sid = self._want_ids(shelves)
        ctx = {"shelves": shelves, "want_ids": want_ids, "want_shelf_id": want_sid,
               "shelf_map": None}
        pairs = [(book, self._summary(book, ctx)) for book in books]
        return books, shelves, ctx, pairs

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    READING_WINDOW_DAYS = 371
    READING_CACHE_SECONDS = 300

    @staticmethod
    def _iso_week(day) -> str:
        iso = day.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"

    @staticmethod
    def _same_day_last_year(today):
        try:
            return today.replace(year=today.year - 1)
        except ValueError:
            return today.replace(year=today.year - 1, day=28)

    @staticmethod
    def _num(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def _highlight_of_day(self, today):
        try:
            entries = self._call(self.client.notebook_highlights)
        except BridgeError:
            return None
        visible_ids = {int(b["id"]) for b in self._books()}
        highlights = []
        for entry in entries:
            if not isinstance(entry, dict) or not str(entry.get("text") or "").strip():
                continue
            raw_book_id = entry.get("bookId")
            if raw_book_id is not None:
                book_id = _int_id(raw_book_id)
                if book_id is not None and book_id not in visible_ids:
                    continue
            highlights.append(entry)
        if not highlights:
            return None

        def order(entry):
            try:
                ident = int(entry.get("id"))
            except (TypeError, ValueError):
                ident = 0
            return ident, str(entry.get("createdAt") or "")

        highlights.sort(key=order)
        entry = highlights[today.toordinal() % len(highlights)]
        out = {"text": str(entry["text"]), "bookTitle": str(entry.get("bookTitle") or "")}
        chapter = entry.get("chapterTitle")
        if chapter:
            out["chapterTitle"] = str(chapter)
        try:
            out["bookId"] = int(entry.get("bookId"))
        except (TypeError, ValueError):
            pass
        return out

    def _streak(self, year: int, tz):
        fallback = {"currentStreak": 0, "longestStreak": 0, "lastSevenDays": [False] * 7}
        try:
            data = self.client.reading_days(year, self._tz_name())
        except (NotLinkedError, GrimmoryError):
            return fallback
        rows = data.get("rows") if isinstance(data, dict) else None
        streaks = data.get("streaks") if isinstance(data, dict) else None
        active = set()
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("day"), str):
                    if int(row.get("sessions") or 0) > 0:
                        active.add(row["day"])
        streaks = streaks if isinstance(streaks, dict) else {}
        today = now_local(tz).date()
        last_seven = []
        for offset in range(6, -1, -1):
            day = today.fromordinal(today.toordinal() - offset).isoformat()
            last_seven.append(day in active)
        return {
            "currentStreak": int(streaks.get("current") or 0),
            "longestStreak": int(streaks.get("longest") or 0),
            "lastSevenDays": last_seven,
        }

    def _book_sessions_until(self, book_id: int, target, tz):
        sessions = []
        for page in range(100):
            data = self._call(self.client.reading_sessions_book, book_id, page, 100)
            content = data.get("content") if isinstance(data, dict) else None
            if not isinstance(content, list) or not content:
                break
            for item in content:
                if not isinstance(item, dict):
                    continue
                start = parse_iso_datetime(item.get("startTime") or item.get("createdAt"))
                if start is None:
                    continue
                day = start.astimezone(tz).date()
                if day > target:
                    continue
                seconds = self._num(item.get("durationSeconds"))
                if seconds is None or seconds <= 0:
                    end = parse_iso_datetime(item.get("endTime"))
                    seconds = (end - start).total_seconds() if end and end > start else 0.0
                sessions.append({
                    "start": start,
                    "day": day,
                    "seconds": float(seconds),
                    "endProgress": self._num(item.get("endProgress")),
                })
            page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
            try:
                total_pages = int(page_info.get("totalPages") or 1)
            except (TypeError, ValueError):
                total_pages = 1
            if page + 1 >= total_pages:
                break
        if not sessions:
            return None
        sessions.sort(key=lambda s: s["start"])
        days = sorted({s["day"] for s in sessions})
        end_progress = None
        for session in sessions:
            if session["endProgress"] is not None:
                end_progress = session["endProgress"]
        return {
            "seconds": sum(s["seconds"] for s in sessions),
            "days": len(days),
            "firstDay": days[0].isoformat(),
            "endProgress": end_progress,
        }

    def _year_ago(self, target, day_rows, tz):
        totals = {}
        for row in day_rows:
            totals[row["bookId"]] = totals.get(row["bookId"], 0.0) + row["seconds"]
        if not totals:
            return None
        book_id = sorted(totals, key=lambda bid: (-totals[bid], bid))[0]
        try:
            history = self._book_sessions_until(book_id, target, tz)
        except BridgeError:
            history = None
        if history:
            return {
                "bookId": book_id,
                "minutes": max(1, int(round(history["seconds"] / 60.0))),
                "days": history["days"],
                "endProgress": history["endProgress"],
                "firstDay": history["firstDay"],
            }
        seconds = totals[book_id]
        return {
            "bookId": book_id,
            "minutes": max(1, int(round(seconds / 60.0))),
            "days": 1,
            "endProgress": None,
            "firstDay": target.isoformat(),
        }

    def _reading_snapshot(self, tz, today):
        cache_key = (today.isoformat(), self._tz_name())
        now_ts = time.monotonic()
        with self._lock:
            cached = self._reading_cache.get(cache_key)
        if cached and now_ts - cached[0] < self.READING_CACHE_SECONDS:
            return cached[1]
        start_day = today - timedelta(days=self.READING_WINDOW_DAYS - 1)
        days = [start_day + timedelta(days=i) for i in range(self.READING_WINDOW_DAYS)]
        seconds_by_day = {day: 0.0 for day in days}
        sessions_by_day = {day: [] for day in days}
        visible_ids = {int(b["id"]) for b in self._books()}
        weeks = []
        try:
            dates = self._call(self.client.reading_dates)
            active = set()
            for item in dates:
                if not isinstance(item, dict):
                    continue
                day = local_date_of(item.get("date"), tz)
                if day is None or not (start_day <= day <= today):
                    continue
                try:
                    count = int(item.get("count") or 0)
                except (TypeError, ValueError):
                    count = 0
                if count > 0:
                    active.add(day)
            weeks = sorted({self._iso_week(day) for day in active})
        except BridgeError:
            monday = start_day - timedelta(days=start_day.weekday())
            while monday <= today:
                weeks.append(self._iso_week(monday))
                monday += timedelta(days=7)
        failed = 0
        for week in weeks:
            try:
                data = self._call(self.client.reading_week, week, self._tz_name())
            except BridgeError:
                failed += 1
                continue
            rows = data.get("rows") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                start = parse_iso_datetime(row.get("start"))
                end = parse_iso_datetime(row.get("end"))
                if start is None or end is None or end <= start:
                    continue
                raw_id = row.get("bookId")
                try:
                    book_id = int(raw_id)
                except (TypeError, ValueError):
                    book_id = None
                if book_id is not None and book_id not in visible_ids:
                    continue
                for day, seconds in split_interval_minutes(start, end, tz):
                    if day in seconds_by_day:
                        seconds_by_day[day] += seconds
                        if book_id is not None:
                            sessions_by_day[day].append({"bookId": book_id, "seconds": seconds})
        if weeks and failed == len(weeks):
            return None
        minutes = []
        for day in days:
            seconds = seconds_by_day[day]
            minutes.append(0 if seconds <= 0 else max(1, int(round(seconds / 60.0))))
        snapshot = {
            "readingYear": {"startDate": start_day.isoformat(), "minutes": minutes},
            "yearAgo": None,
        }
        target = self._same_day_last_year(today)
        if target in sessions_by_day and sessions_by_day[target]:
            snapshot["yearAgo"] = self._year_ago(target, sessions_by_day[target], tz)
        with self._lock:
            self._reading_cache[cache_key] = (now_ts, snapshot)
        return snapshot

    def dashboard(self) -> dict:
        books, shelves, ctx, pairs = self._summaries_ctx()
        summaries = [s for _b, s in pairs]
        summaries_by_id = {int(s["id"]): s for s in summaries}
        total = len(summaries)
        tz = self._tz()
        today = now_local(tz).date()
        year = today.year
        in_progress = [s for s in summaries if _bucket_of_book(s) == "reading"]
        in_progress.sort(key=lambda s: (s.get("lastReadAt") or "", s["id"]), reverse=True)

        def finished_this_year(summary):
            if summary["readStatus"] not in ("read", "skimmed"):
                return False
            day = local_date_of(summary.get("finishedOn") or summary.get("lastReadAt"), tz)
            return bool(day and day.year == year)

        finished = [s for s in summaries if finished_this_year(s)]
        finished.sort(key=lambda s: (s.get("finishedOn") or s.get("lastReadAt") or "", s["id"]),
                      reverse=True)
        discover = list(summaries)
        random.shuffle(discover)
        libraries = self._libraries()
        try:
            magic = self._magic_shelves()
        except BridgeError:
            magic = ()
        display = ""
        try:
            me = self.client.get_current_user()
            display = str(me.get("name") or me.get("username") or "")
        except (NotLinkedError, GrimmoryError):
            display = ""
        if not display:
            account = self.store.get_account() or {}
            display = str(account.get("username") or "Reader")
        series_names = {s.get("seriesName") for s in summaries if s.get("seriesName")}
        author_names = set()
        for s in summaries:
            for name in s.get("authors") or []:
                author_names.add(_fold(name))
        out = {
            "displayName": display,
            "generatedAt": self._now_iso(),
            "continueReading": in_progress[:12],
            "finishedThisYear": finished[:12],
            "discover": discover[:12],
            "libraries": [{"id": lib.get("id"), "title": str(lib.get("name") or "")}
                          for lib in libraries],
            "totalBooks": total,
            "bookCount": total,
            "browseCounts": {
                "series": len(series_names),
                "authors": len(author_names),
                "collections": len(shelves),
                "smartScopes": len(magic),
                "libraries": len(libraries),
                "inProgress": len(in_progress),
            },
            "readingStreak": self._streak(year, tz),
            "achievements": False,
        }
        highlight = self._highlight_of_day(today)
        if highlight:
            out["highlightOfTheDay"] = highlight
        snapshot = self._reading_snapshot(tz, today)
        if snapshot:
            out["readingYear"] = snapshot["readingYear"]
            raw_year_ago = snapshot.get("yearAgo")
            if raw_year_ago:
                book = summaries_by_id.get(int(raw_year_ago["bookId"]))
                if book is not None:
                    year_ago = {
                        "book": book,
                        "minutes": raw_year_ago["minutes"],
                        "days": raw_year_ago["days"],
                        "firstDay": raw_year_ago["firstDay"],
                    }
                    if raw_year_ago.get("endProgress") is not None:
                        year_ago["endProgress"] = raw_year_ago["endProgress"]
                    out["yearAgo"] = year_ago
        return out

    def dashboard_discover(self) -> dict:
        _books, _shelves, _ctx, pairs = self._summaries_ctx()
        summaries = [s for _b, s in pairs]
        random.shuffle(summaries)
        return {"discover": summaries[:12]}

    def dashboard_section(self, section_type: str) -> dict:
        section_type = str(section_type or "").strip()
        _books, _shelves, _ctx, pairs = self._summaries_ctx()
        pairs = [(b, s) for b, s in pairs]
        if section_type == "want-to-read":
            books = [s for _b, s in pairs if s["readStatus"] == "want_to_read"]
            books.sort(key=lambda s: (_fold(s.get("title")), s["id"]))
            return {"section": {"type": section_type, "books": books[:12]}}
        if section_type == "up-next-in-series":
            groups = {}
            for book, summary in pairs:
                name = summary.get("seriesName")
                if name:
                    groups.setdefault(name, []).append((book, summary))
            out = []
            for name, members in sorted(groups.items(), key=lambda kv: _fold(kv[0])):
                members.sort(key=lambda pair: (
                    pair[1].get("seriesIndex") is None,
                    pair[1].get("seriesIndex") if pair[1].get("seriesIndex") is not None else 0,
                    _fold(pair[1].get("title")),
                ))
                states = [s["readStatus"] for _b, s in members]
                if not any(st in ("reading", "rereading", "on_hold", "read", "skimmed") for st in states):
                    continue
                reading = next((s for _b, s in members if s["readStatus"] in ("reading", "rereading", "on_hold")), None)
                if reading:
                    out.append(reading)
                    continue
                nxt = next((s for _b, s in members if s["readStatus"] not in ("read", "skimmed")), None)
                if nxt:
                    out.append(nxt)
            return {"section": {"type": section_type, "books": out[:12]}}
        raise BridgeError(404, "Sección de tablero no encontrada")

    # ----------------------------------------------------------- listas
    def _base_ctx(self, need_shelf_map: bool = False):
        shelves = self._shelves()
        want_ids, want_sid = self._want_ids(shelves)
        ctx = {"shelves": shelves, "want_ids": want_ids, "want_shelf_id": want_sid, "shelf_map": None}
        if need_shelf_map:
            ctx["shelf_map"] = self._shelf_memberships(shelves, want_ids, want_sid)
        return ctx

    @staticmethod
    def _paginate(entries, params, letter_of=None, include_buckets=False, default_size=60):
        size = _int(params, "size", default_size) or default_size
        size = max(1, min(size, 2000))
        offset_text = _text(params, "offset")
        offset = None
        if offset_text != "":
            try:
                offset = max(0, int(float(offset_text)))
            except ValueError:
                offset = 0
        page = max(1, _int(params, "page", 1) or 1)
        total = len(entries)
        start = offset if offset is not None else (page - 1) * size
        items = entries[start:start + size]
        out = {
            "items": items,
            "page": (start // size) + 1 if offset is not None else page,
            "size": size,
            "total": total,
            "hasNext": start + size < total,
            "hasPrevious": start > 0,
        }
        if offset is not None:
            out["offset"] = start
        if include_buckets and letter_of is not None:
            buckets = []
            seen = {}
            for index, entry in enumerate(entries):
                key = letter_of(entry)
                if key not in seen:
                    seen[key] = index
                    buckets.append({"key": key, "index": index})
            out["buckets"] = buckets
        return out

    def _resolve_author(self, value: str, authors):
        by_id, by_name = self._authors_lookup(authors)
        value = str(value or "").strip()
        if value.isdigit() and int(value) in by_id:
            author = by_id[int(value)]
            return str(author.get("name") or value), author
        return value, by_name.get(_fold(value))

    def _resolve_series(self, params: dict, books):
        series_name = _text(params, "series")
        series_id_text = _text(params, "seriesId")
        if not series_name and series_id_text:
            try:
                wanted_id = int(float(series_id_text))
            except ValueError:
                wanted_id = None
            if wanted_id is not None:
                for book in books:
                    meta = book.get("metadata") or {}
                    name = meta.get("seriesName")
                    if name and _series_id(str(name)) == wanted_id:
                        series_name = str(name)
                        break
        return series_name or None

    def books(self, params: dict) -> dict:
        params = params if isinstance(params, dict) else {}
        books = self._books()
        shelves = self._shelves()
        want_ids, want_sid = self._want_ids(shelves)
        ctx = {"shelves": shelves, "want_ids": want_ids, "want_shelf_id": want_sid, "shelf_map": None}

        author_param = _text(params, "author")
        authors = self._authors() if author_param else []
        author_name = None
        author_info = None
        if author_param:
            author_name, author_info = self._resolve_author(author_param, authors)

        series_name = self._resolve_series(params, books)
        if _text(params, "seriesId") and series_name is None:
            series_name = "\x00missing"

        collection_id = _int(params, "collectionId")
        collection_ids = None
        if collection_id is not None:
            collection_ids = set(self._shelf_ids(collection_id))
        smart_scope_id = _int(params, "smartScopeId")
        smart_ids = None
        if smart_scope_id is not None:
            smart_ids = set(self._magic_ids(smart_scope_id))

        ids_text = _text(params, "ids")
        id_filter = set(_csv_ints(ids_text)) if ids_text != "" else None
        exclude_ids = set(_csv_ints(params.get("excludeIds"))) if _text(params, "excludeIds") != "" else set()
        query_text = _fold(_text(params, "q"))
        read_filter = _text(params, "readStatus").lower()
        format_filter = _text(params, "format").lower()
        library_filter = _int(params, "libraryId")

        series_summary = None
        if series_name is not None:
            members = []
            for book in books:
                meta = book.get("metadata") or {}
                if str(meta.get("seriesName") or "") == series_name:
                    members.append(self._summary(book, ctx))
            finished = sum(1 for b in members if _bucket_of_book(b) == "finished")
            reading = sum(1 for b in members if _bucket_of_book(b) == "reading")
            series_summary = {
                "total": len(members), "finished": finished, "reading": reading,
                "bookCount": len(members),
            }

        pairs = []
        for book in books:
            book_id = int(book["id"])
            if id_filter is not None and book_id not in id_filter:
                continue
            if book_id in exclude_ids:
                continue
            if collection_ids is not None and book_id not in collection_ids:
                continue
            if smart_ids is not None and book_id not in smart_ids:
                continue
            if library_filter is not None and book.get("libraryId") != library_filter:
                continue
            meta = book.get("metadata") or {}
            if author_name is not None:
                if not any(_fold(a) == _fold(author_name) for a in (meta.get("authors") or [])):
                    continue
            if series_name is not None:
                if str(meta.get("seriesName") or "") != series_name:
                    continue
            summary = self._summary(book, ctx)
            if read_filter in ("unread", "reading", "finished") and _bucket_of_book(summary) != read_filter:
                continue
            if format_filter and format_filter not in [f.lower() for f in summary.get("formats") or []]:
                continue
            if query_text:
                meta = book.get("metadata") or {}
                haystack = [_fold(summary.get("title")), _fold(meta.get("seriesName")),
                            _fold(meta.get("publisher"))]
                haystack += [_fold(a) for a in summary.get("authors") or []]
                haystack += [_fold(meta.get("isbn10")), _fold(meta.get("isbn13"))]
                haystack += [_fold(c) for c in (meta.get("categories") or [])]
                if not any(query_text in part for part in haystack if part):
                    continue
            pairs.append((book, summary))

        sort = _text(params, "sort", "title").lower() or "title"
        if sort not in NATURAL_ORDER:
            sort = "title"
        order = _text(params, "order").lower()
        if order not in ("asc", "desc"):
            order = NATURAL_ORDER.get(sort, "asc")
        pairs = self._sort_book_pairs(pairs, sort, order)

        author_summary = None
        if author_param:
            author_summary = self._author_summary(author_param, author_name, author_info)

        letter_of = None
        include_buckets = _truthy(params.get("buckets"))
        if include_buckets:
            if sort == "author":
                letter_of = lambda s: _letter((s.get("authors") or [""])[0])
            else:
                letter_of = lambda s: _letter(s.get("title"))

        out = self._paginate(
            [summary for _book, summary in pairs], params, letter_of=letter_of,
            include_buckets=include_buckets, default_size=20,
        )
        if author_summary is not None:
            out["authorSummary"] = author_summary
        if series_summary is not None:
            out["seriesSummary"] = series_summary
        return out

    def _sort_book_pairs(self, pairs, sort: str, order: str):
        reverse = order == "desc"

        def field(pair, name):
            book, summary = pair
            meta = book.get("metadata") or {}
            if name == "title":
                return _fold(summary.get("title"))
            if name == "author":
                authors = summary.get("authors") or []
                return _fold(authors[0]) if authors else None
            if name == "series":
                return (_fold(summary.get("seriesName")) if summary.get("seriesName") else None,
                        summary.get("seriesIndex") if summary.get("seriesIndex") is not None else 10**9,
                        _fold(summary.get("title")))
            if name == "published":
                date = meta.get("publishedDate") or book.get("publishedDate")
                if not date and meta.get("publishedYear"):
                    date = f"{meta['publishedYear']}-01-01"
                return str(date) if date else None
            if name == "recently_added":
                return book.get("addedOn") or ""
            if name == "recently_updated":
                return summary.get("updatedAt") or ""
            if name == "recently_read":
                return book.get("lastReadTime") or None
            return _fold(summary.get("title"))

        missing = []
        present = []
        for pair in pairs:
            key = field(pair, sort)
            is_missing = key is None or key == ""
            if sort == "author":
                is_missing = key is None or key == ""
            elif sort == "series":
                is_missing = key[0] is None
            if is_missing:
                missing.append(pair)
            else:
                present.append(pair)

        if sort == "series":
            present.sort(key=lambda p: (field(p, "series")[0], field(p, "series")[1],
                                        field(p, "series")[2], p[1]["id"]), reverse=reverse)
        elif sort == "title":
            present.sort(key=lambda p: (field(p, "title"), p[1]["id"]), reverse=reverse)
        else:
            present.sort(key=lambda p: (field(p, sort), p[1]["id"]), reverse=reverse)
        missing.sort(key=lambda p: (_fold(p[1].get("title")), p[1]["id"]))
        return present + missing

    def _author_summary(self, raw_value: str, name: str, author_info):
        summary = {"name": name}
        if author_info:
            if author_info.get("id") is not None:
                summary["id"] = int(author_info["id"])
            summary["name"] = str(author_info.get("name") or name)
            summary["hasPhoto"] = bool(author_info.get("hasPhoto"))
            if author_info.get("id") is not None:
                detail = self._call(self.client.get_author, int(author_info["id"]))
                summary["description"] = str(detail.get("description") or "")
                if isinstance(detail.get("birthYear"), (int, float)):
                    summary["birthYear"] = int(detail["birthYear"])
        elif raw_value.isdigit():
            summary["id"] = int(raw_value)
            summary["hasPhoto"] = False
        else:
            summary["hasPhoto"] = False
        return summary

    # -------------------------------------------------------- manifiesto F5
    MANIFEST_KEYS = (
        "ids", "q", "readStatus", "format", "libraryId",
        "collectionId", "smartScopeId", "author", "series", "seriesId",
    )

    def _manifest_version(self) -> str:
        version = self.store.get_meta("library_version")
        if version:
            return str(version)
        try:
            return str(self.service.ensure_index())
        except BridgeError:
            return "lv-empty"

    @classmethod
    def _manifest_query(cls, params: dict) -> dict:
        query = {}
        for key in cls.MANIFEST_KEYS:
            raw = _text(params, key)
            if raw == "":
                continue
            if key == "ids":
                ids = sorted(set(_csv_ints(raw)))
                query[key] = ",".join(str(i) for i in ids) if ids else raw
            elif key in ("readStatus", "format"):
                query[key] = raw.lower()
            else:
                query[key] = raw
        return query

    @staticmethod
    def _manifest_signature(query: dict) -> str:
        raw = json.dumps(query, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _manifest_fingerprint(entries) -> str:
        raw = ",".join(str(int(entry["id"])) for entry in entries)
        return hashlib.sha256(raw.encode("ascii")).hexdigest()[:16]

    @staticmethod
    def _manifest_restart(version: str) -> dict:
        return {"items": [], "hasNext": False, "nextCursor": None,
                "manifestVersion": version, "restartRequired": True}

    @staticmethod
    def _encode_cursor(version: str, offset: int, signature: str, fingerprint: str) -> str:
        raw = json.dumps(
            {"v": version, "o": int(offset), "q": signature, "h": fingerprint},
            separators=(",", ":"),
        ).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _decode_cursor(text: str):
        try:
            padded = text + "=" * (-len(text) % 4)
            data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            if not isinstance(data, dict):
                return None
            offset = data.get("o")
            keys = (data.get("v"), data.get("q"), data.get("h"))
            if (not isinstance(offset, int) or isinstance(offset, bool) or offset < 0
                    or not all(isinstance(k, str) and k for k in keys)):
                return None
            return keys[0], offset, keys[1], keys[2]
        except Exception:
            return None

    def _manifest_entries(self, query: dict):
        page_size = 2000
        entries = []
        offset = 0
        while True:
            page_query = dict(query)
            page_query["offset"] = str(offset)
            page_query["size"] = str(page_size)
            page = self.books(page_query)
            batch = page.get("items") or []
            entries.extend(batch)
            total = int(page.get("total") or 0)
            offset += len(batch)
            if not batch or offset >= total:
                break
        return entries

    def manifest(self, params: dict) -> dict:
        params = params if isinstance(params, dict) else {}
        version = self._manifest_version()
        query = self._manifest_query(params)
        signature = self._manifest_signature(query)
        cursor_text = _text(params, "cursor")
        offset = 0
        cursor_fingerprint = None
        if cursor_text:
            decoded = self._decode_cursor(cursor_text)
            if decoded is None:
                return self._manifest_restart(version)
            cursor_version, offset, cursor_signature, cursor_fingerprint = decoded
            if cursor_version != version or cursor_signature != signature:
                return self._manifest_restart(version)
        size = _int(params, "size", 100) or 100
        size = max(1, min(size, 500))
        entries = self._manifest_entries(query)
        fingerprint = self._manifest_fingerprint(entries)
        if cursor_fingerprint is not None and cursor_fingerprint != fingerprint:
            return self._manifest_restart(version)
        page_entries = entries[offset:offset + size]
        books_by_id = {int(b["id"]): b for b in self._books()}
        items = []
        for summary in page_entries:
            book = books_by_id.get(int(summary["id"]))
            if not book:
                continue
            item = dict(summary)
            item["files"] = self._manifest_files(book)
            items.append(item)
        next_offset = offset + len(page_entries)
        has_next = bool(items) and next_offset < len(entries)
        return {
            "items": items,
            "hasNext": has_next,
            "nextCursor": self._encode_cursor(version, next_offset, signature, fingerprint)
            if has_next else None,
            "manifestVersion": version,
            "restartRequired": False,
        }

    def _manifest_files(self, book: dict):
        # Solo el archivo primario: es el único que /catalog/files/{id}/download
        # puede servir con tamaño y hash exactos (los alternativos darían 404).
        primary = book.get("primaryFile")
        if isinstance(primary, dict) and primary.get("id") is not None:
            return [self._file_descriptor(int(book["id"]), primary, "primary")]
        return []

    # ---------------------------------------------------------- secciones
    def section(self, section: str, params: dict) -> dict:
        params = params if isinstance(params, dict) else {}
        section = str(section or "").strip()
        if section == "authors":
            return self._section_authors(params)
        if section == "series":
            return self._section_series(params)
        if section == "libraries":
            return self._section_libraries(params)
        if section == "collections":
            return self._section_collections(params)
        if section == "smart-scopes":
            return self._section_smart_scopes(params)
        return {"section": section, "items": [], "page": 1, "size": 0, "total": 0,
                "hasNext": False, "hasPrevious": False}

    def _section_paging(self, section, entries, params, sort, filtered, query_text, letter_of):
        size = _int(params, "size", 60) or 60
        paged = self._paginate(entries, {**params, "size": size}, letter_of=letter_of,
                               include_buckets=(sort != "books"), default_size=60)
        paged["section"] = section
        paged["sort"] = sort
        if filtered:
            paged["filter"] = filtered
        if query_text:
            paged["query"] = query_text
        # Re-order keys un pelín: items ha de estar igual, no importa el orden JSON.
        return paged

    @staticmethod
    def _section_sort(entries, sort: str, order: str):
        reverse = order == "desc"
        if sort == "books":
            entries.sort(key=lambda e: (-int(e.get("count") or 0), _fold(e.get("title")), e.get("id")))
        elif sort == "name_desc":
            entries.sort(key=lambda e: (_fold(e.get("title")),), reverse=True)
        else:
            entries.sort(key=lambda e: (_fold(e.get("title")),))
        return entries

    def _section_sort_config(self, params: dict):
        sort = _text(params, "sort", "name").lower() or "name"
        if sort not in ("name", "name_desc", "books"):
            sort = "name"
        order = _text(params, "order").lower()
        if sort == "name_desc":
            sort_key = "name_desc"
            order = "asc"
        else:
            sort_key = sort
            order = order if order in ("asc", "desc") else ("desc" if sort == "books" else "asc")
        return sort_key, order

    def _author_entries(self, books, authors, ctx):
        by_name = {}
        for book in books:
            summary = self._summary(book, ctx)
            for author_name in summary.get("authors") or []:
                by_name.setdefault(_fold(author_name), {"name": author_name, "books": []})["books"].append(summary)
        listed = {}
        for author in authors:
            if author.get("name"):
                listed[_fold(author["name"])] = author
        entries = []
        for key, item in by_name.items():
            author = listed.get(key) or {}
            summaries = item["books"]
            states = [_bucket_of_book(b) for b in summaries]
            previews = sorted(summaries, key=lambda b: (_fold(b.get("title")), b["id"]))[:3]
            series_names = [b.get("seriesName") for b in summaries if b.get("seriesName")]
            entry = {
                "id": item["name"],
                "title": item["name"],
                "count": len(summaries),
                "readingCount": sum(1 for s in states if s == "reading"),
                "finishedCount": sum(1 for s in states if s == "finished"),
                "hasPhoto": bool(author.get("hasPhoto")),
                "letter": _letter(item["name"]),
                "previewBooks": previews,
            }
            if author.get("id") is not None:
                entry["authorId"] = int(author["id"])
            if series_names:
                counts = {}
                for name in series_names:
                    counts[name] = counts.get(name, 0) + 1
                entry["seriesName"] = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            entries.append(entry)
        return entries

    def _section_authors(self, params):
        books = self._books()
        authors = self._authors()
        ctx = self._base_ctx()
        entries = self._author_entries(books, authors, ctx)
        query_text = _text(params, "q")
        if query_text:
            needle = _fold(query_text)
            entries = [e for e in entries if needle in _fold(e["title"])]
        filter_value = _text(params, "filter").lower()
        if filter_value == "reading":
            entries = [e for e in entries if e["readingCount"] > 0]
        elif filter_value == "finished":
            entries = [e for e in entries if e["finishedCount"] > 0]
        sort_key, order = self._section_sort_config(params)
        self._section_sort(entries, sort_key, order)
        letter_of = lambda e: e.get("letter") or _letter(e.get("title"))
        return self._section_paging("authors", entries, params, sort_key, filter_value or None,
                                    query_text or None, letter_of)

    def _series_entries(self, books, ctx):
        groups = {}
        for book in books:
            meta = book.get("metadata") or {}
            name = meta.get("seriesName")
            if not name:
                continue
            groups.setdefault(str(name), []).append((book, self._summary(book, ctx)))
        entries = []
        for name, members in groups.items():
            def index_of(pair):
                idx = pair[1].get("seriesIndex")
                return (idx is None, idx if idx is not None else 0, _fold(pair[1].get("title")))
            members.sort(key=index_of)
            summaries = [s for _b, s in members]
            states = [_bucket_of_book(s) for s in summaries]
            member_states = ["finished" if s == "finished" else "reading" if s == "reading" else "unread"
                             for s in states]
            author_names = []
            for s in summaries:
                for author in s.get("authors") or []:
                    if author not in author_names:
                        author_names.append(author)
            entry = {
                "id": name,
                "seriesId": _series_id(name),
                "title": name,
                "count": len(summaries),
                "readingCount": sum(1 for s in states if s == "reading"),
                "finishedCount": sum(1 for s in states if s == "finished"),
                "memberStates": member_states,
                "authorNames": author_names[:2],
                "letter": _letter(name),
                "previewBooks": summaries[:3],
            }
            entries.append(entry)
        return entries

    def _section_series(self, params):
        books = self._books()
        ctx = self._base_ctx()
        entries = self._series_entries(books, ctx)
        query_text = _text(params, "q")
        if query_text:
            needle = _fold(query_text)
            entries = [e for e in entries if needle in _fold(e["title"])]
        filter_value = _text(params, "filter").lower()
        if filter_value == "reading":
            entries = [e for e in entries if e["readingCount"] > 0]
        elif filter_value == "finished":
            entries = [e for e in entries if e["count"] > 0 and e["finishedCount"] >= e["count"]]
        sort_key, order = self._section_sort_config(params)
        self._section_sort(entries, sort_key, order)
        letter_of = lambda e: e.get("letter") or _letter(e.get("title"))
        return self._section_paging("series", entries, params, sort_key, filter_value or None,
                                    query_text or None, letter_of)

    def _simple_section(self, section, items, params, letter_of=None):
        sort_key, order = self._section_sort_config(params)
        if sort_key == "books":
            self._section_sort(items, "books", order)
        else:
            self._section_sort(items, sort_key, order)
        paged = self._paginate(
            items, params, letter_of=letter_of if sort_key != "books" else None,
            include_buckets=False, default_size=max(60, len(items)) if "size" not in params else 60,
        )
        paged["section"] = section
        return paged

    def _preview_for_ids(self, ids, summaries_by_id):
        chosen = []
        for book_id in ids:
            summary = summaries_by_id.get(int(book_id))
            if summary is not None:
                chosen.append(summary)
        chosen.sort(key=lambda b: (_fold(b.get("title")), b["id"]))
        return chosen[:3], chosen

    def _section_libraries(self, params):
        libraries = self._libraries()
        books = self._books()
        ctx = self._base_ctx()
        summaries = {int(b["id"]): self._summary(b, ctx) for b in books}
        items = []
        for lib in libraries:
            ids = [bid for bid, book in ((int(b["id"]), b) for b in books)
                   if book.get("libraryId") == lib.get("id")]
            previews, chosen = self._preview_for_ids(ids, summaries)
            items.append({
                "id": lib.get("id"), "title": str(lib.get("name") or ""),
                "count": len(chosen),
                "readingCount": sum(1 for s in chosen if _bucket_of_book(s) == "reading"),
                "previewBooks": previews,
            })
        return self._simple_section("libraries", items, params)

    def _section_collections(self, params):
        shelves = self._shelves()
        books = self._books()
        ctx = self._base_ctx()
        summaries = {int(b["id"]): self._summary(b, ctx) for b in books}
        items = []
        for shelf in shelves:
            ids = self._shelf_ids(int(shelf["id"]))
            previews, chosen = self._preview_for_ids(ids, summaries)
            items.append({
                "id": int(shelf["id"]), "title": str(shelf.get("name") or ""),
                "count": len(chosen),
                "readingCount": sum(1 for s in chosen if _bucket_of_book(s) == "reading"),
                "previewBooks": previews,
            })
        return self._simple_section("collections", items, params)

    def _section_smart_scopes(self, params):
        scopes = self._magic_shelves()
        books = self._books()
        ctx = self._base_ctx()
        summaries = {int(b["id"]): self._summary(b, ctx) for b in books}
        items = []
        for scope in scopes:
            if not isinstance(scope, dict) or scope.get("id") is None:
                continue
            ids = self._magic_ids(int(scope["id"]))
            previews, chosen = self._preview_for_ids(ids, summaries)
            items.append({
                "id": int(scope["id"]), "title": str(scope.get("name") or ""),
                "count": len(chosen),
                "readingCount": sum(1 for s in chosen if _bucket_of_book(s) == "reading"),
                "previewBooks": previews,
            })
        return self._simple_section("smart-scopes", items, params)

    # ---------------------------------------------------- libros en dispositivo
    def device_books(self, payload: dict) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        raw_ids = payload.get("ids")
        if not isinstance(raw_ids, list):
            raise BridgeError(400, "ids debe ser una lista")
        ids = []
        for value in raw_ids[:500]:
            if isinstance(value, int) and not isinstance(value, bool):
                ids.append(value)
        books = self._books()
        books_by_id = {int(b["id"]): b for b in books}
        authors = self._authors()
        by_id, by_name = self._authors_lookup(authors)
        shelves = self._shelves()
        want_ids, want_sid = self._want_ids(shelves)
        shelf_map = self._shelf_memberships(shelves, want_ids, want_sid)
        libraries = self._libraries()
        magic_scopes = self._magic_shelves()
        magic_map = {}
        for scope in magic_scopes:
            if isinstance(scope, dict) and scope.get("id") is not None:
                magic_map[int(scope["id"])] = set(self._magic_ids(int(scope["id"])))
        ctx = {"shelves": shelves, "want_ids": want_ids, "want_shelf_id": want_sid,
               "shelf_map": shelf_map}
        series_counts = {}
        for book in books:
            name = (book.get("metadata") or {}).get("seriesName")
            if name:
                series_counts[str(name)] = series_counts.get(str(name), 0) + 1

        items = []
        for book_id in ids:
            book = books_by_id.get(book_id)
            if not book:
                continue
            summary = self._summary(book, ctx)
            entry = dict(summary)
            title = str(entry.get("title") or "")
            entry["titleKey"] = _fold(title)
            author_entries = []
            for name in entry.get("authors") or []:
                known = by_name.get(_fold(name))
                author_entry = {"name": name, "sortKey": _fold(name)}
                if known and known.get("id") is not None:
                    author_entry["id"] = int(known["id"])
                    author_entry["hasPhoto"] = bool(known.get("hasPhoto"))
                author_entries.append(author_entry)
            entry["authorEntries"] = author_entries
            if entry.get("authors"):
                entry["authorKey"] = _fold(entry["authors"][0])
            series_entries = []
            if entry.get("seriesName"):
                series_entries.append({
                    "id": entry.get("seriesId"),
                    "name": entry["seriesName"],
                    "sortKey": _fold(entry["seriesName"]),
                    "seriesIndex": entry.get("seriesIndex"),
                    "position": 1,
                    "bookCount": series_counts.get(entry["seriesName"], 1),
                })
            entry["seriesEntries"] = series_entries
            entry["collectionIds"] = [c["id"] for c in (entry.get("collections") or [])]
            entry["smartScopeIds"] = [sid for sid, members in magic_map.items() if book_id in members]
            items.append(entry)

        return {
            "items": items,
            "shelves": {
                "libraries": [{"id": l.get("id"), "name": l.get("name")} for l in libraries],
                "collections": [{"id": s.get("id"), "name": s.get("name")} for s in shelves],
                "smartScopes": [
                    {"id": s.get("id"), "name": s.get("name")} for s in magic_scopes
                    if isinstance(s, dict) and s.get("id") is not None
                ],
            },
        }

    # -------------------------------------------------------------- ficha
    def book_detail(self, book_id: int, query: dict) -> dict:
        book_id = int(book_id)
        self._require_visible_book(book_id)
        detail = self._call(self.client.get_book_detail, book_id)
        books = self._books()
        authors = self._authors()
        shelves = self._shelves()
        want_ids, want_sid = self._want_ids(shelves)
        shelf_map = self._shelf_memberships(shelves, want_ids, want_sid)
        ctx = {"shelves": shelves, "want_ids": want_ids, "want_shelf_id": want_sid,
               "shelf_map": shelf_map}
        summary = self._summary(detail, ctx)
        meta = detail.get("metadata") or {}

        series_books = []
        series_name = meta.get("seriesName")
        if series_name:
            for book in books:
                if str((book.get("metadata") or {}).get("seriesName") or "") == str(series_name):
                    series_books.append((book, self._summary(book, ctx)))
            series_books.sort(key=lambda pair: (
                pair[1].get("seriesIndex") is None,
                pair[1].get("seriesIndex") if pair[1].get("seriesIndex") is not None else 0,
                _fold(pair[1].get("title")),
            ))
        series_members = [s for _b, s in series_books]

        related = []
        if series_members:
            related.append({"id": "series", "books": series_members})
        author_names = summary.get("authors") or []
        if author_names:
            first_author = author_names[0]
            author_books = []
            for book in books:
                if int(book["id"]) == book_id:
                    continue
                book_authors = (book.get("metadata") or {}).get("authors") or []
                if any(_fold(a) == _fold(first_author) for a in book_authors):
                    author_books.append(self._summary(book, ctx))
            author_books.sort(key=lambda b: (_fold(b.get("title")), b["id"]))
            if author_books:
                related.append({"id": "author", "books": author_books})

        files = []
        primary = detail.get("primaryFile")
        if isinstance(primary, dict) and primary.get("id") is not None:
            files.append(self._file_descriptor(book_id, primary, "primary"))

        out = dict(summary)
        out.update({
            "id": book_id,
            "title": str(meta.get("title") or summary.get("title") or "Untitled"),
            "authors": [str(a) for a in (meta.get("authors") or []) if a is not None],
            "description": str(meta.get("description") or ""),
            "genres": [str(c) for c in (meta.get("categories") or []) if c is not None],
            "tags": [str(t) for t in (meta.get("tags") or []) if t is not None],
            "collections": self._collections_for(book_id, ctx),
            "formats": self._formats(detail),
            "files": files,
            "relatedSections": related,
        })
        if meta.get("subtitle"):
            out["subtitle"] = str(meta["subtitle"])
        if meta.get("pageCount") is not None:
            out["pageCount"] = int(meta["pageCount"])
        if meta.get("language"):
            out["language"] = str(meta["language"])
        if meta.get("publisher"):
            out["publisher"] = str(meta["publisher"])
        if meta.get("publishedDate"):
            out["publishedDate"] = str(meta["publishedDate"])
        if _published_year(meta.get("publishedDate")):
            out["publishedYear"] = _published_year(meta.get("publishedDate"))
        if meta.get("isbn13"):
            out["isbn13"] = str(meta["isbn13"])
        if meta.get("isbn10"):
            out["isbn10"] = str(meta["isbn10"])
        if series_members:
            out["seriesMembers"] = series_members
        return out

    def _exact_size(self, book_id: int):
        key = int(book_id)
        now = time.monotonic()
        with self._lock:
            cached = self._size_cache.get(key)
            if cached and now - cached[0] < 300:
                return cached[1]
        try:
            size = self.client.content_length(key)
        except (NotLinkedError, GrimmoryError):
            return None
        if isinstance(size, int) and size > 0:
            with self._lock:
                self._size_cache[key] = (time.monotonic(), size)
            return size
        return None

    def _file_descriptor(self, book_id: int, file_obj: dict, role: str) -> dict:
        fid = int(file_obj["id"])
        meta_format = str(file_obj.get("extension") or file_obj.get("bookType") or "").lower()
        desc = {
            "id": fid,
            "format": meta_format or "bin",
            "role": role,
            "sourceMediaOverlayAvailable": False,
        }
        if role == "primary":
            size = self._exact_size(book_id)
            if isinstance(size, int) and size > 0:
                desc["sizeBytes"] = size
            hash_rec = self.store.hash_for_file(fid)
            if hash_rec and int(hash_rec.get("book_id") or 0) == int(book_id):
                desc["fileHash"] = hash_rec["hash"]
            else:
                hash_rec = self.store.hash_for_book(book_id)
                if hash_rec:
                    desc["fileHash"] = hash_rec["hash"]
        approx_kb = file_obj.get("fileSizeKb")
        if isinstance(approx_kb, (int, float)) and not isinstance(approx_kb, bool):
            desc["sourceSizeBytes"] = int(approx_kb * 1024)
        if file_obj.get("fileName"):
            desc["devicePath"] = str(file_obj["fileName"])
        return desc

    # ---------------------------------------------------------- descargas
    def _book_for_file(self, file_id: int):
        books = self._books()
        for book in books:
            primary = book.get("primaryFile") or {}
            if primary.get("id") is not None and int(primary["id"]) == int(file_id):
                return book
        record = self.store.hash_for_file(file_id)
        if record:
            for book in books:
                if int(book["id"]) == int(record.get("book_id") or 0):
                    return book
        return None

    def file_download(self, file_id: int):
        file_id = int(file_id)
        book = self._book_for_file(file_id)
        if not book:
            raise BridgeError(404, "Archivo no encontrado")
        book_id = int(book["id"])
        code, body, headers = self._call(
            self.client.raw_get, f"/api/v1/books/{book_id}/content"
        )
        if code == 404:
            raise BridgeError(404, "Archivo no encontrado")
        if code != 200 or not isinstance(body, (bytes, bytearray)) or not body:
            raise BridgeError(502, f"Grimmory no devolvió el archivo (HTTP {code})")
        data = bytes(body)
        content_type = _header(headers, "content-type") or "application/octet-stream"
        return {
            "body": data,
            "content_type": content_type,
            "cache_control": "no-store",
            "headers": {"x-bookbridgegr-file-hash": partial_md5_bytes(data)},
        }

    def _image_response(self, path: str, missing: str):
        code, body, headers = self._call(self.client.raw_get, path)
        content_type = _header(headers, "content-type")
        if code != 200 or not isinstance(body, (bytes, bytearray)) or not body \
                or not content_type.lower().startswith("image/"):
            raise BridgeError(404, missing)
        return {
            "body": bytes(body),
            "content_type": content_type,
            "cache_control": "max-age=3600, private",
            "headers": {},
        }

    def thumbnail(self, book_id: int):
        self._require_visible_book(book_id)
        return self._image_response(
            f"/api/v1/media/book/{int(book_id)}/thumbnail", "Miniatura no encontrada"
        )

    def author_photo(self, author_id: int):
        aid = _int_id(author_id)
        if aid is None or not any(_int_id(a.get("id")) == aid for a in self._authors()):
            raise BridgeError(404, "Foto no encontrada")
        return self._image_response(
            f"/api/v1/media/author/{int(author_id)}/photo", "Foto no encontrada"
        )

    # ------------------------------------------------- estado y valoración
    def _ensure_want_shelf(self, shelves):
        shelf = self._want_shelf(shelves)
        if shelf:
            return shelf
        created = self._call(self.client.create_shelf, self._want_shelf_name())
        if not isinstance(created, dict) or created.get("id") is None:
            raise BridgeError(502, "Grimmory no devolvió la estantería creada")
        return created

    def set_read_status(self, book_id: int, payload: dict) -> dict:
        book_id = int(book_id)
        status = str((payload or {}).get("status") or "").strip().lower()
        if status not in SETTABLE_STATUSES and status not in ("rereading", "skimmed", "finished"):
            raise BridgeError(400, "Estado de lectura inválido")
        self._require_visible_book(book_id)
        try:
            shelves = self._shelves()
            want_shelf = self._want_shelf(shelves)
            if status == "want_to_read":
                shelf = want_shelf or self._ensure_want_shelf(shelves)
                self._call(self.client.assign_shelf, book_id, int(shelf["id"]), True)
                self._call(self.client.set_read_status, book_id, "UNSET")
                return {"readStatus": "want_to_read"}
            if want_shelf:
                try:
                    self.client.assign_shelf(book_id, int(want_shelf["id"]), False)
                except (NotLinkedError, GrimmoryError):
                    pass
            grim_status = GRIM_STATUS_BY_PLUGIN.get(status, "UNSET")
            self._call(self.client.set_read_status, book_id, grim_status)
            if status == "finished":
                status = "read"
            return {"readStatus": status}
        finally:
            self.invalidate_catalog()

    def set_rating(self, book_id: int, payload: dict) -> dict:
        book_id = int(book_id)
        payload = payload or {}
        if "rating" not in payload:
            raise BridgeError(400, "Falta la valoración")
        value = payload.get("rating")
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or int(value) != float(value) or not 1 <= int(value) <= 5:
                raise BridgeError(400, "La valoración debe ser un entero de 1 a 5")
        self._require_visible_book(book_id)
        try:
            if value is None:
                self._call(self.client.reset_personal_rating, book_id)
                return {"rating": None}
            self._call(self.client.set_personal_rating, book_id, int(value))
            return {"rating": int(value)}
        finally:
            self.invalidate_catalog()
