"""Grimmory 3.7.0 falsa para pruebas del puente (solo biblioteca estándar)."""
from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen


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
        self.reading_sessions = []
        self.annotations = []
        self.bookmarks = []
        self.book_notes = []
        self.annotation_counter = 0
        self.bookmark_counter = 0
        self.book_note_counter = 0
        self.page_size_cap = 100
        self.requests = []
        self.refresh_delay_fail = False

    def add_book(self, book_id, title, content: bytes, read_status="UNSET", rating=None,
                 book_type="EPUB"):
        book = {
            "id": book_id,
            "title": title,
            "readStatus": read_status,
            "personalRating": rating,
            "primaryFile": {
                "id": book_id * 10,
                "bookId": book_id,
                "fileName": title.replace(" ", "_") + ".epub",
                "bookType": book_type,
                "fileSizeKb": max(1, len(content) // 1024),
            },
            "_content": content,
        }
        self.books.append(book)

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
                if path.startswith("/api/v1/book-notes/book/"):
                    if not self._need_jwt():
                        return
                    book_id = int(path.rsplit("/", 1)[1])
                    _json(self, 200, [n for n in fake.state.book_notes if n["bookId"] == book_id])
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
                if path == "/api/v1/books/page":
                    if not self._need_jwt():
                        return
                    query = parse_qs(url.query)
                    size = min(int((query.get("size") or ["100"])[0]), fake.state.page_size_cap)
                    offset = int((query.get("cursor") or ["0"])[0])
                    books = fake.state.books
                    chunk = books[offset:offset + size]
                    items = [{k: v for k, v in b.items() if not k.startswith("_")} for b in chunk]
                    links = [{"rel": "self", "href": path}]
                    if offset + size < len(books):
                        links.append({"rel": "next", "href": f"/api/v1/books/page?size={size}&cursor={offset + size}"})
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

            # ------------------------------------------------------- PUT
            def do_PUT(self):
                path = urlsplit(self.path).path
                fake.state.requests.append(("PUT", path))
                body = self._body()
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
                body = self._body()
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
                if path == "/api/v1/book-notes":
                    if not self._need_jwt():
                        return
                    now = "2026-12-23T12:00:00.000"
                    note_id = body.get("id")
                    if note_id is not None:
                        for note in fake.state.book_notes:
                            if note["id"] == int(note_id):
                                if "title" in body:
                                    note["title"] = body.get("title")
                                if "content" in body:
                                    note["content"] = body.get("content")
                                note["updatedAt"] = now
                                _json(self, 200, note)
                                return
                    fake.state.book_note_counter += 1
                    note = {
                        "id": fake.state.book_note_counter, "userId": 1,
                        "bookId": body.get("bookId"), "title": body.get("title"),
                        "content": body.get("content"), "createdAt": now, "updatedAt": now,
                    }
                    fake.state.book_notes.append(note)
                    _json(self, 200, note)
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
                if path.startswith("/api/v1/book-notes/"):
                    note_id = int(path.rsplit("/", 1)[1])
                    before = len(fake.state.book_notes)
                    fake.state.book_notes = [n for n in fake.state.book_notes if n["id"] != note_id]
                    if len(fake.state.book_notes) == before:
                        _json(self, 404, {"message": "Note not found"})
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
