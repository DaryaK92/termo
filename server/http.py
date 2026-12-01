"""Small same-origin JSON API and static web UI; no third-party runtime dependencies."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .errors import AppError, bad_request, not_found

LOGGER = logging.getLogger(__name__)
WEB = Path(__file__).resolve().parent.parent / "web"
MAX_BODY = 256 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


def _query_value(query, key, default=""):
    values = query.get(key, [default])
    if len(values) != 1:
        raise bad_request("Повторяющийся параметр запроса.")
    return values[0]


def _integer(value, label, minimum=1, maximum=1_000_000_000):
    if not re.fullmatch(r"[0-9]{1,10}", str(value)):
        raise bad_request(f"Некорректное значение: {label}.")
    number = int(value)
    if not minimum <= number <= maximum:
        raise bad_request(f"Некорректное значение: {label}.")
    return number


def _search(query):
    value = _query_value(query, "search").strip()
    if len(value) > 500 or "\x00" in value:
        raise bad_request("Слишком длинный поисковый запрос.")
    return value


class CatalogServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, store, access_key, allow_iframe=False):
        super().__init__(address, CatalogHandler)
        self.store = store
        self.access_key = access_key
        self.allow_iframe = allow_iframe


class CatalogHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Termo"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, format, *args):
        # Do not log query strings, search terms, request bodies, or access keys.
        LOGGER.info("%s %s", self.command, urlsplit(self.path).path)

    def _headers(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'"
        if not self.server.allow_iframe:
            policy += "; frame-ancestors 'none'"
            self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", policy)
        # Closing each connection also avoids leaving unread request bodies after errors.
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _authorize(self):
        supplied = self.headers.get("Authorization", "")
        expected = "Bearer " + self.server.access_key
        if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            raise AppError(401, "unauthorized", "Неверный ключ доступа или сеанс завершён.")

    def _read_json(self):
        if self.headers.get("Transfer-Encoding"):
            raise bad_request("Передача запроса частями не поддерживается.")
        if self.headers.get_content_type() != "application/json":
            raise AppError(415, "unsupported_media_type", "Ожидается JSON.")
        raw_length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,9}", raw_length):
            raise bad_request("Не указан корректный размер запроса.")
        length = int(raw_length)
        if length > MAX_BODY:
            raise AppError(413, "too_large", "Запрос слишком большой.")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise bad_request("Неполный запрос.")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise bad_request("Некорректный JSON.") from exc
        if not isinstance(body, dict):
            raise bad_request("Ожидается объект JSON.")
        return body

    def _dispatch(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=20)
        method = self.command
        if path == "/api/health" and method == "GET":
            return self._json(200, {"app": "termo-catalog", "status": "ok", "version": __version__})
        if path.startswith("/api/"):
            self._authorize()
            store = self.server.store
            if path == "/api/summary" and method == "GET":
                return self._json(200, store.summary())
            if path == "/api/manufacturers":
                if method == "GET":
                    return self._json(200, {"items": store.manufacturers(_search(query))})
                if method == "POST":
                    return self._json(201, store.create_manufacturer(self._read_json()))
            manufacturer_match = re.fullmatch(r"/api/manufacturers/([0-9]{1,10})", path)
            if manufacturer_match:
                manufacturer_id = _integer(manufacturer_match.group(1), "id")
                if method == "PUT":
                    return self._json(200, store.update_manufacturer(manufacturer_id, self._read_json()))
                if method == "DELETE":
                    revision = _integer(_query_value(query, "revision"), "revision")
                    store.delete_manufacturer(manufacturer_id, revision)
                    return self._json(200, {"ok": True})
            if path == "/api/products":
                if method == "GET":
                    manufacturer = _query_value(query, "manufacturer_id")
                    manufacturer_id = _integer(manufacturer, "manufacturer_id") if manufacturer else None
                    page = _integer(_query_value(query, "page", "1"), "page", maximum=10_000_000)
                    page_size = _integer(_query_value(query, "page_size", "20"), "page_size", maximum=100)
                    marker = _query_value(query, "marker", "all")
                    return self._json(200, store.products(_search(query), manufacturer_id, marker, page, page_size))
                if method == "POST":
                    return self._json(201, store.create_product(self._read_json()))
            product_match = re.fullmatch(r"/api/products/([0-9]{1,10})", path)
            if product_match:
                product_id = _integer(product_match.group(1), "id")
                if method == "GET":
                    return self._json(200, store.get_product(product_id))
                if method == "PUT":
                    return self._json(200, store.update_product(product_id, self._read_json()))
                if method == "DELETE":
                    revision = _integer(_query_value(query, "revision"), "revision")
                    store.delete_product(product_id, revision)
                    return self._json(200, {"ok": True})
            raise not_found("Адрес API не найден.")
        if method == "GET" and path in STATIC:
            filename, content_type = STATIC[path]
            body = (WEB / filename).read_bytes()
            self._headers(200, content_type, len(body))
            return self.wfile.write(body)
        raise not_found("Страница не найдена.")

    def _handle(self):
        try:
            self._dispatch()
        except AppError as exc:
            self._json(exc.status, {"error": {"code": exc.code, "message": exc.message}})
        except ValueError:
            self._json(400, {"error": {"code": "invalid_request", "message": "Некорректный запрос."}})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except sqlite3.OperationalError:
            LOGGER.exception("Database error")
            self._json(503, {"error": {"code": "database_unavailable", "message": "База данных временно недоступна. Повторите попытку."}})
        except Exception:
            LOGGER.exception("Unexpected request error")
            self._json(500, {"error": {"code": "server_error", "message": "Ошибка сервера. Обратитесь к администратору."}})

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle
