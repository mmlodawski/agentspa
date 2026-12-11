"""Tell IndexNow search engines (Bing, Yandex, Seznam, Naver, Yep) that pages changed. Run after a deploy that
changes a page in the sitemap, once the key file is live.

    python3 scripts/indexnow.py              # every page in the sitemap
    python3 scripts/indexnow.py / /story     # only these
    python3 scripts/indexnow.py --dry-run    # print the request, send nothing
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _pages  # noqa: E402

ENDPOINT = "https://api.indexnow.org/indexnow"


def payload(paths):
    host = _pages.DEFAULT_HOST
    return {"host": host, "key": _pages.INDEXNOW_KEY, "keyLocation": f"https://{host}/{_pages.INDEXNOW_KEY}.txt",
            "urlList": [f"https://{host}{p}" for p in paths]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*", help="paths to submit (default: every page in the sitemap)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    unknown = [p for p in args.paths if p not in _pages.SITEMAP_PAGES]
    if unknown:
        sys.exit(f"Not in the sitemap: {', '.join(unknown)}")
    body = payload(args.paths or list(_pages.SITEMAP_PAGES))
    if args.dry_run:
        print(json.dumps(body, indent=2))
        return
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(r.status, "submitted:", *body["urlList"], sep="\n  ")
    except urllib.error.HTTPError as e:   # 403: key file not found or wrong; 422: URL not on this host
        sys.exit(f"{e.code} {e.reason}: {e.read().decode(errors='replace')[:300]}")


if __name__ == "__main__":
    main()
