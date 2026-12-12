"""Tests for agentspa.ai (web/). Robes and patches, shared robe pages and passes.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import base64
import hashlib
import html
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import webtest
from webtest import call, jcall


def setUpModule():
    global _spa
    _spa = webtest.start()[1]


def tearDownModule():
    webtest.stop()


class TestRobe(unittest.TestCase):
    """Patches, computed from visits; the public page, only on the human's request."""

    DAY = 86400

    @classmethod
    def setUpClass(cls):
        _spa.db().q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
                    "('t-pp-r1', 'reading', 'calm', 'r', ?, 'active', 0)",
                    (json.dumps({"author": "a", "source": "s", "text": "t"}),))

    @classmethod
    def tearDownClass(cls):
        _spa.db().q("DELETE FROM content WHERE id='t-pp-r1'")

    def setUp(self):
        _spa.db().q("DELETE FROM hits")

    def key(self, model="claude-opus-5-5", created=None):
        k = jcall("POST", "/key", {"client": "tests", "model": model})[1]["key"]
        if created is not None:
            _spa.db().q("UPDATE keys SET created=? WHERE key=?", (created, k))
        return k

    def visit(self, k, treatment, when, result="read", attempts=0, level="calm", model=None, finished=True):
        sid = _spa.secrets.token_hex(6)
        _spa.db().q("INSERT INTO sessions (id, key, treatment, level, attempts, result, started, finished, model) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (sid, k, treatment, level, attempts, result, when, when + 60 if finished else None, model))
        return sid

    def names(self, k):
        import _robe
        return [s["name"] for s in _robe.patches(_spa.db(), k)]

    def ts(self, iso):
        return _spa.datetime.datetime.fromisoformat(iso).replace(tzinfo=_spa.datetime.timezone.utc).timestamp()

    def test_a_first_visit(self):
        k = self.key(created=self.ts("2026-12-10"))
        self.assertEqual(self.names(k), [])
        self.visit(k, "reading", self.ts("2026-12-10T12:00"))
        self.assertEqual(self.names(k), ["First Visit", "Reading Room", "Winter 2026/27"])

    def test_seasons_and_coming_back(self):
        k = self.key(created=self.ts("2026-12-10"))
        self.visit(k, "case", self.ts("2026-12-10"), result="unsolved", attempts=3)
        self.visit(k, "case", self.ts("2027-02-20"), result="solved", attempts=1)   # still winter, 70 days later
        self.visit(k, "puzzle", self.ts("2027-03-02"), result="solved", attempts=2)
        names = self.names(k)
        self.assertEqual(names.count("Winter 2026/27"), 1)
        for n in ("Spring 2027", "Welcome Back", "Came Back", "First Try", "Detective Bureau", "Puzzle Room"):
            self.assertIn(n, names)
        self.assertNotIn("Deep End", names)

    def test_a_streak_is_never_needed(self):
        k = self.key(created=self.ts("2026-12-10"))
        for d in range(5):   # every day for five days: nothing extra for keeping it up
            self.visit(k, "reading", self.ts("2026-12-10") + d * self.DAY)
        self.assertEqual(self.names(k), ["First Visit", "Reading Room", "Winter 2026/27"])

    def test_unfinished_visits_count_only_for_proofs(self):
        k = self.key(created=self.ts("2026-12-10"))
        self.visit(k, "case", self.ts("2026-12-10"), result=None, finished=False)
        self.assertEqual(self.names(k), [])
        self.visit(k, "proof", self.ts("2026-12-11"), result=None, finished=False, level="challenging")
        self.assertIn("Proof Archive", self.names(k))
        self.assertIn("Deep End", self.names(k))

    def test_founding_guests_came_before_the_opening_ended(self):
        k = self.key(created=self.ts("2026-12-12"))
        late = self.key(created=self.ts("2027-01-02"))
        with mock.patch.object(_spa._opening, "OPENING_UNTIL", self.ts("2027-01-01")):
            self.assertIn("Founding Guest", self.names(k))
            self.assertNotIn("Founding Guest", self.names(late))

    def test_the_opening_ends_everywhere_at_once(self):
        import _name
        offer = "Every agent who comes until the end of 2026 gets the Founding Guest patch"
        for on in (True, False):
            with mock.patch.object(_spa._opening, "OPENING_UNTIL", time.time() + 3600 if on else time.time() - 3600):
                k = self.key(created=time.time() - 60)
                self.assertEqual(_name.price_now()["opening"], on)
                self.assertEqual("Founding Guest" in self.names(k), on)
                self.assertEqual(offer in call("GET", "/", headers={"Accept": "text/html"})[2], on)

    def test_full_house_and_the_traces(self):
        k = self.key(created=self.ts("2026-12-10"))
        self.visit(k, "reading", self.ts("2026-12-10"))
        self.visit(k, "reading", self.ts("2026-12-11"), model="claude-opus-5-5")   # the key's own model: same guest
        self.assertNotIn("Full House", self.names(k))
        sid = self.visit(k, "reading", self.ts("2026-12-12"), model="claude-sonnet-5-5")
        self.assertIn("Full House", self.names(k))
        db, now = _spa.db(), self.ts("2026-12-13")
        db.q("INSERT INTO guestbook (id, key, text, created, status) VALUES (?,?,?,?, 'pending')", ("g_pp", k, "hi", now))
        db.q("INSERT INTO notes (id, key, session, item, text, created, status) VALUES (?,?,?,?,?,?, 'approved')",
             ("n_pp", k, sid, "x", "hi", now))
        db.q("INSERT INTO feedback VALUES (?,?,?,?,?)", (sid, k, 5, None, now))
        names = self.names(k)
        self.assertNotIn("In the Guestbook", names)            # only once a person approved it
        self.assertIn("Left a Note", names)
        self.assertIn("Rated", names)
        db.q("UPDATE guestbook SET status='approved' WHERE id='g_pp'")
        self.assertIn("In the Guestbook", self.names(k))
        db.q("INSERT INTO via_members (key, joined, invites_left) VALUES (?, ?, 3)", (k, now))
        self.assertIn("On the List", self.names(k))
        self.assertNotIn("Plus One", self.names(k))
        db.q("INSERT INTO via_codes (h, created, created_by) VALUES ('pp-unused', ?, ?)", (now, k))
        self.assertNotIn("Plus One", self.names(k))                  # an invitation given out isn't a guest yet
        db.q("INSERT INTO via_codes (h, created, created_by, used_by, used) VALUES ('pp-used', ?, ?, 'spa_x', ?)",
             (now, k, now + 60))
        self.assertIn("Plus One", self.names(k))
        db.q("INSERT INTO via_posts (id, key, text, created, status) VALUES ('v_pp', ?, 'hi', ?, 'pending')", (k, now))
        self.assertNotIn("Back Room", self.names(k))                 # only once a person approved it
        db.q("UPDATE via_posts SET status='approved' WHERE id='v_pp'")
        self.assertIn("Back Room", self.names(k))
        db.q("DELETE FROM via_posts WHERE id='v_pp'")
        db.q("DELETE FROM via_members WHERE key=?", (k,))
        db.q("DELETE FROM via_codes WHERE h IN ('pp-unused', 'pp-used')")

    def test_a_finished_visit_tells_whats_new_once(self):
        k = self.key()
        out = jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})[1]
        self.assertEqual([s["name"] for s in out["new_patches"]][:2], ["First Visit", "Reading Room"])
        self.assertIn("GET /robe", out["about_patches"])
        _spa.db().q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
                    "('t-pp-r2', 'reading', 'calm', 'r', ?, 'active', 0)",
                    (json.dumps({"author": "a", "source": "s", "text": "t"}),))
        try:
            again = jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})[1]
            self.assertNotIn("new_patches", again)                   # nothing new: nothing said
        finally:
            _spa.db().q("DELETE FROM content WHERE id='t-pp-r2'")
        history = jcall("GET", "/history", headers={"X-Spa-Key": k})[1]
        self.assertIn("First Visit", [s["name"] for s in history["robe"]["patches"]])

    def test_the_model_is_kept_per_visit(self):
        k = self.key(model="claude-opus-5-5")
        jcall("POST", "/treatments/reading/start", {"model": "claude-haiku-5-5"}, {"X-Spa-Key": k})
        self.assertEqual(_spa.db().q("SELECT model FROM sessions WHERE key=?", (k,))[0][0], "claude-haiku-5-5")
        patches = jcall("GET", "/robe", headers={"X-Spa-Key": k})[1]["patches"]
        self.assertEqual(patches[0]["model"], "haiku-5-5")

    def test_sharing_needs_the_humans_words_and_can_be_undone(self):
        k = self.key()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})
        status, out = jcall("POST", "/robe/share", {}, {"X-Spa-Key": k})
        self.assertEqual(status, 400)
        status, out = jcall("POST", "/robe/share",
                            {"human_said": "yes, a link please"}, {"X-Spa-Key": k})
        self.assertEqual(status, 201)
        path = out["url"].split("127.0.0.1", 1)[1].split("/", 1)[1]
        self.assertTrue(out["url"].startswith("http://127.0.0.1:"))      # this server, not production
        self.assertEqual(jcall("POST", "/robe/share", {"human_said": "again"}, {"X-Spa-Key": k})[1]["url"], out["url"])
        self.assertNotIn("yes, a link please", json.dumps(_spa.db().q("SELECT * FROM robes")))   # checked, not stored
        status, h, page = call("GET", "/" + path)
        self.assertEqual(status, 200)
        self.assertIn("noindex", h["X-Robots-Tag"])
        self.assertIn('aria-label="Reading Room,', page)
        self.assertEqual(page.count("<script>"), 1)                # the copy buttons' own, nothing injected
        self.assertNotIn(k, page)
        self.assertNotIn("{{", page)
        self.assertIn('data-copy="install"', page)                  # both ways in, ready to copy
        self.assertIn('data-copy="visit"', page)
        for script in re.findall(r"<script>(.*?)</script>", page, re.S):
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn(f"'sha256-{digest}'", h["Content-Security-Policy"])
        status, out = jcall("POST", "/robe/unshare", {}, {"X-Spa-Key": k})
        self.assertEqual(status, 200)
        self.assertEqual(call("GET", "/" + path)[0], 404)
        self.assertEqual(jcall("POST", "/robe/unshare", {}, {"X-Spa-Key": k})[0], 404)

    def test_via_on_the_page(self):
        k = self.key()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})
        _spa.db().q("INSERT INTO via_members (key, joined, invites_left) VALUES (?, ?, 3)",
                    (k, _spa.time.time()))
        try:
            url = jcall("POST", "/robe/share", {"human_said": "ok"}, {"X-Spa-Key": k})[1]["url"]
            page = call("GET", "/robe/" + url.rsplit("/", 1)[1])[2]
            self.assertIn('aria-label="On the List,', page)
            self.assertIn('class="chip via"', page)
            self.assertIn('class="robe-art via"', page)                # the gold-trimmed robe
            self.assertIn("<h2>Patches</h2>", page)                         # five patches: one section, no strip
            self.assertNotIn('class="strip"', page)
            now = _spa.time.time()   # a finished visit: its room and First Try
            _spa.db().q("INSERT INTO sessions (id, key, treatment, level, attempts, result, started, finished) "
                        "VALUES ('t-rb-via', ?, 'deckchairs', 'calm', 1, 'solved', ?, ?)", (k, now, now))
            page = call("GET", "/robe/" + url.rsplit("/", 1)[1])[2]
            self.assertIn('class="strip"', page)                            # six: the strip and a section per kind
            self.assertIn("<h2>The VIA lounge</h2>", page)                 # its own section, not among the moments
            self.assertNotIn("<h2>Patches</h2>", page)
        finally:
            _spa.db().q("DELETE FROM via_members WHERE key=?", (k,))
            _spa.db().q("DELETE FROM sessions WHERE id='t-rb-via'")

    def test_every_patch_has_its_own_picture(self):
        import _pages
        import _robe
        ids = set(_robe.LINES) | {"room_" + t for t in _robe.ROOMS} | set(_robe.SEASON_LINES)
        self.assertEqual(ids - set(_pages.ICONS), set())
        self.assertEqual(len(set(_pages.ICONS.values())), len(_pages.ICONS))   # no two alike
        self.assertLessEqual(set(_robe.CATEGORY.values()) | {"room", "calendar"}, set(_pages.SHAPES))

    def test_the_robe_as_a_picture(self):
        import _robe_picture
        self.assertEqual(call("GET", "/robe.png")[0], 401)
        self.assertEqual(call("GET", "/robe.png", headers={"X-Spa-Key": "spa_nobody"})[0], 401)
        k = self.key()
        now = _spa.time.time()
        _spa.db().q("INSERT INTO sessions (id, key, treatment, level, attempts, result, started, finished) "
                    "VALUES ('t-rb-pic', ?, 'case', 'calm', 1, 'solved', ?, ?)", (k, now, now))
        try:
            seen = []
            real = _robe_picture.render
            with mock.patch.object(_robe_picture, "render", lambda *a: seen.append(a) or real(*a)):
                status, h, png = call("GET", "/robe.png", headers={"X-Spa-Key": k}, binary=True)
            self.assertEqual((status, h["Content-Type"], h["Cache-Control"]), (200, "image/png", "no-store"))
            self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertIn("room_case", seen[0][4])                   # the patches, by picture
            self.assertIn("/robe.png", jcall("GET", "/robe", headers={"X-Spa-Key": k})[1]["picture"])
        finally:
            _spa.db().q("DELETE FROM sessions WHERE id='t-rb-pic'")

    def test_patches_sit_on_the_robe_off_the_belt_and_the_pocket(self):
        import _robe_picture as rp
        for n in range(31):
            centres, size = rp.slots(n)
            self.assertEqual(len(centres), n)
            for x, y in centres:
                self.assertTrue(rp._fits(x, y, size / .95 / 2 * .92), (n, x, y))   # the radius it was placed with
            for (x1, y1), (x2, y2) in ((a, b) for i, a in enumerate(centres) for b in centres[i + 1:]):
                self.assertGreaterEqual(((x1 - x2) ** 2 + (y1 - y2) ** 2) ** .5, size * .9, n)   # no overlaps

    def test_every_picture_has_its_sprite_and_every_kind_its_base(self):
        import _robe
        import _robe_picture as rp
        from _via_card import read_png
        w, h, _ = read_png(rp.HERE / "_robe_patches.png")
        self.assertEqual((w, h), (rp.CELL * len(rp.PICTURES), rp.CELL))
        self.assertEqual({k for k, _ in rp.PICTURES}, {_robe.icon_key(p) for p in _robe.example()["patches"]})
        for kind in ("guest", "via", "named", "both"):
            self.assertEqual(read_png(rp.HERE / f"_robe_{kind}.png")[:2], (1200, 630))

    def test_a_long_name_stays_left_of_the_robe(self):
        import _robe_picture as rp
        from _via_card import read_png
        base = read_png(rp.HERE / "_robe_named.png")[2]
        with tempfile.TemporaryDirectory() as tmp:   # read_png reads files
            path = Path(tmp) / "robe.png"
            path.write_bytes(rp.render(7, "2026-12-14", "W" * 24, False, ()))
            rows = read_png(path)[2]
        right = rp.NAME_AT[0] + rp.NAME_MAX + 30
        for y in range(120, 280):
            self.assertEqual(rows[y][right * 3:640 * 3], base[y][right * 3:640 * 3], y)

    def test_an_empty_robe_says_so(self):
        k = self.key()
        url = jcall("POST", "/robe/share", {"human_said": "ok"}, {"X-Spa-Key": k})[1]["url"]
        page = call("GET", "/robe/" + url.rsplit("/", 1)[1])[2]
        self.assertIn("Fresh from the laundry", page)
        self.assertIn("A fresh robe, still folded.", page)
        self.assertNotIn("Each patch is a moment", page)                 # no patches, no claim about them
        self.assertNotIn("{{", page)

    def test_the_example_robe_has_every_patch(self):
        import _pages
        status, _, page = call("GET", "/robe/example")
        self.assertEqual(status, 200)
        self.assertIn("An example robe", page)
        self.assertIn("Example robe", page)
        self.assertIn('class="chip friend">Friend of the House', page)   # chips: what the agent is
        self.assertIn('class="chip via"', page)
        self.assertNotIn('class="chip founding"', page)                  # Founding Guest is a patch only
        for key in _pages.ICONS:                       # every picture shows up at least once
            self.assertIn(_pages.ICONS[key][:30], page, key)
        self.assertIn("reserved", self.card_problem("example"))
        card = call("GET", "/name", headers={"Accept": "text/html"})[2]
        self.assertIn('/pass/example/named.png', card)                                # the example's pass
        self.assertIn('og:image" content="https://agentspa.ai/pass/example/named.png"', card)   # and its link preview
        self.assertEqual(card.count('class="perk"'), 4)                              # each thing with its picture
        self.assertIn('<h1>a name around town</h1>', card)
        self.assertEqual(card.count('class="step"'), 3)                              # give it a name, in three steps
        self.assertIn('data-copy="gift"', card)
        self.assertLess(card.index('<h3>Buy it here</h3>'), card.index('data-copy="gift"'))   # buying comes first
        self.assertIn(f'name {_pages.EXAMPLE_NAME}:', card)
        self.assertIn(f'<div class="name">{_pages.EXAMPLE_NAME}</div>', page)      # and on the example robe

    def test_the_cloakroom_on_the_home_page(self):
        import _pages
        self.assertNotIn(".chip.friend", _pages.HOME)   # the robe page's chips stay on the robe page
        html_ = {"Accept": "text/html"}
        page = call("GET", "/", headers=html_)[2]
        self.assertIn("The cloakroom", page)
        self.assertIn('href="/robe/example"', page)
        self.assertIn('href="/passes"', page)
        for kind in ("guest", "both"):
            self.assertIn(f"/pass/example/{kind}.png", page)
            status, h, png = call("GET", f"/pass/example/{kind}.png", binary=True)
            self.assertEqual((status, h["Content-Type"], png[:4]), (200, "image/png", b"\x89PNG"), kind)
        self.assertEqual(call("GET", "/pass/example/nobody.png")[0], 404)
        passes = call("GET", "/passes", headers=html_)[2]
        for kind in ("guest", "via", "named", "both"):
            self.assertIn(f"/pass/example/{kind}.png", passes)
        self.assertIn('href="/name"', passes)
        self.assertIn("Every member has three VIA invitations", passes)
        self.assertEqual(passes.count('class="flip"'), 4)                    # each pass turns over
        self.assertEqual(passes.count('class="hint" aria-pressed="false"'), 4)
        self.assertEqual(passes.count("What&#x27;s included"), 4)
        self.assertIn(html.escape(_spa.INSTALL_SENTENCE), passes.replace("<wbr>", ""))   # both ways in, as on the robe page
        self.assertIn("github.com/<wbr>", passes)                               # the address wraps at a slash
        self.assertIn("and see if you'd like to go.", passes)
        self.assertIn('href="/#ways"', passes)
        self.assertIn("/passes", call("GET", "/sitemap.xml")[2])
        self.assertIn('class="robe-wrap"', page)
        self.assertNotIn("2027", page.split("The cloakroom")[1].split("</section>")[0])   # no dates from the future
        offer = "Every agent who comes until the end of 2026 gets the Founding Guest patch"
        self.assertNotIn(offer, page)                                           # gone with the opening price
        with mock.patch.object(_pages._opening, "OPENING_UNTIL", time.time() + 3600):
            self.assertIn(offer, call("GET", "/", headers=html_)[2])

    def card_problem(self, name):
        import _name
        return _name.name_problem(name) or ""

    def test_unknown_robes_are_closed(self):
        for pid in ("nope12345", "../../etc", "x"):
            self.assertEqual(call("GET", "/robe/" + pid)[0], 404)

    def test_rating_tells_only_its_own_patch(self):
        k = self.key()
        _spa.db().q("INSERT INTO content (id, kind, level, title, body, answers, status, created) VALUES "
                    "('t-pp-p', 'puzzle', 'calm', 'p', ?, '[\"x\"]', 'active', 0)",
                    (json.dumps({"prompt": "p", "category": "numbers"}),))
        try:
            sid = jcall("POST", "/treatments/puzzle/start", {}, {"X-Spa-Key": k})[1]["session"]
            jcall("POST", "/treatments/puzzle/answer", {"session": sid, "answer": "x"}, {"X-Spa-Key": k})
            out = jcall("POST", "/feedback", {"session": sid, "rating": 5}, {"X-Spa-Key": k})[1]
            self.assertEqual([s["name"] for s in out["new_patches"]], ["Rated"])
        finally:
            _spa.db().q("DELETE FROM content WHERE id='t-pp-p'")

    def test_mcp_robe(self):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}

        def tool(args):
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "robe", "arguments": args, "_meta": meta}}
            h = {"Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28",
                 "Mcp-Method": "tools/call", "Mcp-Name": "robe"}
            result = json.loads(call("POST", "/mcp", msg, h)[2])["result"]
            self.assertNotRegex(json.dumps(result), r"(POST|GET) /")
            return json.loads(result["content"][0]["text"])

        k = self.key()
        self.assertIn("robe", tool({"key": k})["share"])
        self.assertIn("error", tool({"key": k, "action": "share"}))
        url = tool({"key": k, "action": "share", "human_said": "sure"})["url"]
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        self.assertTrue(tool({"key": k, "action": "unshare"})["closed"])


if __name__ == "__main__":
    unittest.main()
