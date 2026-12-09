"""Loopback HTTP adapter with optional authenticated HTTPS proxy access."""

import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .access import Access
from .reply import ReplyError
from .vps import VPSMonitor

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/docker-groups.js": ("docker-groups.js", "text/javascript; charset=utf-8"),
    "/vps.js": ("vps.js", "text/javascript; charset=utf-8"),
    "/agent-activity.js": ("agent-activity.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


def handler_for(monitor, access=None, vps=None):
    access = access if access is not None else Access()

    class Handler(BaseHTTPRequestHandler):
        def respond(self, body, content_type="application/json", status=200, challenge=False):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            if challenge:
                self.send_header("WWW-Authenticate", 'Basic realm="OMX Monitor", charset="UTF-8"')
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def authorize(self):
            if not access.expected_origin(self.headers):
                self.respond({"error": "Forbidden: configure the HTTPS origin and preserve Host at the proxy."}, status=403)
                return False
            if not access.authenticated(self.headers):
                self.respond({"error": "Authentication required"}, status=401, challenge=True)
                return False
            return True

        def do_POST(self):
            if not self.authorize():
                return
            if not access.can_post(self.headers):
                return self.respond({"error": "Origin rejected"}, status=403)
            if self.path not in {"/api/reply", "/api/vps/action"}:
                return self.respond({"error": "Not found"}, status=404)
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
                return self.respond({"error": "Expected JSON"}, status=415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32000:
                    return self.respond({"error": "Invalid body length"}, status=413)
                self.connection.settimeout(10)
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    return self.respond({"error": "Invalid request"}, status=400)
                if self.path == "/api/vps/action":
                    if vps is None:
                        return self.respond({"error": "VPS monitor unavailable"}, status=503)
                    return self.respond(vps.action(data))
                if not isinstance(data.get("id"), str):
                    return self.respond({"error": "Invalid agent ID"}, status=400)
                return self.respond(monitor.reply(data["id"], data.get("message")))
            except (ValueError, UnicodeError) as error:
                return self.respond({"error": str(error)}, status=400)
            except ReplyError as error:
                return self.respond({"error": str(error)}, status=409)
            except (OSError, subprocess.SubprocessError):
                return self.respond({"error": "Operacja niedostępna lub przekroczono limit czasu. Sprawdź uprawnienia i stan zasobu."}, status=503)

        def do_GET(self):
            if not self.authorize():
                return
            url = urlparse(self.path)
            query = parse_qs(url.query)
            try:
                if url.path in ASSETS:
                    filename, content_type = ASSETS[url.path]
                    return self.respond((WEB_ROOT / filename).read_bytes(), content_type)
                if url.path == "/api/vps":
                    if vps is None:
                        return self.respond({"error": "VPS monitor unavailable"}, status=503)
                    return self.respond(vps.get())
                if url.path == "/api/runs":
                    return self.respond(monitor.scan())
                if url.path == "/api/details":
                    result = monitor.details(
                        query.get("id", [""])[0],
                        offset=int(query.get("offset", ["0"])[0]),
                        limit=int(query.get("limit", ["100"])[0]),
                        tail=query.get("tail", ["0"])[0] == "1",
                    )
                    return self.respond(result)
                return self.respond({"error": "Not found"}, status=404)
            except LookupError as error:
                return self.respond({"error": str(error)}, status=404)
            except ValueError:
                return self.respond({"error": "Invalid request"}, status=400)
            except OSError:
                return self.respond({"error": "File unavailable"}, status=500)

    return Handler


def serve(monitor, port):
    vps = VPSMonitor()
    vps.start()
    with ThreadingHTTPServer(("127.0.0.1", port), handler_for(monitor, vps=vps)) as server:
        print(f"OMX Monitor: http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
