"""Small localhost-only HTTP adapter; no arbitrary file serving."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


def handler_for(monitor):
    class Handler(BaseHTTPRequestHandler):
        def respond(self, body, content_type="application/json", status=200):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            host = self.headers.get("Host", "").split(":")[0]
            if host not in {"127.0.0.1", "localhost"} or self.headers.get("Sec-Fetch-Site") == "cross-site":
                return self.respond({"error": "Forbidden"}, status=403)
            url = urlparse(self.path)
            query = parse_qs(url.query)
            try:
                if url.path in ASSETS:
                    filename, content_type = ASSETS[url.path]
                    return self.respond((WEB_ROOT / filename).read_bytes(), content_type)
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
    with ThreadingHTTPServer(("127.0.0.1", port), handler_for(monitor)) as server:
        print(f"OMX Monitor: http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
