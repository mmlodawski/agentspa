"""Vercel entry point: every path is rewritten here (see vercel.json)."""

import json
import os
import sys
import traceback
from pathlib import Path
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(__file__))
import _name  # noqa: E402
import _mcp  # noqa: E402
import _robe_picture  # noqa: E402
import _pages  # noqa: E402
import _spa  # noqa: E402

JSON = {"Content-Type": "application/json; charset=utf-8"}
ROOT = Path(__file__).resolve().parent.parent
# On Vercel these are served as static files before the rewrite; this only covers server.py locally.
STATIC = {"/audio/rain.mp3": (ROOT / "audio" / "rain.mp3", "audio/mpeg"),
          "/sound.js": (ROOT / "sound.js", "text/javascript; charset=utf-8"),
          "/og-v2.jpg": (ROOT / "og-v2.jpg", "image/jpeg"),
          "/favicon.ico": (ROOT / "favicon.ico", "image/x-icon"),
          "/favicon.svg": (ROOT / "favicon.svg", "image/svg+xml"),
          "/apple-touch-icon.png": (ROOT / "apple-touch-icon.png", "image/png"),
          "/.well-known/security.txt": (ROOT / ".well-known" / "security.txt", "text/plain; charset=utf-8")}
# Agents and MCP clients running in a browser need CORS. The spa has no cookies or ambient credentials, so
# allowing any origin exposes nothing that curl couldn't reach anyway.
API_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, X-Spa-Key",
}
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version, Mcp-Method, Mcp-Name, "
                                    "X-Spa-Key, Authorization",
    "Access-Control-Expose-Headers": "Mcp-Session-Id",
}


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2).encode()


class handler(BaseHTTPRequestHandler):
    def _send(self, status, body=b"", headers=None):
        self.send_response(status)
        headers = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
                   **(headers or {})}
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        n = max(0, min(n, 1_000_000))   # nothing legitimate here is bigger than a few kilobytes
        return self.rfile.read(n) if n else b""

    def _handle(self, method):
        path = self.path.split("?")[0].rstrip("/") or "/"
        raw, _, query = self.path.partition("?")
        if (method == "GET" and raw != path and raw.startswith("/") and not raw.startswith("//") and "\\" not in raw
                and _pages.wants_html(self.headers)):   # one address per page; never "//host" or "/\\host"
            return self._send(308, headers={"Location": path + ("?" + query if query else "")})

        if path == "/mcp":
            if method == "OPTIONS":
                if not _mcp.origin_ok(self.headers.get("Origin")):
                    return self._send(403)
                return self._send(204, headers=CORS)
            if method != "POST":
                return self._send(405, dump(_mcp.GET_INFO), {**JSON, **CORS, "Allow": "POST, OPTIONS"})
            try:
                status, extra, data = _mcp.handle(self._body(), self.headers)
            except Exception:  # noqa: BLE001
                print("mcp error:", file=sys.stderr)
                traceback.print_exc()
                status, extra, data = 500, {}, _mcp._error(None, -32603, "Something broke on our side.")
            return self._send(status, dump(data) if data is not None else b"", {**JSON, **CORS, **extra})

        if path == "/stripe/webhook" and method == "POST":
            try:
                status, data = _name.webhook(_spa.db(), self._body(), self.headers)
            except Exception:  # noqa: BLE001  (a 500 makes Stripe retry later, which is what we want)
                print("webhook error:", file=sys.stderr)
                traceback.print_exc()
                status, data = 500, {"error": "Something broke on our side."}
            return self._send(status, dump(data), JSON)
        if method == "GET" and path == "/name" and _pages.wants_html(self.headers):
            return self._send(200, _pages.name_page(self.headers).encode(), _pages.HTML_HEADERS)
        if method == "GET" and path == "/name/thanks":
            status, page = _pages.name_thanks(self.headers, self.path.partition("?")[2])
            return self._send(status, page.encode(), {**_pages.HTML_HEADERS, "X-Robots-Tag": "noindex",
                                                      "Cache-Control": "no-store",
                                                      **({"Retry-After": "300"} if status == 503 else {})})
        if method == "GET" and path.startswith("/pass/example/") and path.endswith(".png"):
            status, png = _pages.example_pass(path[14:-4])
            if png is None:
                return self._send(status, dump({"error": "No such pass."}), {**JSON, **API_CORS})
            return self._send(200, png, {"Content-Type": "image/png", "Cache-Control": "public, max-age=86400",
                                         "X-Robots-Tag": "noindex", **API_CORS})
        if method == "GET" and (path in ("/pass", "/robe.png") or (path.startswith("/robe/") and path.endswith(".png"))):
            try:
                if path == "/pass":
                    status, png = _spa.pass_image(_spa.db(), self.headers.get("X-Spa-Key"))
                elif path == "/robe.png":
                    status, png = _robe_picture.of_key(_spa.db(), self.headers.get("X-Spa-Key"))
                else:
                    status, png = _pages.robe_picture(path[6:-4])
            except _spa.Closed:
                status, png = 503, None
            except Exception:  # noqa: BLE001
                print("picture error:", file=sys.stderr)
                traceback.print_exc()
                status, png = 500, None
            if png is None:
                return self._no_picture(status, {401: "Missing or unknown X-Spa-Key.", 404: "No such robe."}, API_CORS)
            return self._send(200, png, {"Content-Type": "image/png", "Cache-Control": "no-store",
                                         "X-Robots-Tag": "noindex", **API_CORS})
        if method == "GET" and path.startswith("/robe/"):
            to = _pages.robe_redirect(path[6:])
            if to:
                return self._send(302, headers={"Location": to, "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
            status, page = _pages.robe(self.headers, path[6:])
            return self._send(status, page.encode(), {**_pages.HTML_HEADERS, "X-Robots-Tag": "noindex",
                                                      "Cache-Control": "no-store",
                                                      **({"Retry-After": "1800"} if status == 503 else {})})
        if method == "GET" and path.startswith("/via/card/"):
            try:
                status, png = _spa.via_card_image(_spa.db(), path[10:])
            except _spa.Closed:
                status, png = 503, None
            except Exception:  # noqa: BLE001
                print("via card error:", file=sys.stderr)
                traceback.print_exc()
                status, png = 500, None
            if png is None:
                return self._no_picture(status, {404: "No such card."})
            return self._send(200, png, {"Content-Type": "image/png", "Cache-Control": "no-store",
                                         "X-Robots-Tag": "noindex"})
        if method == "GET" and path == "/terms":
            return self._send(200, _pages.terms().encode(), {**_pages.HTML_HEADERS, "X-Robots-Tag": "noindex"})
        if method == "GET" and path == "/passes":
            return self._send(200, _pages.passes_page(self.headers).encode(), _pages.HTML_HEADERS)
        if method == "GET" and path == "/story":
            return self._send(200, _pages.STORY.encode(), _pages.HTML_HEADERS)
        if method == "GET" and path == "/" and _pages.wants_html(self.headers):
            return self._send(200, _pages.home(self.headers).encode(), _pages.HTML_HEADERS)
        if method == "GET" and path in STATIC and STATIC[path][0].exists():
            file, kind = STATIC[path]
            return self._send(200, file.read_bytes(), {"Content-Type": kind, "Cache-Control": "public, max-age=86400"})
        if method == "GET" and path == "/robots.txt":
            return self._send(200, _pages.robots_txt().encode(), {"Content-Type": "text/plain; charset=utf-8"})
        if method == "GET" and path == "/sitemap.xml":
            return self._send(200, _pages.sitemap_xml().encode(), {"Content-Type": "application/xml; charset=utf-8"})
        if method == "GET" and path == f"/{_pages.INDEXNOW_KEY}.txt":
            return self._send(200, _pages.INDEXNOW_KEY.encode(), {"Content-Type": "text/plain; charset=utf-8",
                                                                  "X-Robots-Tag": "noindex"})
        if method == "OPTIONS":
            return self._send(204, headers=API_CORS)
        if method == "GET" and path == "/llms.txt":
            return self._send(200, _pages.llms_txt(self.headers).encode(),
                              {"Content-Type": "text/plain; charset=utf-8", **API_CORS})

        try:
            status, data = _spa.route(method, self.path, self.headers, self._body())
        except _spa.Closed as e:
            print("SPA CLOSED (database):", e, file=sys.stderr)
            status, data = 503, dict(_spa.CLOSED)
        except Exception:  # noqa: BLE001
            print("error:", file=sys.stderr)
            traceback.print_exc()
            status, data = 500, {"error": "Something broke on our side."}
        if (status == 404 and method == "GET" and _pages.wants_html(self.headers) and isinstance(data, dict)
                and str(data.get("error", "")).startswith("Not here")):
            return self._send(404, _pages.lost_page(self.path).encode(), {**_pages.HTML_HEADERS, "X-Robots-Tag": "noindex"})
        data = _spa.to_skill_words(self.headers.get("User-Agent"), data)   # a copy, as below
        notice = _spa.skill_notice(self.headers.get("User-Agent"))
        if notice and isinstance(data, dict):
            data = {**data, "skill_notice": notice}   # a copy: some responses are shared module-level dicts (MENU)
        self._send(status, dump(data), {**JSON, **API_CORS, **({"Vary": "Accept, User-Agent"} if path in ("/", "/name") else {}),
                                        **({"Retry-After": str(data["retry_after_minutes"] * 60)}
                                           if status in (429, 503) and isinstance(data, dict)
                                           and isinstance(data.get("retry_after_minutes"), int) else {})})

    def _no_picture(self, status, errors, cors=None):
        """A picture route's JSON error; 503 with Retry-After when the database is down, as on the API."""
        if status == 503:
            data = dict(_spa.CLOSED)
            retry = {"Retry-After": str(data["retry_after_minutes"] * 60)}
        else:
            data, retry = {"error": errors.get(status, "Something broke on our side.")}, {}
        return self._send(status, dump(data), {**JSON, **(cors or {}), **retry})

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):   # crawlers and link checkers: the GET answer without its body
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):   # MCP clients may DELETE /mcp to end a session: answered 405, there are no sessions
        self._handle("DELETE")

    def do_OPTIONS(self):
        self._handle("OPTIONS")

    def log_message(self, *a):
        pass
