"""The site's test server, shared by the test_web_*.py files: agentspa.ai in-process on a temporary SQLite file.

Each test file starts its own server and database in setUpModule and stops it in tearDownModule.
Never web/spa.db, never production.
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

WEB_API = Path(__file__).resolve().parent.parent / "web" / "api"
URL = None
_stop = None


def start():
    """Start the server on a fresh database. Returns (URL, the _spa module)."""
    global URL, _stop
    if os.environ.get("DATABASE_URL"):
        raise unittest.SkipTest("DATABASE_URL is set: refusing to run near production")
    if str(WEB_API) not in sys.path:
        sys.path.insert(0, str(WEB_API))
    import _spa
    import index
    tmp = tempfile.TemporaryDirectory()
    _spa._db = _spa.Local(Path(tmp.name) / "spa.db")
    _spa.init_schema(_spa._db)
    _spa._opening.OPENING_UNTIL = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), index.handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    URL = f"http://127.0.0.1:{server.server_address[1]}"

    def stop():
        server.shutdown()
        server.server_close()
        _spa._db = None
        tmp.cleanup()
    _stop = stop
    return URL, _spa


def stop():
    _stop()


def call(method, path, body=None, headers=None, raw=None, binary=False):
    """Returns (status, headers, text), or bytes instead of text with binary=True."""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(URL + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out = r.read()
            return r.status, r.headers, out if binary else out.decode()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers, e.read().decode()


def jcall(method, path, body=None, headers=None):
    status, h, text = call(method, path, body, headers)
    return status, json.loads(text) if text else None
