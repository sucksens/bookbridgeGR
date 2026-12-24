"""Servidor HTTP del puente: contrato del plugin + página de enlace."""
from __future__ import annotations

import html
import json
import logging
import signal
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import SERVER_VERSION
from .service import BridgeError

LOG = logging.getLogger("bookbridgegr.bridge")
MAX_BODY_BYTES = 2 * 1024 * 1024
PREFIX = "/api/v1/koreader"


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, address, service, config):
        self.service = service
        self.config = config
        super().__init__(address, BridgeHandler)


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = f"bookbridgeGR/{SERVER_VERSION}"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 120

    def version_string(self):
        return self.server_version

    @property
    def service(self):
        return self.server.service

    def log_message(self, fmt, *args):
        LOG.info("%s - %s", self.address_string(), fmt % args)

    # ------------------------------------------------------------ respuestas
    def _send(self, status: int, body: bytes, content_type: str, extra_headers=None,
              cache_control: str | None = "no-store"):
        headers = {"X-Content-Type-Options": "nosniff"}
        if extra_headers:
            headers.update(extra_headers)
        try:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if cache_control:
                self.send_header("Cache-Control", cache_control)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _json(self, status: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _binary(self, result: dict):
        self._send(200, result["body"], result["content_type"], result.get("headers"),
                   cache_control=result.get("cache_control", "no-store"))

    def _error(self, status: int, message: str):
        self._json(status, {"message": message, "status": status})

    def _html(self, status: int, text: str):
        self._send(status, text.encode("utf-8"), "text/html; charset=utf-8",
                   extra_headers={"X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})

    def _read_body(self) -> bytes:
        transfer = self.headers.get("Transfer-Encoding")
        if transfer and transfer.strip().lower() != "identity":
            self.close_connection = True
            raise BridgeError(400, "Transfer-Encoding no soportado")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            raise BridgeError(400, "Content-Length inválido")
        if length < 0:
            self.close_connection = True
            raise BridgeError(400, "Content-Length inválido")
        try:
            limit = int(getattr(self.server.config, "max_body_bytes", MAX_BODY_BYTES) or MAX_BODY_BYTES)
        except (TypeError, ValueError):
            limit = MAX_BODY_BYTES
        if length > limit:
            self.close_connection = True
            raise BridgeError(413, "Cuerpo demasiado grande")
        return self.rfile.read(length) if length else b""

    def _read_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BridgeError(400, "JSON inválido")
        if not isinstance(data, dict):
            raise BridgeError(400, "Se esperaba un objeto JSON")
        return data

    # ------------------------------------------------------------- despacho
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def _dispatch(self, method: str):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        query = urllib.parse.parse_qs(url.query, keep_blank_values=True)
        try:
            if method == "GET" and path in ("/", "/index.html"):
                return self._page()
            if method == "GET" and path.rstrip("/") == "/settings/koreader":
                return self._koreader_settings_page()
            if method == "GET" and path == "/healthz":
                return self._healthz()
            if method == "POST" and path == "/link":
                return self._link_submit()
            if method == "POST" and path == "/unlink":
                self._read_body()
                self.service.unlink()
                return self._redirect("/")
            if path.startswith(PREFIX + "/"):
                return self._api(method, path[len(PREFIX):], query)
            return self._error(404, "No encontrado")
        except BridgeError as err:
            return self._json(err.status, {"message": err.message, "status": err.status})
        except Exception:  # noqa: BLE001 - el puerto no debe caerse por un fallo puntual
            LOG.exception("Error no controlado en %s %s", method, self.path)
            return self._error(500, "Error interno del puente")

    def _healthz(self):
        try:
            alive = self.service.store.ping()
        except Exception:  # noqa: BLE001
            alive = False
        if not alive:
            return self._json(503, {"ok": False, "linked": False})
        status = self.service.status()
        queue = self.service.store.stats_queue_counts()
        body = {
            "ok": True,
            "linked": bool(status.get("linked")),
            "pendingSessions": queue["pending"],
            "deadSessions": queue["dead"],
        }
        if status.get("last_backup_at"):
            body["lastBackupAt"] = status["last_backup_at"]
        return self._json(200, body)

    def _require_auth(self):
        self.service.require_auth(self.headers)

    def _api(self, method: str, rest: str, query: dict | None = None):
        query = query or {}
        parts = [p for p in rest.split("/") if p != ""]
        if not parts:
            raise BridgeError(404, "No encontrado")

        # --- kosync-compatible ---
        if method == "GET" and parts == ["users", "auth"]:
            self._require_auth()
            return self._json(200, self.service.auth_response(self.headers))
        if method == "GET" and len(parts) == 3 and parts[:2] == ["syncs", "progress"]:
            self._require_auth()
            return self._json(200, self.service.get_progress(parts[2]))
        if method == "PUT" and parts == ["syncs", "progress"]:
            self._require_auth()
            body = self._read_json()
            return self._json(200, self.service.put_progress(body))

        # --- plugin ---
        if not parts or parts[0] != "plugin":
            raise BridgeError(404, "No encontrado")
        sub = parts[1:]

        if method == "GET" and sub == ["version"]:
            self._require_auth()
            return self._json(200, self.service.version_info())
        if method == "GET" and sub == ["package"]:
            self._require_auth()
            data = self.service.package_bytes()
            return self._send(200, data, "application/zip", {
                "Content-Disposition": 'attachment; filename="bookbridgegr.koplugin.zip"',
            })
        if method == "GET" and sub == ["catalog", "root"]:
            self._require_auth()
            return self._json(200, self.service.catalog_root())
        if method == "GET" and sub == ["catalog", "books"]:
            self._require_auth()
            return self._json(200, self.service.catalog_books(query))
        if method == "POST" and sub == ["catalog", "books", "query"]:
            self._require_auth()
            return self._json(200, self.service.catalog_books(self._read_json()))
        if method == "POST" and sub == ["catalog", "books", "device"]:
            self._require_auth()
            return self._json(200, self.service.catalog_device_books(self._read_json()))
        if method == "GET" and len(sub) == 3 and sub[:2] == ["catalog", "books"] and sub[2].isdigit():
            self._require_auth()
            return self._json(200, self.service.catalog_book(int(sub[2]), query))
        if method == "PUT" and len(sub) == 4 and sub[:2] == ["catalog", "books"] \
                and sub[2].isdigit() and sub[3] in ("read-status", "rating"):
            self._require_auth()
            body = self._read_json()
            if sub[3] == "read-status":
                return self._json(200, self.service.catalog_set_read_status(int(sub[2]), body))
            return self._json(200, self.service.catalog_set_rating(int(sub[2]), body))
        if method == "GET" and len(sub) == 4 and sub[:2] == ["catalog", "books"] \
                and sub[2].isdigit() and sub[3] == "thumbnail":
            self._require_auth()
            return self._binary(self.service.catalog_book_thumbnail(int(sub[2])))
        if method == "GET" and len(sub) == 4 and sub[:2] == ["catalog", "files"] \
                and sub[2].isdigit() and sub[3] == "download":
            self._require_auth()
            return self._binary(self.service.catalog_file_download(int(sub[2])))
        if method == "GET" and len(sub) == 4 and sub[:2] == ["catalog", "authors"] \
                and sub[2].isdigit() and sub[3] == "photo":
            self._require_auth()
            return self._binary(self.service.catalog_author_photo(int(sub[2])))
        if method == "GET" and sub == ["catalog", "manifest"]:
            self._require_auth()
            return self._json(200, self.service.catalog_manifest(query))
        if method == "GET" and sub == ["catalog", "dashboard"]:
            self._require_auth()
            return self._json(200, self.service.catalog_dashboard())
        if method == "GET" and sub == ["catalog", "dashboard", "discover"]:
            self._require_auth()
            return self._json(200, self.service.catalog_dashboard_discover())
        if method == "GET" and len(sub) == 4 and sub[:3] == ["catalog", "dashboard", "sections"]:
            self._require_auth()
            return self._json(200, self.service.catalog_dashboard_section(
                urllib.parse.unquote(sub[3])))
        if method == "GET" and len(sub) == 3 and sub[:2] == ["catalog", "sections"]:
            self._require_auth()
            return self._json(200, self.service.catalog_section(
                urllib.parse.unquote(sub[2]), query))
        if method == "POST" and sub == ["match-check"]:
            self._require_auth()
            return self._json(200, self.service.match_check(self._read_json()))
        if method == "POST" and sub == ["page-stats"]:
            self._require_auth()
            return self._json(200, self.service.page_stats(self._read_json()))
        if method == "POST" and sub == ["annotations", "exchange"]:
            self._require_auth()
            return self._json(200, self.service.annotations_exchange(self._read_json()))
        if method == "POST" and sub == ["annotations", "exchange-ack"]:
            self._require_auth()
            return self._json(200, self.service.annotations_ack(self._read_json()))
        if method == "POST" and sub == ["annotations", "pending"]:
            self._require_auth()
            return self._json(200, self.service.annotations_pending(self._read_json()))
        if method == "POST" and sub == ["bookmarks", "exchange"]:
            self._require_auth()
            return self._json(200, self.service.bookmarks_exchange(self._read_json()))
        if method == "POST" and sub == ["bookmarks", "exchange-ack"]:
            self._require_auth()
            return self._json(200, self.service.bookmarks_ack(self._read_json()))
        if method == "POST" and sub == ["book-states"]:
            self._require_auth()
            return self._json(200, self.service.book_states(self._read_json()))
        if method == "POST" and sub == ["progress"]:
            self._require_auth()
            return self._json(200, self.service.bulk_progress(self._read_json()))
        if method == "POST" and sub == ["sweeps"]:
            self._require_auth()
            return self._json(200, self.service.record_sweep(self._read_json()))

        raise BridgeError(404, "No encontrado")

    # ---------------------------------------------------------- página web
    def _koreader_settings_page(self):
        """Destino del QR de la pantalla de login: lleva a Settings › KOReader de Grimmory."""
        esc = html.escape
        config = self.server.config
        base = str(getattr(config, "grimmory_public_url", "") or "").strip()
        if not base:
            status = self.service.status()
            base = str(status.get("grimmory_url") or getattr(config, "grimmory_base_url", "") or "").strip()
        target = (base.rstrip("/") + "/settings/koreader") if base else ""
        if target:
            link_html = (
                f'<p><a class="button" href="{esc(target, quote=True)}">Abrir Settings › KOReader en Grimmory</a></p>'
                f'<p><small>Dirección: <code>{esc(target)}</code></small></p>'
            )
        else:
            link_html = ('<p class="error">Falta configurar la dirección pública de Grimmory '
                         '(<code>GRIMMORY_PUBLIC_URL</code>).</p>')
        page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>KOReader en Grimmory</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font-family:system-ui,sans-serif;max-width:36rem;margin:2rem auto;padding:0 1rem;line-height:1.5;color:#111}}
a.button{{display:inline-block;padding:.65rem 1rem;background:#111;color:#fff;text-decoration:none;border-radius:.4rem;font-weight:600}}
code{{background:#f2f2f2;padding:.1rem .3rem;border-radius:.2rem;word-break:break-all}} small{{color:#555}}
</style></head><body>
<h1>Crear un usuario de KOReader</h1>
<p>El plugin de KOReader se conecta al puente con un usuario y una contraseña propios de KOReader
que se crean en Grimmory.</p>
<ol>
<li>Abre Grimmory en el navegador e inicia sesión.</li>
<li>Entra en <strong>Settings › KOReader</strong>.</li>
<li>Crea o copia el usuario y la contraseña de KOReader. También puedes habilitar la sincronización KOReader ahí.</li>
<li>Vuelve a KOReader, abre <strong>bookbridgeGR › Iniciar sesión</strong> y escribe esa dirección del puente, el usuario y la contraseña.</li>
</ol>
{link_html}
</body></html>"""
        self._html(200, page)

    def _page(self, error: str | None = None, form=None, status_code: int = 200):
        status = self.service.status()
        form = form or {}
        esc = html.escape
        if status.get("linked"):
            rows = "".join(
                f"<tr><th>{esc(str(k))}</th><td>{esc(str(v))}</td></tr>"
                for k, v in [
                    ("Grimmory", status.get("grimmory_url")),
                    ("Cuenta", status.get("username")),
                    ("Usuario KOReader", status.get("koreader_username")),
                    ("Versión del puente", status.get("server_version")),
                    ("Versión del plugin", status.get("plugin_version")),
                    ("Libros en el índice hash", status.get("index_books")),
                    ("libraryVersion", status.get("library_version") or "—"),
                ]
            )
            form_values = {
                "grimmory_url": status.get("grimmory_url") or "",
                "username": status.get("username") or "",
                "koreader_username": status.get("koreader_username") or "koreader",
            }
            state_html = f"<h2>Cuenta enlazada</h2><table>{rows}</table>"
            action_label = "Volver a enlazar"
        else:
            state_html = "<p>No hay ninguna cuenta de Grimmory enlazada.</p>"
            form_values = {
                "grimmory_url": self.service.config.grimmory_base_url,
                "username": "",
                "koreader_username": "koreader",
            }
            action_label = "Enlazar cuenta"
        form_values.update({k: v for k, v in form.items() if v is not None})
        error_html = f'<p class="error">{esc(error)}</p>' if error else ""
        page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>bookbridgeGR</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font-family:system-ui,sans-serif;max-width:42rem;margin:2rem auto;padding:0 1rem;line-height:1.45;color:#111}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:.35rem .5rem;border-bottom:1px solid #ddd}}
label{{display:block;margin:.6rem 0 .15rem;font-weight:600}} input{{width:100%;padding:.4rem;box-sizing:border-box}}
button{{margin-top:1rem;padding:.5rem 1rem;font-weight:600}} .error{{color:#a00;font-weight:600}}
small{{color:#555}} .unlink{{background:none;border:1px solid #a00;color:#a00;margin-top:1.5rem}}
</style></head><body>
<h1>bookbridgeGR</h1>
{state_html}
{error_html}
<h2>{esc(action_label)}</h2>
<form method="post" action="/link">
<p><small>Cuenta de Grimmory (se usa una vez para obtener el token; la contraseña no se guarda).</small></p>
<label for="grimmory_url">Dirección de Grimmory</label>
<input id="grimmory_url" name="grimmory_url" required value="{esc(str(form_values.get('grimmory_url') or ''))}">
<label for="username">Usuario de Grimmory</label>
<input id="username" name="username" required value="{esc(str(form_values.get('username') or ''))}">
<label for="password">Contraseña de Grimmory</label>
<input id="password" name="password" type="password" required>
<p><small>Credenciales KOReader que usará el plugin al iniciar sesión. Deben ser también las de Grimmory (el puente las guarda allí).</small></p>
<label for="koreader_username">Usuario KOReader</label>
<input id="koreader_username" name="koreader_username" required value="{esc(str(form_values.get('koreader_username') or ''))}">
<label for="koreader_password">Contraseña KOReader (mínimo 6)</label>
<input id="koreader_password" name="koreader_password" type="password" required minlength="6">
<button type="submit">{esc(action_label)}</button>
</form>
<form method="post" action="/unlink"><button class="unlink" type="submit">Desenlazar cuenta</button></form>
<p><small>Servidor local de uso personal. Para el plugin: <code>http://&lt;host&gt;:8080</code> (añade <code>/api/v1</code>).</small></p>
</body></html>"""
        self._html(status_code, page)

    def _link_submit(self):
        raw = self._read_body().decode("utf-8", "replace")
        form = {k: v[0] if v else "" for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
        try:
            self.service.link(
                form.get("grimmory_url", ""), form.get("username", ""), form.get("password", ""),
                form.get("koreader_username", ""), form.get("koreader_password", ""),
            )
        except BridgeError as err:
            return self._page(error=err.message, form=form, status_code=err.status)
        return self._redirect("/?linked=1")

    def _redirect(self, location: str):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


def serve(service, host: str, port: int) -> None:
    from .maintenance import MaintenanceWorker

    server = BridgeServer((host, port), service, service.config)
    worker = MaintenanceWorker(service)
    worker.start()
    LOG.info("bookbridgeGR escuchando en http://%s:%s", host, port)
    previous_term = None
    try:
        if threading.current_thread() is threading.main_thread():
            previous_term = signal.getsignal(signal.SIGTERM)

            def _stop(_signum, _frame):
                threading.Thread(target=server.shutdown, daemon=True).start()

            signal.signal(signal.SIGTERM, _stop)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if previous_term is not None:
            try:
                signal.signal(signal.SIGTERM, previous_term)
            except (ValueError, OSError):
                pass
        worker.stop()
        server.server_close()
