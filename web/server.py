"""Local agentspa server: python3 server.py [port]   (default 8765, SQLite in spa.db)."""

import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

# /name shows its buy button as production does; locally the button goes nowhere.
for var, value in (("NAME_LINK_OPENING", "#"), ("NAME_LINK", "#"), ("NAME_TERMS_URL", "/terms")):
    os.environ.setdefault(var, value)

sys.path.insert(0, str(Path(__file__).parent / "api"))
from index import handler  # noqa: E402

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"agentspa: http://localhost:{port}/menu")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
