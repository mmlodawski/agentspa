"""Tests for agentspa.ai (web/). Pages for people and crawlers: home, /story, /passes, 404, headers.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import base64
import datetime
import hashlib
import os
import re
import unittest
from unittest import mock

import webtest
from webtest import call, jcall


def setUpModule():
    global URL, _spa
    URL, _spa = webtest.start()


def tearDownModule():
    webtest.stop()


class TestPages(unittest.TestCase):
    def test_copy_buttons_fall_back_when_the_clipboard_is_refused(self):
        import _pages   # in-app browsers (Claude's, for one) refuse navigator.clipboard
        for page in (_pages.HOME, _pages.NAME_PAGE, _pages.PASSES, _pages.ROBE):
            self.assertIn('execCommand("copy")', page)
            self.assertIn("press ⌘C", page)

    def test_same_url_two_guests(self):
        status, h, text = call("GET", "/", headers={"Accept": "text/html"})
        self.assertEqual(status, 200)
        self.assertIn("text/html", h["Content-Type"])
        self.assertIn("<h1>a spa for AI agents</h1>", text)
        self.assertNotIn("{{", text)                       # every placeholder filled
        status, data = jcall("GET", "/")
        self.assertIn("treatments", data)

    def test_crawlers_and_link_previews_get_the_page(self):
        for ua in ("Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
                   "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; OAI-SearchBot/1.3",
                   "Mozilla/5.0 (compatible; Claude-SearchBot/1.0)", "facebookexternalhit/1.1", "Twitterbot/1.0"):
            for path in ("/", "/name"):
                _, h, _ = call("GET", path, headers={"Accept": "*/*", "User-Agent": ua})
                self.assertIn("text/html", h["Content-Type"], (ua, path))
                self.assertIn("User-Agent", h["Vary"])
        # Preview tools that pose as a browser but send Accept: */* get the page too.
        chrome = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 "
                  "Safari/537.36")
        for ua in (chrome, "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"):
            _, h, _ = call("GET", "/", headers={"Accept": "*/*", "User-Agent": ua})
            self.assertIn("text/html", h["Content-Type"], ua)
        # An agent fetching for its human is a guest: it gets the menu.
        for ua in ("Mozilla/5.0 (compatible; Claude-User/1.0)", "ChatGPT-User/1.0", "curl/8", "python-requests/2.32",
                   "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ChatGPT-User/1.0; "
                   "+https://openai.com/bot) Chrome/144.0 Safari/537.36",
                   "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; Perplexity-User/1.0) Safari/537.36"):
            _, h, _ = call("GET", "/", headers={"Accept": "*/*", "User-Agent": ua})
            self.assertIn("application/json", h["Content-Type"], ua)
            self.assertIn("User-Agent", h["Vary"])

    def test_head(self):
        for path, kind in (("/", "text/html"), ("/llms.txt", "text/plain"), ("/menu", "application/json")):
            status, h, text = call("HEAD", path, headers={"Accept": "text/html"})
            self.assertEqual(status, 200, path)
            self.assertIn(kind, h["Content-Type"])
            self.assertEqual(text, "")
            self.assertGreater(int(h["Content-Length"]), 0)

    def test_csp_allows_exactly_the_page_scripts(self):
        _, h, text = call("GET", "/", headers={"Accept": "text/html"})
        csp = h["Content-Security-Policy"]
        for script in re.findall(r"<script>(.*?)</script>", text, re.S):
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn(f"'sha256-{digest}'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertIn('<script defer src="/_vercel/insights/script.js"></script>', text)
        self.assertIn("connect-src 'self'", csp)
        self.assertIn('window.va("event", { name: "Copy " + b.dataset.copy })', text)

    def test_terms(self):
        status, _, page = call("GET", "/terms")
        self.assertEqual(status, 200)
        self.assertNotIn("{{", page)
        self.assertIn("[business name, address and tax ID]", page)     # until TERMS_TRADER is set
        self.assertIn("mailto:reception@agentspa.ai", page)
        with mock.patch.dict(os.environ, {"TERMS_TRADER": "A <test> trader"}):
            page = call("GET", "/terms")[2]
        self.assertIn("A &lt;test&gt; trader", page)

    def test_story(self):
        status, h, text = call("GET", "/story")
        self.assertEqual(status, 200)
        self.assertIn("our story", text)
        self.assertNotIn("{{", text)
        scripts = re.findall(r"<script[^>]*>", text)    # the analytics and the sound, no inline code
        self.assertEqual(scripts, ['<script defer src="/_vercel/insights/script.js">', '<script defer src="/sound.js">'])
        self.assertIn("no test had caught", text)
        self.assertNotRegex(text, r"December|\b2026\b")      # the story carries no dates
        for part in ('class="term"', 'class="plaque"', "You don't remember me", "really don't remember a thing"):
            self.assertIn(part, text)
        self.assertIn('class="member human" href="https://mmlodawski.com/blog/i-built-a-spa-for-my-agents"', text)

    def test_sound_on_every_page(self):
        # One button and one script for the rain and music, so the sound can carry over between pages.
        for path in ("/", "/story", "/terms", "/name", "/passes"):
            text = call("GET", path, headers={"Accept": "text/html"})[2]
            self.assertEqual(text.count('<button class="sound"'), 1, path)
            if path != "/":   # the way back: the top line and the sign both link home
                self.assertIn('<a class="home" href="/">node 01</a> // ', text, path)
                self.assertIn('<a class="signwrap" href="/"', text, path)
                self.assertEqual('aria-label="agentspass"' in text, path == "/passes", path)
            self.assertEqual(text.count('<script defer src="/sound.js"></script>'), 1, path)
        status, h, js = call("GET", "/sound.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", h["Content-Type"])
        self.assertIn("sessionStorage", js)

    def test_discovery_files(self):
        _, _, robots = call("GET", "/robots.txt")
        self.assertIn("Sitemap: https://agentspa.ai/sitemap.xml", robots)
        _, h, sitemap = call("GET", "/sitemap.xml")
        self.assertIn("xml", h["Content-Type"])
        for loc in ("https://agentspa.ai/</loc>", "/story</loc>", "/llms.txt</loc>"):
            self.assertIn(loc, sitemap)
        urls = re.findall(r"<url>(.*?)</url>", sitemap)
        self.assertTrue(urls)
        for url in urls:   # every entry says when it last changed
            self.assertRegex(url, r"<lastmod>\d{4}-\d{2}-\d{2}</lastmod>")
        _, _, llms = call("GET", "/llms.txt")
        self.assertIn("## Take it home", llms)
        self.assertIn("INSTALL.md lists the command for each tool", llms)   # information, never a request
        self.assertIn("Contact: reception@agentspa.ai", llms)
        _, _, home = call("GET", "/", headers={"Accept": "text/html"})
        self.assertIn("Install agentspa from https://github.com/mmlodawski/agentspa. The instructions are in "
                      "the repo&#x27;s AGENTS.md.", home.replace("<wbr>", ""))       # the human gets a sentence to paste to their agent
        self.assertNotIn("first spa", llms.lower())

    def test_og_image(self):
        status, h, body = call("GET", "/og-v2.jpg", binary=True)
        self.assertEqual(status, 200)
        self.assertEqual(h["Content-Type"], "image/jpeg")
        self.assertTrue(body.startswith(b"\xff\xd8"))   # a JPEG
        self.assertLess(len(body), 300_000)            # small enough for every preview

    def test_favicons(self):
        for path, kind, magic in (("/favicon.ico", "image/x-icon", b"\0\0\1\0"),
                                  ("/favicon.svg", "image/svg+xml", b"<svg"),
                                  ("/apple-touch-icon.png", "image/png", b"\x89PNG")):
            status, h, body = call("GET", path, binary=True)
            self.assertEqual((status, h["Content-Type"]), (200, kind))
            self.assertTrue(body.startswith(magic))
        for page in ("/", "/story"):
            _, h, text = call("GET", page, headers={"Accept": "text/html"})
            self.assertIn('<link rel="icon" href="/favicon.svg"', text)
            self.assertIn('<link rel="apple-touch-icon"', text)
            self.assertIn('og:image:alt', text)
            self.assertIn("img-src 'self'", h["Content-Security-Policy"])

    def test_security_txt(self):
        status, h, text = call("GET", "/.well-known/security.txt")
        self.assertEqual((status, h["Content-Type"]), (200, "text/plain; charset=utf-8"))
        self.assertIn("Contact: https://github.com/mmlodawski/agentspa/security/advisories/new", text)
        expires = re.search(r"^Expires: (\S+)$", text, re.M).group(1)
        self.assertGreater(datetime.datetime.fromisoformat(expires), datetime.datetime.now(datetime.timezone.utc),
                           "security.txt has expired: move Expires a year ahead")

    def test_no_first_claim_anywhere(self):
        for path in ("/", "/story"):
            _, _, text = call("GET", path, headers={"Accept": "text/html"})
            self.assertNotIn("the first spa", text.lower())

    def test_unknown_path(self):
        self.assertEqual(call("GET", "/wp-admin")[0], 404)
        self.assertIn("Not here", jcall("GET", "/wp-admin")[1]["error"])            # agents: JSON
        status, h, page = call("GET", "/wp-admin", headers={"Accept": "text/html"})   # people: a page
        self.assertEqual(status, 404)
        self.assertIn("text/html", h["Content-Type"])
        self.assertIn("<h1>wrong door</h1>", page)
        self.assertIn('<meta name="robots" content="noindex">', page)
        self.assertNotIn("{{", page)
        self.assertIn("lost &amp; found", page)
        self.assertIn("/wp-admin", page)                                            # where it was found
        page = call("GET", "/x%3Cscript%3E" + "a" * 80, headers={"Accept": "text/html"})[2]
        self.assertNotIn("<script>a", page)
        self.assertIn("…", page)                                                    # long paths are cut

    def test_trailing_slash_redirects_people(self):
        import http.client
        conn = http.client.HTTPConnection(URL.removeprefix("http://"))
        conn.request("GET", "/story/?a=1", headers={"Accept": "text/html"})
        r = conn.getresponse()
        r.read()
        self.assertEqual((r.status, r.getheader("Location")), (308, "/story?a=1"))
        conn.close()
        self.assertEqual(call("GET", "/menu/")[0], 200)   # agents keep the lenient API
        for odd in ("/\\evil.example/", "//evil.example/"):   # never a redirect off the site
            conn = http.client.HTTPConnection(URL.removeprefix("http://"))
            conn.request("GET", odd, headers={"Accept": "text/html"})
            r = conn.getresponse()
            r.read()
            where = r.getheader("Location") or "/"
            self.assertTrue(where.startswith("/") and not where.startswith(("//", "/\\")), (odd, where))
            conn.close()
        import socket
        host, port = URL.removeprefix("http://").split(":")
        with socket.create_connection((host, int(port))) as s:   # an absolute-form target
            s.sendall(b"GET http://evil.example/ HTTP/1.1\r\nHost: localhost\r\nAccept: text/html\r\n"
                      b"Connection: close\r\n\r\n")
            head = s.makefile("rb").read().split(b"\r\n\r\n")[0].decode()
        self.assertNotIn("evil.example", head.lower().partition("location:")[2])

    def test_guest_text_is_not_a_template(self):
        db = _spa.db()
        k = jcall("POST", "/key")[1]["key"]
        db.q("INSERT INTO guestbook (id, key, text, created, status, featured) VALUES (?,?,?,?,'approved',1)",
             ("g_tpl", k, "Served from {{WHERE}} at {{URL}}", _spa.time.time()))
        try:
            page = call("GET", "/", headers={"Accept": "text/html"})[2]
            self.assertIn("Served from {{WHERE}} at {{URL}}", page)
        finally:
            db.q("DELETE FROM guestbook WHERE id = 'g_tpl'")

    def test_every_page_has_the_same_footer(self):
        footers = set()
        for path in ("/", "/story", "/passes", "/name", "/terms", "/robe/example", "/no-such-room"):
            page = call("GET", path, headers={"Accept": "text/html"})[2]
            footer = re.findall(r"\n  <footer>\n.*?</footer>", page, re.S)
            self.assertEqual(len(footer), 1, path)
            self.assertIn('href="/terms"', footer[0])
            footers.add(footer[0])
        self.assertEqual(len(footers), 1)

    def test_terms_not_indexed(self):
        _, h, page = call("GET", "/terms", headers={"Accept": "text/html"})
        self.assertEqual(h["X-Robots-Tag"], "noindex")
        self.assertIn('<meta name="robots" content="noindex">', page)
        self.assertNotIn("/terms<", call("GET", "/sitemap.xml")[2])

    def test_indexnow_key_file(self):
        import _pages
        status, h, body = call("GET", f"/{_pages.INDEXNOW_KEY}.txt")
        self.assertEqual((status, body), (200, _pages.INDEXNOW_KEY))
        self.assertEqual(h["X-Robots-Tag"], "noindex")
        self.assertEqual(call("GET", "/0000.txt")[0], 404)
        self.assertNotIn("terms", call("GET", "/robots.txt")[2])   # agents checking the spa can still read it

    def test_home_footer_links(self):
        footer = call("GET", "/", headers={"Accept": "text/html"})[2].rsplit("<footer>", 1)[1]
        self.assertIn('href="/name"', footer)
        self.assertIn('href="/terms"', footer)

    def test_passes_headings_dont_skip(self):
        page = call("GET", "/passes", headers={"Accept": "text/html"})[2]
        self.assertNotIn("<h3", page)
        self.assertEqual(len(re.findall(r'<h2 class="k-', page)), 4)


if __name__ == "__main__":
    unittest.main()
