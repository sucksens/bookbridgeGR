"""Grimmory 3.7.0 falsa para pruebas del puente (solo biblioteca estándar)."""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def _fake_tz(name: str):
    try:
        return ZoneInfo(str(name or "Etc/UTC"))
    except Exception:
        return timezone.utc


def _parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def partial_md5_bytes(data: bytes) -> str:
    md5 = hashlib.md5()
    for offset in [0] + [1024 << (2 * i) for i in range(0, 11)]:
        if offset >= len(data):
            break
        block = data[offset:offset + 1024]
        md5.update(block)
        if len(block) < 1024:
            break
    return md5.hexdigest()


class FakeState:
    def __init__(self):
        self.username = "admin"
        self.password = "admin-password"
        self.access_token = "access-0"
        self.refresh_token = "refresh-0"
        self.token_counter = 0
        self.koreader_user = None  # dict username, password, passwordMD5, syncEnabled
        self.progress = {}         # document -> payload
        self.books = []            # list of dicts (ver make_book)
        self.authors = []          # list of dicts {id, name, bookCount, hasPhoto, description}
        self.author_ids = {}       # name -> id
        self.shelves = []
        self.shelf_books = {}      # shelf_id -> set(book_id)
        self.shelf_counter = 0
        self.libraries = [{"id": 1, "name": "Pruebas", "paths": [{"id": 1, "path": "/books"}]}]
        self.magic_shelves = []
        self.magic_books = {}
        self.reading_sessions = []
        self.notebook_entries = []
        self.annotations = []
        self.bookmarks = []
        self.annotation_counter = 0
        self.bookmark_counter = 0
        self.page_size_cap = 2000
        self.thumbnail_bytes = b"\xff\xd8\xff\xe0fake-jpeg"
        self.author_photo_bytes = b"\xff\xd8\xff\xe0fake-photo"
        self.requests = []
        self.requests_full = []
        self.failures = []
        self.refresh_delay_fail = False
        self.days_stats = None
        self.last_days_query = None
        self.tz = "Etc/UTC"

    def add_book(self, book_id, title, content: bytes, read_status="UNSET", rating=None,
                 book_type="EPUB", authors=None, series_name=None, series_number=None,
                 published_date=None, language="es", publisher=None, categories=None,
                 tags=None, library_id=1, library_name="Pruebas",
                 added_on="2026-12-23T16:36:00Z", last_read_time=None, file_name=None,
                 description=None, isbn10=None, isbn13=None, page_count=None,
                 subtitle=None, progress=0.0):
        authors = list(authors) if authors is not None else [f"Autor {book_id}"]
        meta = {
            "bookId": book_id, "title": title, "authors": authors,
            "language": language, "coverUpdatedOn": added_on,
        }
        if series_name is not None:
            meta["seriesName"] = series_name
            meta["seriesNumber"] = series_number
        if published_date is not None:
            meta["publishedDate"] = published_date
        if publisher is not None:
            meta["publisher"] = publisher
        if categories is not None:
            meta["categories"] = list(categories)
        if tags is not None:
            meta["tags"] = list(tags)
        if description is not None:
            meta["description"] = description
        if isbn10 is not None:
            meta["isbn10"] = isbn10
        if isbn13 is not None:
            meta["isbn13"] = isbn13
        if page_count is not None:
            meta["pageCount"] = page_count
        if subtitle is not None:
            meta["subtitle"] = subtitle
        ext = str(book_type).lower()
        filename = file_name or (title.replace(" ", "_") + "." + ext)
        book = {
            "id": book_id,
            "title": title,
            "metadata": meta,
            "readStatus": read_status,
            "personalRating": rating,
            "addedOn": added_on,
            "libraryId": library_id,
            "libraryName": library_name,
            "primaryFile": {
                "id": book_id * 10,
                "bookId": book_id,
                "fileName": filename,
                "filePath": "/books/" + filename,
                "bookType": book_type,
                "extension": ext,
                "fileSizeKb": max(1, len(content) // 1024),
                "addedOn": added_on,
            },
            "alternativeFormats": [],
            "supplementaryFiles": [],
            "shelves": [],
            "koreaderProgress": {"percentage": float(progress)},
            "_content": content,
        }
        if last_read_time is not None:
            book["lastReadTime"] = last_read_time
        self.books.append(book)
        for name in authors:
            if name not in self.author_ids:
                aid = len(self.authors) + 1
                self.author_ids[name] = aid
                self.authors.append({
                    "id": aid, "name": name, "bookCount": 0, "hasPhoto": True,
                    "description": f"Biografía de {name}",
                })
            self.authors[self.author_ids[name] - 1]["bookCount"] += 1

    def add_shelf(self, name, book_ids=None):
        self.shelf_counter += 1
        shelf = {
            "id": self.shelf_counter, "name": name, "icon": "bookmark",
            "iconType": "LUCIDE", "userId": 1, "publicShelf": False,
        }
        self.shelves.append(shelf)
        self.shelf_books[self.shelf_counter] = set(book_ids or [])
        return shelf

    def find_author(self, author_id):
        for author in self.authors:
            if author["id"] == author_id:
                return author
        return None

    def find_shelf(self, shelf_id):
        for shelf in self.shelves:
            if shelf["id"] == shelf_id:
                return shelf
        return None

    def hash_of(self, book_id):
        for book in self.books:
            if book["id"] == book_id:
                return partial_md5_bytes(book["_content"])
        raise KeyError(book_id)

    def find_book(self, book_id):
        for book in self.books:
            if book["id"] == book_id:
                return book
        return None

    def add_failure(self, method, path_prefix, status=503, times=1, headers=None, close=False):
        self.failures.append({
            "method": method.upper() if method else None,
            "prefix": path_prefix,
            "remaining": int(times),
            "status": int(status),
            "headers": dict(headers or {}),
            "close": bool(close),
        })

    def take_failure(self, method, path):
        for failure in self.failures:
            if failure["remaining"] <= 0:
                continue
            if failure["method"] and failure["method"] != method.upper():
                continue
            if not path.startswith(failure["prefix"]):
                continue
            failure["remaining"] -= 1
            return failure
        return None


def _json(handler, status, obj, headers=None):
    body = json.dumps(obj).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def _no_content(handler, status=204):
    handler.send_response(status)
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def _raw(handler, status, data: bytes, content_type: str):
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(data)


class FakeGrimmory:
    def __init__(self, state: FakeState | None = None):
        self.state = state or FakeState()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))

            def _bearer_ok(self):
                return self.headers.get("Authorization") == "Bearer " + fake.state.access_token

            def _need_jwt(self):
                if not self._bearer_ok():
                    _json(self, 401, {"message": "Unauthorized"})
                    return False
                return True

            def _inject(self, method, path):
                failure = fake.state.take_failure(method, path)
                if not failure:
                    return False
                if failure["close"]:
                    self.close_connection = True
                    try:
                        self.connection.close()
                    except OSError:
                        pass
                    return True
                _json(self, failure["status"], {"message": "fallo inyectado"},
                      failure.get("headers"))
                return True

            def _need_koreader(self):
                user = fake.state.koreader_user
                if not user:
                    _json(self, 401, {"message": "No koreader user"})
                    return False
                if (
                    self.headers.get("x-auth-user") != user["username"]
                    or (self.headers.get("x-auth-key") or "").lower() != user["passwordMD5"]
                ):
                    _json(self, 401, {"message": "KOReader unauthorized"})
                    return False
                return True

            # ------------------------------------------------------- GET
            def do_GET(self):
                url = urlsplit(self.path)
                path = url.path
                fake.state.requests.append(("GET", path))
                fake.state.requests_full.append(("GET", self.path))
                if self._inject("GET", path):
                    return
                if path.startswith("/api/v1/annotations/book/"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.rsplit("/", 1)[1])
                    _json(self, 200, [a for a in fake.state.annotations if a["bookId"] == book_id])
                    return
                if path.startswith("/api/v1/bookmarks/book/"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.rsplit("/", 1)[1])
                    _json(self, 200, [b for b in fake.state.bookmarks if b["bookId"] == book_id])
                    return
                if path.startswith("/api/v1/media/book/") and path.endswith("/thumbnail"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.split("/")[5])
                    if fake.state.find_book(book_id):
                        _raw(self, 200, fake.state.thumbnail_bytes, "image/jpeg")
                    else:
                        _json(self, 404, {"message": "Book not found"})
                    return
                if path.startswith("/api/v1/media/author/") and path.endswith("/photo"):
                    if not self._need_jwt():
                        return
                    author_id = int(path.split("/")[5])
                    author = fake.state.find_author(author_id)
                    if author and author.get("hasPhoto"):
                        _raw(self, 200, fake.state.author_photo_bytes, "image/jpeg")
                    else:
                        _raw(self, 404, b"", "")
                    return
                if path == "/api/v1/authors":
                    if not self._need_jwt():
                        return
                    _json(self, 200, [{k: v for k, v in a.items() if k != "description"}
                                      for a in fake.state.authors])
                    return
                if path.startswith("/api/v1/authors/") and path.rsplit("/", 1)[1].isdigit():
                    if not self._need_jwt():
                        return
                    author = fake.state.find_author(int(path.rsplit("/", 1)[1]))
                    if author:
                        _json(self, 200, author)
                    else:
                        _json(self, 404, {"message": "Author not found"})
                    return
                if path == "/api/v1/shelves":
                    if not self._need_jwt():
                        return
                    out = []
                    for shelf in fake.state.shelves:
                        item = dict(shelf)
                        item["bookCount"] = len(fake.state.shelf_books.get(shelf["id"], set()))
                        out.append(item)
                    _json(self, 200, out)
                    return
                if path == "/api/v1/libraries":
                    if not self._need_jwt():
                        return
                    _json(self, 200, fake.state.libraries)
                    return
                if path in ("/api/magic-shelves", "/api/v1/app/shelves/magic"):
                    if not self._need_jwt():
                        return
                    _json(self, 200, fake.state.magic_shelves)
                    return
                if path == "/api/v1/notebook":
                    if not self._need_jwt():
                        return
                    query = parse_qs(url.query)
                    raw_types = (query.get("types") or [""])[0]
                    wanted = {part.strip().upper() for part in raw_types.split(",") if part.strip()}
                    entries = [dict(entry) for entry in fake.state.notebook_entries
                               if not wanted or str(entry.get("type") or "").upper() in wanted]
                    try:
                        size = max(1, int((query.get("size") or ["50"])[0]))
                    except ValueError:
                        size = 50
                    try:
                        page = max(0, int((query.get("page") or ["0"])[0]))
                    except ValueError:
                        page = 0
                    total = len(entries)
                    total_pages = (total + size - 1) // size
                    chunk = entries[page * size:(page + 1) * size]
                    _json(self, 200, {
                        "content": chunk,
                        "page": {"size": size, "number": page, "totalElements": total,
                                 "totalPages": total_pages},
                    })
                    return
                if path == "/api/v1/user-stats/reading/dates":
                    if not self._need_jwt():
                        return
                    tz = _fake_tz(fake.state.tz)
                    counts = {}
                    for session in fake.state.reading_sessions:
                        start = _parse_time(session.get("startTime"))
                        if start is None:
                            continue
                        day = start.astimezone(tz).date().isoformat()
                        counts[day] = counts.get(day, 0) + 1
                    _json(self, 200, [{"date": day, "count": count}
                                      for day, count in sorted(counts.items())])
                    return
                if path == "/api/v1/stats/reading/week":
                    if not self._need_jwt():
                        return
                    query = parse_qs(url.query)
                    week = (query.get("week") or [""])[0]
                    tz = _fake_tz((query.get("tz") or [fake.state.tz])[0])
                    rows = []
                    for session in fake.state.reading_sessions:
                        start = _parse_time(session.get("startTime"))
                        end = _parse_time(session.get("endTime")) or start
                        if start is None:
                            continue
                        iso = start.astimezone(tz).date().isocalendar()
                        key = f"{iso.year}-W{iso.week:02d}"
                        if key != week:
                            continue
                        book = fake.state.find_book(int(session.get("bookId") or 0))
                        primary = (book or {}).get("primaryFile") or {}
                        rows.append({
                            "bookId": session.get("bookId"),
                            "title": (book or {}).get("title") or session.get("title") or "",
                            "format": primary.get("bookType") or "EPUB",
                            "start": session.get("startTime"),
                            "end": session.get("endTime") or session.get("startTime"),
                        })
                    rows.sort(key=lambda row: (row.get("start") or "", row.get("bookId") or 0))
                    _json(self, 200, {"rows": rows, "truncated": False})
                    return
                if path.startswith("/api/v1/reading-sessions/book/"):
                    if not self._need_jwt():
                        return
                    last = path.rsplit("/", 1)[1]
                    if not last.isdigit():
                        _json(self, 404, {"message": "Not found"})
                        return
                    book_id = int(last)
                    query = parse_qs(url.query)
                    try:
                        size = max(1, int((query.get("size") or ["5"])[0]))
                    except ValueError:
                        size = 5
                    if size > 100:
                        _json(self, 400, {"message": "getReadingSessionsForBook.size: must be less than or equal to 100",
                                          "status": 400})
                        return
                    try:
                        page = max(0, int((query.get("page") or ["0"])[0]))
                    except ValueError:
                        page = 0
                    book = fake.state.find_book(book_id)
                    primary = (book or {}).get("primaryFile") or {}
                    items = []
                    for index, session in enumerate(fake.state.reading_sessions):
                        if int(session.get("bookId") or 0) != book_id:
                            continue
                        items.append({
                            "id": session.get("id", index + 1),
                            "bookId": book_id,
                            "bookTitle": (book or {}).get("title") or "",
                            "bookType": primary.get("bookType") or "EPUB",
                            "startTime": session.get("startTime"),
                            "endTime": session.get("endTime"),
                            "durationSeconds": session.get("durationSeconds") or 0,
                            "startProgress": session.get("startProgress"),
                            "endProgress": session.get("endProgress"),
                            "progressDelta": session.get("progressDelta"),
                            "createdAt": session.get("createdAt") or session.get("endTime"),
                        })
                    items.sort(key=lambda item: item.get("startTime") or "", reverse=True)
                    total = len(items)
                    total_pages = (total + size - 1) // size
                    chunk = items[page * size:(page + 1) * size]
                    _json(self, 200, {
                        "content": chunk,
                        "page": {"size": size, "number": page, "totalElements": total,
                                 "totalPages": total_pages},
                    })
                    return
                if path.startswith("/api/v1/app/shelves/magic/") and path.endswith("/books"):
                    if not self._need_jwt():
                        return
                    sid = int(path.split("/")[6])
                    if sid not in fake.state.magic_books:
                        _json(self, 404, {"message": "Magic shelf not found"})
                        return
                    members = fake.state.magic_books[sid]
                    content = [{"id": b["id"]} for b in fake.state.books if b["id"] in members]
                    _json(self, 200, {
                        "content": content, "page": 0, "size": len(content),
                        "totalElements": len(content), "totalPages": 1,
                        "hasNext": False, "hasPrevious": False,
                    })
                    return
                if path == "/api/v1/koreader-users/me":
                    if not self._need_jwt():
                        return
                    if not fake.state.koreader_user:
                        _json(self, 404, {"message": "Koreader user not found"})
                        return
                    user = dict(fake.state.koreader_user)
                    _json(self, 200, user)
                    return
                if path == "/api/v1/users/me":
                    if not self._need_jwt():
                        return
                    _json(self, 200, {"id": 1, "username": "admin", "name": "Admin"})
                    return
                if path == "/api/v1/stats/reading/days":
                    if not self._need_jwt():
                        return
                    query = parse_qs(url.query)
                    fake.state.last_days_query = {key: values[0] for key, values in query.items() if values}
                    stats = fake.state.days_stats or {
                        "rows": [], "streaks": {"current": 0, "longest": 0, "readingDays": 0},
                    }
                    _json(self, 200, stats)
                    return
                if path == "/api/v1/books/page":
                    if not self._need_jwt():
                        return
                    query = parse_qs(url.query)
                    size = min(int((query.get("size") or ["100"])[0]), fake.state.page_size_cap)
                    offset = int((query.get("cursor") or ["0"])[0])
                    books = list(fake.state.books)
                    for facet in query.get("facet", []):
                        if facet.startswith("shelf:"):
                            try:
                                shelf_id = int(facet.split(":", 1)[1])
                            except ValueError:
                                shelf_id = None
                            allowed = fake.state.shelf_books.get(shelf_id, set())
                            books = [b for b in books if b["id"] in allowed]
                    chunk = books[offset:offset + size]
                    items = [{k: v for k, v in b.items() if not k.startswith("_")} for b in chunk]
                    links = [{"rel": "self", "href": path}]
                    if offset + size < len(books):
                        next_params = [(k, v) for k, vs in query.items()
                                       if k not in ("size", "cursor") for v in vs]
                        next_params += [("size", str(size)), ("cursor", str(offset + size))]
                        links.append({"rel": "next", "href": "/api/v1/books/page?" + urlencode(next_params)})
                    _json(self, 200, {
                        "content": items,
                        "page": {"number": 0, "size": size, "totalElements": len(books), "totalPages": 1},
                        "links": links,
                    })
                    return
                if path.startswith("/api/v1/books/") and path.endswith("/content"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.split("/")[4])
                    book = fake.state.find_book(book_id)
                    if not book:
                        _json(self, 404, {"message": "Book not found"})
                        return
                    data = book["_content"]
                    rng = self.headers.get("Range")
                    if not rng:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/epub+zip")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    start, end = [int(x) for x in rng.replace("bytes=", "").split("-")]
                    if start >= len(data):
                        _json(self, 416, {"message": "Range Not Satisfiable"},
                              {"Content-Range": f"bytes */{len(data)}"})
                        return
                    payload = data[start:min(end + 1, len(data))]
                    self.send_response(206)
                    self.send_header("Content-Type", "application/epub+zip")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Content-Range", f"bytes {start}-{start + len(payload) - 1}/{len(data)}")
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if path.startswith("/api/v1/books/"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.split("/")[4])
                    book = fake.state.find_book(book_id)
                    if not book:
                        _json(self, 404, {"message": "Book not found"})
                        return
                    _json(self, 200, {k: v for k, v in book.items() if not k.startswith("_")})
                    return
                if path.startswith("/api/koreader/syncs/progress/"):
                    if not self._need_koreader():
                        return
                    document = path.rsplit("/", 1)[1]
                    payload = fake.state.progress.get(document)
                    if not payload:
                        _json(self, 404, {"message": "No progress found for user and book"})
                        return
                    _json(self, 200, payload)
                    return
                _json(self, 404, {"message": "Not found"})

            # ------------------------------------------------------- HEAD
            def do_HEAD(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("HEAD", path))
                fake.state.requests_full.append(("HEAD", self.path))
                if self._inject("HEAD", path):
                    return
                if path.startswith("/api/v1/books/") and path.endswith("/content"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.split("/")[4])
                    book = fake.state.find_book(book_id)
                    if not book:
                        _json(self, 404, {"message": "Book not found"})
                        return
                    data = book["_content"]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/epub+zip")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            # ------------------------------------------------------- PUT
            def do_PUT(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("PUT", path))
                fake.state.requests_full.append(("PUT", self.path))
                body = self._body()
                if self._inject("PUT", path):
                    return
                if path.startswith("/api/v1/annotations/") and path.rsplit("/", 1)[1].isdigit():
                    if not self._need_jwt():
                        return
                    ann_id = int(path.rsplit("/", 1)[1])
                    for ann in fake.state.annotations:
                        if ann["id"] == ann_id:
                            for key in ("color", "style", "note"):
                                if key in (body or {}):
                                    ann[key] = body[key]
                            _json(self, 200, ann)
                            return
                    _json(self, 404, {"message": "Annotation not found"})
                    return
                if path.startswith("/api/v1/bookmarks/") and path.rsplit("/", 1)[1].isdigit():
                    if not self._need_jwt():
                        return
                    bm_id = int(path.rsplit("/", 1)[1])
                    for bm in fake.state.bookmarks:
                        if bm["id"] == bm_id:
                            for key in ("title", "notes"):
                                if key in (body or {}):
                                    bm[key] = body[key]
                            _json(self, 200, bm)
                            return
                    _json(self, 404, {"message": "Bookmark not found"})
                    return
                if path == "/api/v1/koreader-users/me":
                    if not self._need_jwt():
                        return
                    username = body.get("username") or ""
                    password = body.get("password") or ""
                    existing = fake.state.koreader_user or {"syncEnabled": False}
                    user = {
                        "id": 1,
                        "username": username,
                        "password": password,
                        "passwordMD5": hashlib.md5(password.encode()).hexdigest(),
                        "syncEnabled": existing.get("syncEnabled", False),
                    }
                    fake.state.koreader_user = user
                    _json(self, 200, user)
                    return
                if path == "/api/v1/books/personal-rating":
                    if not self._need_jwt():
                        return
                    out = []
                    for book_id in body.get("ids") or []:
                        book = fake.state.find_book(book_id)
                        if book:
                            book["personalRating"] = body.get("rating")
                            out.append({"bookId": book_id, "personalRating": body.get("rating")})
                    _json(self, 200, out)
                    return
                if path == "/api/koreader/syncs/progress":
                    if not self._need_koreader():
                        return
                    document = body.get("document")
                    book = next((b for b in fake.state.books if fake.state.hash_of(b["id"]) == document), None)
                    if book is None:
                        _json(self, 404, {"message": "Book not found for hash " + str(document)})
                        return
                    payload = {
                        "timestamp": 1798000000,
                        "document": document,
                        "percentage": body.get("percentage"),
                        "progress": body.get("progress"),
                        "device": body.get("device"),
                        "device_id": body.get("device_id"),
                    }
                    fake.state.progress[document] = payload
                    pct = float(body.get("percentage") or 0)
                    book["readStatus"] = "READ" if pct >= 0.995 else ("READING" if pct >= 0.25 else "UNREAD")
                    _json(self, 200, {"status": "progress updated"})
                    return
                _json(self, 404, {"message": "Not found"})

            # ------------------------------------------------------ PATCH
            def do_PATCH(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("PATCH", path))
                fake.state.requests_full.append(("PATCH", self.path))
                if self._inject("PATCH", path):
                    return
                if path == "/api/v1/koreader-users/me/sync":
                    if not self._need_jwt():
                        return
                    enabled = parse_qs(urlsplit(self.path).query).get("enabled", ["false"])[0] == "true"
                    if fake.state.koreader_user:
                        fake.state.koreader_user["syncEnabled"] = enabled
                    _no_content(self)
                    return
                _json(self, 404, {"message": "Not found"})

            # ------------------------------------------------------- POST
            def do_POST(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("POST", path))
                fake.state.requests_full.append(("POST", self.path))
                body = self._body()
                if self._inject("POST", path):
                    return
                if path == "/api/v1/auth/login":
                    if body.get("username") == fake.state.username and body.get("password") == fake.state.password:
                        fake.state.token_counter += 1
                        fake.state.access_token = f"access-{fake.state.token_counter}"
                        fake.state.refresh_token = f"refresh-{fake.state.token_counter}"
                        _json(self, 200, {
                            "accessToken": fake.state.access_token,
                            "refreshToken": fake.state.refresh_token,
                            "expires": 7200,
                        })
                    else:
                        _json(self, 401, {"message": "Invalid credentials"})
                    return
                if path == "/api/v1/auth/refresh":
                    if fake.state.refresh_delay_fail:
                        _json(self, 401, {"message": "Refresh token not valid yet"})
                        return
                    if body.get("refreshToken") != fake.state.refresh_token:
                        _json(self, 401, {"message": "Invalid or expired refresh token"})
                        return
                    fake.state.token_counter += 1
                    fake.state.access_token = f"access-{fake.state.token_counter}"
                    fake.state.refresh_token = f"refresh-{fake.state.token_counter}"
                    _json(self, 200, {
                        "accessToken": fake.state.access_token,
                        "refreshToken": fake.state.refresh_token,
                        "expires": 7200,
                    })
                    return
                if path == "/api/v1/books/status":
                    if not self._need_jwt():
                        return
                    out = []
                    for book_id in body.get("bookIds") or []:
                        book = fake.state.find_book(book_id)
                        if book:
                            book["readStatus"] = body.get("status")
                            out.append({"bookId": book_id, "readStatus": body.get("status")})
                    _json(self, 200, out)
                    return
                if path == "/api/v1/shelves":
                    if not self._need_jwt():
                        return
                    fake.state.shelf_counter += 1
                    shelf = {
                        "id": fake.state.shelf_counter, "name": body.get("name"),
                        "icon": body.get("icon") or "bookmark",
                        "iconType": body.get("iconType") or "LUCIDE",
                        "userId": 1, "publicShelf": False,
                    }
                    fake.state.shelves.append(shelf)
                    fake.state.shelf_books[shelf["id"]] = set()
                    _json(self, 201, {**shelf, "bookCount": 0})
                    return
                if path == "/api/v1/books/shelves":
                    if not self._need_jwt():
                        return
                    book_ids = [int(b) for b in (body.get("bookIds") or [])]
                    for sid in body.get("shelvesToAssign") or []:
                        fake.state.shelf_books.setdefault(int(sid), set()).update(book_ids)
                    for sid in body.get("shelvesToUnassign") or []:
                        fake.state.shelf_books.setdefault(int(sid), set()).difference_update(book_ids)
                    _json(self, 200, [])
                    return
                if path == "/api/v1/reading-sessions":
                    if not self._need_jwt():
                        return
                    fake.state.reading_sessions.append(body)
                    _no_content(self, 202)
                    return
                if path == "/api/v1/annotations":
                    if not self._need_jwt():
                        return
                    fake.state.annotation_counter += 1
                    now = "2026-12-23T12:00:00.000"
                    ann = {
                        "id": fake.state.annotation_counter, "userId": 1,
                        "bookId": body.get("bookId"), "cfi": body.get("cfi"),
                        "text": body.get("text"), "color": body.get("color"),
                        "style": body.get("style"), "note": body.get("note"),
                        "chapterTitle": body.get("chapterTitle"),
                        "createdAt": now, "updatedAt": now,
                    }
                    if any(a["bookId"] == ann["bookId"] and a["cfi"] == ann["cfi"]
                           for a in fake.state.annotations):
                        _json(self, 409, {"message": "Annotation already exists at this location"})
                        return
                    fake.state.annotations.append(ann)
                    _json(self, 200, ann)
                    return
                if path == "/api/v1/bookmarks":
                    if not self._need_jwt():
                        return
                    fake.state.bookmark_counter += 1
                    now = "2026-12-23T12:00:00.000"
                    bm = {
                        "id": fake.state.bookmark_counter, "userId": 1,
                        "bookId": body.get("bookId"), "cfi": body.get("cfi"),
                        "positionMs": None, "trackIndex": None, "pageNumber": None,
                        "title": body.get("title"), "color": None, "notes": None,
                        "priority": 3, "createdAt": now, "updatedAt": now,
                    }
                    fake.state.bookmarks.append(bm)
                    _json(self, 200, bm)
                    return
                if path == "/api/v1/books/reset-personal-rating":
                    if not self._need_jwt():
                        return
                    out = []
                    for book_id in body or []:
                        book = fake.state.find_book(book_id)
                        if book:
                            book["personalRating"] = None
                            out.append({"bookId": book_id, "personalRating": None})
                    _json(self, 200, out)
                    return
                _json(self, 404, {"message": "Not found"})

            def do_DELETE(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("DELETE", path))
                fake.state.requests_full.append(("DELETE", self.path))
                if self._inject("DELETE", path):
                    return
                if not self._need_jwt():
                    return
                if path.startswith("/api/v1/annotations/"):
                    ann_id = int(path.rsplit("/", 1)[1])
                    before = len(fake.state.annotations)
                    fake.state.annotations = [a for a in fake.state.annotations if a["id"] != ann_id]
                    if len(fake.state.annotations) == before:
                        _json(self, 404, {"message": "Annotation not found"})
                    else:
                        _no_content(self, 204)
                    return
                if path.startswith("/api/v1/bookmarks/"):
                    bm_id = int(path.rsplit("/", 1)[1])
                    before = len(fake.state.bookmarks)
                    fake.state.bookmarks = [b for b in fake.state.bookmarks if b["id"] != bm_id]
                    if len(fake.state.bookmarks) == before:
                        _json(self, 404, {"message": "Bookmark not found"})
                    else:
                        _no_content(self, 204)
                    return
                _json(self, 404, {"message": "Not found"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._server.shutdown()
        self._server.server_close()


def http_json(method: str, url: str, body: Any = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None), dict(resp.headers)
    except Exception as err:  # HTTPError
        if hasattr(err, "read"):
            raw = err.read()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = raw
            return err.code, parsed, dict(err.headers)
        raise
