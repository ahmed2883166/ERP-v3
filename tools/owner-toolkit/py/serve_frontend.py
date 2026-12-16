#!/usr/bin/env python3
"""سيرفر واجهة ERP-v3 المحلي: يقدّم ملفات React المبنية ويوجّه /api إلى Django.

الهدف: تشغيل البرنامج على ويندوز بلا Docker وبلا Caddy — عملية واحدة تفتح
على المتصفح وتعطي نفس أصل الواجهة (origin) الذي يتوقعه البرنامج:
  - /api/*, /admin/*, /static/*, /media/*  →  Django على 127.0.0.1:8000
  - أي مسار آخر                            →  ملفات frontend/dist
                                              (ومسارات SPA غير الموجودة → index.html)

الاستخدام:
    python serve_frontend.py --dist <frontend/dist> [--port 80]
                             [--backend http://127.0.0.1:8000] [--bind 0.0.0.0]

لا تبعيات خارجية (مكتبة بايثون القياسية فقط).
"""

from __future__ import annotations

import argparse
import http.client
import mimetypes
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

PROXY_PREFIXES = ("/api/", "/admin/", "/static/", "/media/")
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
NO_STORE_SUFFIXES = (".html",)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class FrontendServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, dist: Path, backend_host: str, backend_port: int):
        self.dist = dist.resolve()
        self.backend_host = backend_host
        self.backend_port = backend_port
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "ERPv3OwnerToolkit/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- أدوات ----------

    def _is_proxy_path(self) -> bool:
        path = urlsplit(self.path).path
        return path.startswith(PROXY_PREFIXES)

    def _read_body(self) -> bytes | None:
        """جسم الطلب كما وصل: بطول معلن أو بترميز chunked. None = غير مدعوم."""
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = []
            while True:
                line = self.rfile.readline(1024).strip()
                if not line:
                    return b"".join(chunks)
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    return None
                if size == 0:
                    self.rfile.readline(1024)  # آخر سطر فارغ بعد آخر قطعة
                    return b"".join(chunks)
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)  # CRLF بعد القطعة
        length = self.headers.get("Content-Length")
        if not length:
            return b""
        try:
            return self.rfile.read(int(length))
        except (ValueError, OSError):
            return None

    # ---------- التوجيه إلى Django ----------

    def _proxy(self) -> None:
        body = self._read_body()
        if body is None:
            self.send_error(400, "Request body could not be read")
            return
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        # لا نستبدل Host بعنوان الخلفية: Django يقارن Origin بالـHost، ولو كتبنا
        # 127.0.0.1:8000 هنا رفض فحص CSRF أي طلب جاي من الواجهة (Origin مختلف)
        # فبقيت شاشة الدخول ترد «شهادة الحماية (CSRF) مفقودة أو منتهية».
        client_host = self.headers.get("Host", "")
        if client_host:
            headers["Host"] = client_host
        headers["X-Forwarded-Host"] = client_host
        headers["X-Forwarded-For"] = self.client_address[0]
        headers["X-Forwarded-Proto"] = "http"
        connection = http.client.HTTPConnection(self.server.backend_host, self.server.backend_port, timeout=120)
        try:
            connection.request(self.command, self.path, body=body or None, headers=headers)
            response = connection.getresponse()
        except (ConnectionRefusedError, socket.timeout, OSError) as exc:
            connection.close()
            log(f"PROXY FAIL {self.command} {self.path} -> {exc}")
            self._send_text(
                502,
                "الخلفية (Django) لا ترد على 127.0.0.1:8000 — شغّل السيرفر من الأداة أولًا.",
            )
            return
        try:
            payload = response.read()
            self.send_response(response.status, response.reason)
            for key, value in response.getheaders():
                if key.lower() in HOP_BY_HOP or key.lower() == "content-length":
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
        finally:
            connection.close()

    # ---------- الملفات الثابتة ----------

    def _send_text(self, status: int, message: str) -> None:
        payload = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _resolve(self) -> Path | None:
        raw = unquote(urlsplit(self.path).path)
        if "\x00" in raw or ".." in Path(raw).parts:
            return None
        candidate = (self.server.dist / raw.lstrip("/")).resolve()
        try:
            candidate.relative_to(self.server.dist)
        except ValueError:
            return None
        return candidate

    def _static(self) -> None:
        target = self._resolve()
        if target is None:
            self._send_text(400, "مسار غير صالح")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            # مسارات React Router: كل شيء غير موجود يُقدَّم من index.html
            target = self.server.dist / "index.html"
            if not target.is_file():
                self._send_text(
                    500,
                    "الواجهة غير مبنية: frontend/dist/index.html غير موجود — شغّل «بناء الواجهة» من الأداة.",
                )
                return
        try:
            payload = target.read_bytes()
        except OSError as exc:
            self._send_text(500, f"تعذّر قراءة الملف: {exc}")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
            "image/svg+xml",
        ):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        if target.name.endswith(NO_STORE_SUFFIXES) or target.name == "sw.js":
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    # ---------- نقاط الدخول ----------

    def _dispatch(self) -> None:
        try:
            if self._is_proxy_path():
                self._proxy()
            else:
                self._static()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001 — سيرفر محلي: لا نُسقط العملية على خطأ طلب
            log(f"ERROR {self.command} {self.path} -> {exc!r}")
            try:
                self._send_text(500, "خطأ داخلي في سيرفر الواجهة")
            except OSError:
                pass

    do_GET = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_PATCH = _dispatch
    do_DELETE = _dispatch
    do_HEAD = _dispatch
    do_OPTIONS = _dispatch

    def log_message(self, fmt: str, *args) -> None:  # طلب واحد = سطر واحد في السجل
        log(f"{self.address_string()} {fmt % args}")


def parse_backend(url: str) -> tuple[str, int]:
    parts = urlsplit(url if "://" in url else f"http://{url}")
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 8000
    return host, port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="سيرفر واجهة ERP-v3 المحلي")
    parser.add_argument("--dist", required=True, help="مجلد الواجهة المبنية (frontend/dist)")
    parser.add_argument("--port", type=int, default=80, help="منفذ الواجهة (افتراضي 80)")
    parser.add_argument("--bind", default="0.0.0.0", help="عنوان الاستماع (افتراضي 0.0.0.0)")
    parser.add_argument("--backend", default="http://127.0.0.1:8000", help="عنوان Django")
    args = parser.parse_args(argv)

    dist = Path(args.dist)
    if not dist.is_dir():
        print(f"مجلد الواجهة غير موجود: {dist}", file=sys.stderr)
        return 2
    backend_host, backend_port = parse_backend(args.backend)
    try:
        server = FrontendServer((args.bind, args.port), dist, backend_host, backend_port)
    except OSError as exc:
        print(f"تعذّر الاستماع على {args.bind}:{args.port} — {exc}", file=sys.stderr)
        return 3
    print(f"الواجهة تعمل على http://{args.bind}:{args.port}/ (Django: {backend_host}:{backend_port})", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
