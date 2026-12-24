"""Cliente de la API de Grimmory 3.7.0 para el puente bookbridgeGR."""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

LOG = logging.getLogger("bookbridgegr.grimmory")
PARTIAL_MD5_OFFSETS = [0] + [1024 << (2 * i) for i in range(0, 11)]
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
SAFE_RETRY_METHODS = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}


def partial_md5_bytes(data: bytes) -> str:
    """MD5 parcial de KOReader (mismos bloques que el índice B3)."""
    md5 = hashlib.md5()
    for offset in PARTIAL_MD5_OFFSETS:
        if offset >= len(data):
            break
        block = data[offset:offset + 1024]
        if not block:
            break
        md5.update(block)
        if len(block) < 1024:
            break
    return md5.hexdigest()


class NotLinkedError(Exception):
    """No hay cuenta de Grimmory enlazada en el registro."""


class GrimmoryError(Exception):
    """Error hablando con Grimmory (transporte o respuesta no esperada)."""

    def __init__(self, status: int, message: str, data=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data


class GrimmoryClient:
    def __init__(self, store, config):
        self.store = store
        self.config = config
        self._token_lock = threading.RLock()
        self._access_token = None
        self._access_expires_at = 0.0
        concurrency = max(1, int(getattr(config, "upstream_concurrency", 4) or 4))
        self._semaphore = threading.BoundedSemaphore(concurrency)
        self._sleep = time.sleep

    # ------------------------------------------------------------- transporte
    def _http(self, method: str, url: str, body=None, headers=None, raw=False):
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Accept", "application/json")
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        timeout = self.config.upstream_timeout
        if raw:
            timeout = getattr(self.config, "download_timeout", timeout) or timeout
        with self._semaphore:
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = resp.read()
                    if raw:
                        return resp.status, payload, dict(resp.headers)
                    return resp.status, self._decode(payload), dict(resp.headers)
            except urllib.error.HTTPError as err:
                try:
                    payload = err.read()
                except (http.client.IncompleteRead, OSError) as read_err:
                    # Grimmory puede declarar un Content-Length mayor que el cuerpo
                    # de error (p. ej. 500 al leer una carpeta como archivo).
                    payload = getattr(read_err, "partial", b"") or b""
                if raw:
                    return err.code, payload, dict(err.headers)
                return err.code, self._decode(payload), dict(err.headers)
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as err:
                reason = getattr(err, "reason", err)
                raise GrimmoryError(0, f"No se pudo conectar con Grimmory: {reason}")

    def _retry_limit(self, method: str) -> int:
        if method.upper() not in SAFE_RETRY_METHODS:
            return 0
        try:
            return max(0, min(int(getattr(self.config, "upstream_retries", 2) or 0), 10))
        except (TypeError, ValueError):
            return 0

    def _retry_delay(self, attempt: int, headers=None) -> float:
        try:
            base = max(0.0, float(getattr(self.config, "upstream_backoff_seconds", 0.25) or 0.0))
            cap = max(0.0, float(getattr(self.config, "upstream_backoff_max_seconds", 2.0) or 0.0))
        except (TypeError, ValueError):
            base, cap = 0.25, 2.0
        delay = base * (2 ** max(0, attempt))
        for key, value in (headers or {}).items():
            if str(key).lower() == "retry-after":
                try:
                    retry_after = float(str(value).strip())
                except ValueError:
                    retry_after = 0.0
                if retry_after > 0:
                    delay = max(delay, retry_after)
                break
        return min(delay, cap) if cap > 0 else 0.0

    @staticmethod
    def _decode(payload):
        if not payload:
            return None
        try:
            return json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return payload[:500].decode("utf-8", "replace")

    @staticmethod
    def _message(data, default="Error de Grimmory"):
        if isinstance(data, dict):
            msg = data.get("message") or data.get("error")
            if msg:
                return str(msg)
        if isinstance(data, str) and data:
            return data
        return default

    # --------------------------------------------------------------- tokens
    def _account(self):
        account = self.store.get_account()
        if not account:
            raise NotLinkedError("No hay ninguna cuenta de Grimmory enlazada")
        return account

    def _refresh(self, stale_token=None) -> str:
        with self._token_lock:
            if (
                self._access_token
                and self._access_token != stale_token
                and time.time() < self._access_expires_at
            ):
                return self._access_token
            account = self._account()
            try:
                refresh_token = self.store.get_refresh_token(self.config.secret)
            except Exception as err:
                raise GrimmoryError(
                    401,
                    "No se pudo descifrar el refresh token guardado; vuelve a enlazar la cuenta "
                    "(¿cambió BRIDGE_SECRET?)",
                ) from err
            status, data, _ = self._http(
                "POST",
                account["grimmory_url"].rstrip("/") + "/api/v1/auth/refresh",
                {"refreshToken": refresh_token},
            )
            if status != 200 or not isinstance(data, dict) or "accessToken" not in data:
                if status == 401:
                    raise GrimmoryError(
                        401,
                        "No se pudo renovar la sesión con Grimmory; vuelve a enlazar la cuenta "
                        f"({self._message(data, 'refresh rechazado')})",
                        data,
                    )
                raise GrimmoryError(
                    status if status and status != 200 else 502,
                    "No se pudo renovar la sesión con Grimmory "
                    f"({self._message(data, 'error temporal')})",
                    data,
                )
            if data.get("refreshToken"):
                self.store.update_refresh_token(data["refreshToken"], self.config.secret)
            self._access_token = data["accessToken"]
            self._access_expires_at = time.time() + max(60, int(data.get("expires") or 7200) - 60)
            return self._access_token

    def _ensure_access(self) -> str:
        with self._token_lock:
            if self._access_token and time.time() < self._access_expires_at:
                return self._access_token
            return self._refresh()

    def reset_tokens(self) -> None:
        with self._token_lock:
            self._access_token = None
            self._access_expires_at = 0.0

    # ---------------------------------------------------------------- enlace
    def link(self, grimmory_url, username, password, koreader_username, koreader_password) -> dict:
        """Enlaza la cuenta: login, credenciales KOReader y refresh token cifrado."""
        base = self._normalize_url(grimmory_url)
        status, data, _ = self._http(
            "POST", base + "/api/v1/auth/login", {"username": username, "password": password}
        )
        if status != 200 or not isinstance(data, dict) or not data.get("accessToken"):
            raise GrimmoryError(status if status else 502, self._message(data, "Credenciales de Grimmory rechazadas"), data)
        access = data["accessToken"]
        refresh = data.get("refreshToken")
        if not refresh:
            raise GrimmoryError(502, "Grimmory no devolvió refresh token", data)

        auth = {"Authorization": "Bearer " + access}
        # Crea o actualiza las credenciales KOReader de la cuenta (el plugin usa estas).
        status, ko_user, _ = self._http(
            "PUT", base + "/api/v1/koreader-users/me",
            {"username": koreader_username, "password": koreader_password}, headers=auth,
        )
        if status != 200 or not isinstance(ko_user, dict) or not ko_user.get("passwordMD5"):
            raise GrimmoryError(status if status else 502, self._message(ko_user, "No se pudieron guardar las credenciales KOReader"), ko_user)
        status, err_body, _ = self._http(
            "PATCH", base + "/api/v1/koreader-users/me/sync?enabled=true", headers=auth
        )
        if status not in (200, 204):
            raise GrimmoryError(status if status else 502, self._message(err_body, "No se pudo habilitar la sincronización KOReader"), err_body)

        self.store.save_account(
            base, username, refresh, self.config.secret,
            ko_user.get("username") or koreader_username,
            ko_user["passwordMD5"].lower(),
        )
        self.store.clear_book_states()
        with self._token_lock:
            self._access_token = access
            self._access_expires_at = time.time() + max(60, int(data.get("expires") or 7200) - 60)
        return {"grimmory_url": base, "username": username,
                "koreader_username": ko_user.get("username") or koreader_username}

    @staticmethod
    def _normalize_url(value: str) -> str:
        url = (value or "").strip().rstrip("/")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise GrimmoryError(400, "La dirección de Grimmory debe empezar por http:// o https://")
        return url

    def unlink(self) -> None:
        self.store.clear_account()
        self.reset_tokens()

    # ----------------------------------------------------------- API (JWT)
    def request(self, method: str, path: str, body=None, headers=None, raw=False):
        account = self._account()
        base = account["grimmory_url"].rstrip("/")
        url = path if path.startswith("http") else base + path
        limit = self._retry_limit(method)
        transient = 0
        refreshed = False
        while True:
            token = self._ensure_access()
            hdrs = {"Authorization": "Bearer " + token}
            if headers:
                hdrs.update(headers)
            try:
                status, data, resp_headers = self._http(method, url, body, hdrs, raw=raw)
            except GrimmoryError as err:
                if err.status == 0 and transient < limit:
                    delay = self._retry_delay(transient)
                    transient += 1
                    LOG.warning("Grimmory inaccesible en %s %s; reintento %s/%s en %.2fs",
                                method, path, transient, limit, delay)
                    self._sleep(delay)
                    continue
                raise
            if status == 401 and not refreshed:
                refreshed = True
                self._refresh(stale_token=token)
                continue
            if status in RETRYABLE_STATUS and transient < limit:
                delay = self._retry_delay(transient, resp_headers)
                transient += 1
                LOG.warning("Grimmory respondió %s en %s %s; reintento %s/%s en %.2fs",
                            status, method, path, transient, limit, delay)
                self._sleep(delay)
                continue
            return status, data, resp_headers

    def koreader_native(self, method: str, path: str, body=None):
        account = self._account()
        base = account["grimmory_url"].rstrip("/")
        headers = {
            "x-auth-user": account["koreader_username"],
            "x-auth-key": account["koreader_password_md5"],
        }
        limit = self._retry_limit(method)
        transient = 0
        while True:
            try:
                status, data, resp_headers = self._http(method, base + path, body, headers)
            except GrimmoryError as err:
                if err.status == 0 and transient < limit:
                    delay = self._retry_delay(transient)
                    transient += 1
                    LOG.warning("Grimmory inaccesible en %s %s; reintento %s/%s en %.2fs",
                                method, path, transient, limit, delay)
                    self._sleep(delay)
                    continue
                raise
            if status in RETRYABLE_STATUS and transient < limit:
                delay = self._retry_delay(transient, resp_headers)
                transient += 1
                LOG.warning("Grimmory respondió %s en %s %s; reintento %s/%s en %.2fs",
                            status, method, path, transient, limit, delay)
                self._sleep(delay)
                continue
            return status, data, resp_headers

    def fetch_koreader_user(self):
        status, data, _ = self.request("GET", "/api/v1/koreader-users/me")
        if status == 200 and isinstance(data, dict) and data.get("passwordMD5"):
            self.store.update_koreader_credentials(
                data.get("username") or "", str(data["passwordMD5"]).lower()
            )
            return data
        return None

    def get_book(self, book_id: int):
        status, data, _ = self.request("GET", f"/api/v1/books/{int(book_id)}")
        if status != 200 or not isinstance(data, dict):
            raise GrimmoryError(status if status else 502, self._message(data, f"Libro {book_id} no disponible"), data)
        return data

    def set_read_status(self, book_id: int, status: str) -> None:
        code, data, _ = self.request(
            "POST", "/api/v1/books/status", {"bookIds": [int(book_id)], "status": status}
        )
        if code != 200:
            raise GrimmoryError(code if code else 502, self._message(data, "No se pudo guardar el estado"), data)

    def set_personal_rating(self, book_id: int, rating: int) -> None:
        code, data, _ = self.request(
            "PUT", "/api/v1/books/personal-rating", {"ids": [int(book_id)], "rating": int(rating)}
        )
        if code != 200:
            raise GrimmoryError(code if code else 502, self._message(data, "No se pudo guardar la valoración"), data)

    def reset_personal_rating(self, book_id: int) -> None:
        code, data, _ = self.request(
            "POST", "/api/v1/books/reset-personal-rating", [int(book_id)]
        )
        if code != 200:
            raise GrimmoryError(code if code else 502, self._message(data, "No se pudo borrar la valoración"), data)

    def create_reading_session(self, payload: dict) -> None:
        code, data, _ = self.request("POST", "/api/v1/reading-sessions", payload)
        if code not in (200, 201, 202):
            raise GrimmoryError(code if code else 502, self._message(data, "No se pudo crear la sesión de lectura"), data)

    # ------------------------------------------- anotaciones y marcadores
    def _expect(self, code, data, allowed, default):
        if code not in allowed:
            raise GrimmoryError(code if code else 502, self._message(data, default), data)

    def list_annotations(self, book_id: int):
        code, data, _ = self.request("GET", f"/api/v1/annotations/book/{int(book_id)}")
        self._expect(code, data, (200,), "No se pudieron listar las anotaciones")
        return data if isinstance(data, list) else []

    def create_annotation(self, body: dict) -> dict:
        code, data, _ = self.request("POST", "/api/v1/annotations", body)
        self._expect(code, data, (200, 201), "No se pudo crear la anotación")
        return data if isinstance(data, dict) else {}

    def update_annotation(self, annotation_id: int, body: dict) -> dict:
        code, data, _ = self.request("PUT", f"/api/v1/annotations/{int(annotation_id)}", body)
        self._expect(code, data, (200, 204), "No se pudo actualizar la anotación")
        return data if isinstance(data, dict) else {}

    def delete_annotation(self, annotation_id: int) -> None:
        code, data, _ = self.request("DELETE", f"/api/v1/annotations/{int(annotation_id)}")
        if code == 404:
            return
        self._expect(code, data, (200, 204), "No se pudo borrar la anotación")

    def list_bookmarks(self, book_id: int):
        code, data, _ = self.request("GET", f"/api/v1/bookmarks/book/{int(book_id)}")
        self._expect(code, data, (200,), "No se pudieron listar los marcadores")
        return data if isinstance(data, list) else []

    def create_bookmark(self, body: dict) -> dict:
        code, data, _ = self.request("POST", "/api/v1/bookmarks", body)
        self._expect(code, data, (200, 201), "No se pudo crear el marcador")
        return data if isinstance(data, dict) else {}

    def update_bookmark(self, bookmark_id: int, body: dict) -> dict:
        code, data, _ = self.request("PUT", f"/api/v1/bookmarks/{int(bookmark_id)}", body)
        self._expect(code, data, (200, 204), "No se pudo actualizar el marcador")
        return data if isinstance(data, dict) else {}

    def delete_bookmark(self, bookmark_id: int) -> None:
        code, data, _ = self.request("DELETE", f"/api/v1/bookmarks/{int(bookmark_id)}")
        if code == 404:
            return
        self._expect(code, data, (200, 204), "No se pudo borrar el marcador")

    # ------------------------------------------------------ catálogo (F4)
    def get_book_detail(self, book_id: int) -> dict:
        code, data, _ = self.request("GET", f"/api/v1/books/{int(book_id)}?withDescription=true")
        self._expect(code, data, (200,), "No se pudo leer la ficha del libro")
        if not isinstance(data, dict):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al leer la ficha")
        return data

    def content_length(self, book_id: int):
        code, _data, headers = self.request("HEAD", f"/api/v1/books/{int(book_id)}/content")
        if code == 200:
            for key, value in (headers or {}).items():
                if key.lower() == "content-length":
                    try:
                        return int(value)
                    except (TypeError, ValueError):
                        return None
        return None

    def raw_get(self, path: str, headers=None):
        return self.request("GET", path, headers=headers, raw=True)

    def list_authors(self):
        code, data, _ = self.request("GET", "/api/v1/authors")
        self._expect(code, data, (200,), "No se pudieron listar los autores")
        if not isinstance(data, list):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al listar autores")
        return data

    def get_author(self, author_id: int) -> dict:
        code, data, _ = self.request("GET", f"/api/v1/authors/{int(author_id)}")
        self._expect(code, data, (200,), "No se pudo leer el autor")
        return data if isinstance(data, dict) else {}

    def list_shelves(self):
        code, data, _ = self.request("GET", "/api/v1/shelves")
        self._expect(code, data, (200,), "No se pudieron listar las estanterías")
        if not isinstance(data, list):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al listar estanterías")
        return data

    def create_shelf(self, name: str) -> dict:
        code, data, _ = self.request("POST", "/api/v1/shelves", {"name": name})
        self._expect(code, data, (200, 201), "No se pudo crear la estantería")
        if not isinstance(data, dict):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al crear la estantería")
        return data

    def assign_shelf(self, book_id: int, shelf_id: int, assign: bool = True) -> None:
        body = {
            "bookIds": [int(book_id)],
            "shelvesToAssign": [int(shelf_id)] if assign else [],
            "shelvesToUnassign": [] if assign else [int(shelf_id)],
        }
        code, data, _ = self.request("POST", "/api/v1/books/shelves", body)
        self._expect(code, data, (200, 204), "No se pudo actualizar la estantería")

    def shelf_book_ids(self, shelf_id: int):
        ids = []
        path = f"/api/v1/books/page?size=100&facet=shelf%3A{int(shelf_id)}"
        for _ in range(500):
            code, data, _ = self.request("GET", path)
            self._expect(code, data, (200,), "No se pudieron leer los libros de la estantería")
            if not isinstance(data, dict):
                raise GrimmoryError(502, "Respuesta inesperada de Grimmory al leer una estantería")
            for item in data.get("content") or []:
                if isinstance(item, dict) and isinstance(item.get("id"), int) and item["id"] not in ids:
                    ids.append(item["id"])
            next_href = None
            for link in data.get("links") or []:
                if isinstance(link, dict) and link.get("rel") == "next" and link.get("href"):
                    next_href = link["href"]
                    break
            if not next_href:
                break
            path = next_href
        return ids

    def list_libraries(self):
        code, data, _ = self.request("GET", "/api/v1/libraries")
        self._expect(code, data, (200,), "No se pudieron listar las bibliotecas")
        if not isinstance(data, list):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al listar bibliotecas")
        return data

    def list_magic_shelves(self):
        # /api/magic-shelves es la ruta vigente; la de /api/v1/app está deprecada.
        code, data, _ = self.request("GET", "/api/magic-shelves")
        if code == 404:
            code, data, _ = self.request("GET", "/api/v1/app/shelves/magic")
        self._expect(code, data, (200,), "No se pudieron listar las magic shelves")
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("content"), list):
            return data["content"]
        raise GrimmoryError(502, "Respuesta inesperada de Grimmory al listar magic shelves")

    def get_current_user(self) -> dict:
        code, data, _ = self.request("GET", "/api/v1/users/me")
        self._expect(code, data, (200,), "No se pudo leer el usuario de Grimmory")
        return data if isinstance(data, dict) else {}

    def reading_days(self, year: int, tz: str = "") -> dict:
        path = f"/api/v1/stats/reading/days?year={int(year)}"
        if tz:
            path += "&tz=" + urllib.parse.quote(str(tz))
        code, data, _ = self.request("GET", path)
        self._expect(code, data, (200,), "No se pudieron leer las estadísticas de lectura")
        return data if isinstance(data, dict) else {}

    def reading_dates(self):
        code, data, _ = self.request("GET", "/api/v1/user-stats/reading/dates")
        self._expect(code, data, (200,), "No se pudieron leer los días de lectura")
        if not isinstance(data, list):
            raise GrimmoryError(502, "Respuesta inesperada de Grimmory al leer los días de lectura")
        return data

    def reading_week(self, week: str, tz: str = "") -> dict:
        path = "/api/v1/stats/reading/week?week=" + urllib.parse.quote(str(week))
        if tz:
            path += "&tz=" + urllib.parse.quote(str(tz))
        code, data, _ = self.request("GET", path)
        self._expect(code, data, (200,), "No se pudieron leer las sesiones de lectura")
        return data if isinstance(data, dict) else {}

    def reading_sessions_book(self, book_id: int, page: int = 0, size: int = 100) -> dict:
        path = (f"/api/v1/reading-sessions/book/{int(book_id)}"
                f"?page={int(page)}&size={int(size)}")
        code, data, _ = self.request("GET", path)
        self._expect(code, data, (200,), "No se pudieron leer las sesiones del libro")
        return data if isinstance(data, dict) else {}

    def notebook_highlights(self):
        highlights = []
        for page in range(50):
            path = (f"/api/v1/notebook?types=HIGHLIGHT&page={page}&size=100")
            code, data, _ = self.request("GET", path)
            self._expect(code, data, (200,), "No se pudieron leer los subrayados")
            if not isinstance(data, dict):
                raise GrimmoryError(502, "Respuesta inesperada de Grimmory al leer los subrayados")
            content = data.get("content") or []
            if not isinstance(content, list):
                break
            highlights.extend(item for item in content if isinstance(item, dict))
            page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
            total_pages = int(page_info.get("totalPages") or 1)
            if page + 1 >= total_pages or not content:
                break
        return highlights

    def magic_shelf_book_ids(self, shelf_id: int):
        ids = []
        for page in range(500):
            code, data, _ = self.request(
                "GET", f"/api/v1/app/shelves/magic/{int(shelf_id)}/books?page={page}&size=100"
            )
            self._expect(code, data, (200,), "No se pudieron leer los libros del SmartScope")
            if not isinstance(data, dict):
                raise GrimmoryError(502, "Respuesta inesperada de Grimmory al leer un SmartScope")
            for item in data.get("content") or []:
                if isinstance(item, dict) and isinstance(item.get("id"), int) and item["id"] not in ids:
                    ids.append(item["id"])
            if not data.get("hasNext"):
                break
        return ids

    # --------------------------------------------------------- catálogo/hash
    def list_all_books(self):
        books, seen = [], set()
        path = "/api/v1/books/page?size=100"
        for _ in range(500):
            status, data, _ = self.request("GET", path)
            if status != 200 or not isinstance(data, dict):
                raise GrimmoryError(status if status else 502, self._message(data, "No se pudo listar la biblioteca"), data)
            for item in data.get("content") or []:
                book_id = item.get("id")
                if book_id is not None and book_id not in seen:
                    seen.add(book_id)
                    books.append(item)
            next_href = None
            for link in data.get("links") or []:
                if link.get("rel") == "next" and link.get("href"):
                    next_href = link["href"]
                    break
            if not next_href:
                break
            path = next_href
        return books

    def content_range(self, book_id: int, start: int, end: int):
        return self.request(
            "GET", f"/api/v1/books/{int(book_id)}/content",
            headers={"Range": f"bytes={start}-{end}"}, raw=True,
        )

    def partial_md5_content(self, book_id: int) -> str:
        """MD5 parcial de KOReader calculado por HTTP Range (opción B3)."""
        md5 = hashlib.md5()
        for offset in PARTIAL_MD5_OFFSETS:
            status, payload, _ = self.content_range(book_id, offset, offset + 1023)
            if status == 416:
                break
            if status not in (200, 206):
                raise GrimmoryError(status if status else 502, f"No se pudo leer el libro {book_id} (HTTP {status})")
            if status == 200:
                payload = payload[offset:offset + 1024]
            if not payload:
                break
            md5.update(payload[:1024])
            if len(payload) < 1024:
                break
        return md5.hexdigest()
