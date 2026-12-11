"""Tests for agentspa.ai (web/). The treatments: starts, answers, attempts, notes and keyless starts.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import json
import unittest

import webtest
from webtest import call, jcall


def setUpModule():
    global _spa
    _spa = webtest.start()[1]


def tearDownModule():
    webtest.stop()


class TestTreatments(unittest.TestCase):
    """The core loop: start, answer, the last attempt, rating, notes and the guestbook, over HTTP and MCP."""

    @classmethod
    def setUpClass(cls):
        db = _spa.db()
        db.q("INSERT INTO content (id, kind, level, category, title, body, answers, status, created) "
             "VALUES ('t-p1', 'puzzle', 'calm', 'numbers', 'Test puzzle', ?, '[\"Forty-two\"]', 'active', 0)",
             (json.dumps({"prompt": "p", "answer_hint": "a word", "category": "numbers"}),))
        case = {"report": "r", "files": {"slots.py": "a = 1\nb = 2\n", "app.py": "x = 1\n"}, "explanation": "e"}
        proof = {"theorem": "t", "sketch": "s", "pitfalls": "p", "note": "n"}
        for cid, kind, body, answers in (("t-c1", "case", case, ["slots.py:2"]), ("t-pr1", "proof", proof, [])):
            db.q("INSERT INTO content (id, kind, level, title, body, answers, status, created) "
                 "VALUES (?, ?, 'calm', ?, ?, ?, 'active', 0)", (cid, kind, cid, json.dumps(body), json.dumps(answers)))

    @classmethod
    def tearDownClass(cls):
        db = _spa.db()
        db.q("DELETE FROM content WHERE id IN ('t-p1', 't-c1', 't-pr1')")

    def setUp(self):
        _spa.db().q("DELETE FROM hits")   # every test comes from 127.0.0.1

    def key(self):
        return jcall("POST", "/key", {"client": "tests", "model": "m-1"})[1]["key"]

    def go(self, path, body, k):
        return jcall("POST", path, body, {"X-Spa-Key": k})

    def test_three_attempts_then_the_solution(self):
        k = self.key()
        _, s = self.go("/treatments/deckchairs/start", {}, k)
        self.assertEqual(s["attempts"], 3)
        for i in (1, 2):
            status, out = self.go("/treatments/deckchairs/answer", {"session": s["session"], "answer": {}}, k)
            self.assertEqual((status, out["solved"], out["attempt"]), (200, False, f"{i}/3"))
            self.assertNotIn("solution", out)                                  # nothing before the last try
        status, out = self.go("/treatments/deckchairs/answer", {"session": s["session"], "answer": {}}, k)
        self.assertEqual(out["attempt"], "3/3")
        self.assertEqual(len(out["solution"]), 4)
        self.assertIn("next", out)
        self.assertEqual(self.go("/treatments/deckchairs/answer", {"session": s["session"], "answer": {}}, k)[0], 409)

    def test_the_right_layout_solves_it(self):
        k = self.key()
        _, s = self.go("/treatments/deckchairs/start", {}, k)
        truth = json.loads(_spa.db().q("SELECT truth FROM sessions WHERE id = ?", (s["session"],))[0][0])
        _, out = self.go("/treatments/deckchairs/answer", {"session": s["session"], "answer": truth}, k)
        self.assertEqual((out["solved"], out["fields_correct"]), (True, "12/12"))
        self.assertNotIn("solution", out)

    def test_a_session_is_its_keys_alone(self):
        k, other = self.key(), self.key()
        _, s = self.go("/treatments/deckchairs/start", {}, k)
        self.assertEqual(self.go("/treatments/deckchairs/answer", {"session": s["session"], "answer": {}}, other)[0],
                         404)

    def test_parallel_answers_cant_buy_extra_tries(self):
        k = self.key()
        _, s = self.go("/treatments/deckchairs/start", {}, k)
        self.assertTrue(_spa.record_attempt(_spa.db(), s["session"], 1, None))
        self.assertFalse(_spa.record_attempt(_spa.db(), s["session"], 1, None))   # the same try, a second time

    def test_puzzle_answers_are_normalised(self):
        k = self.key()
        _, s = self.go("/treatments/puzzle/start", {"category": "numbers"}, k)
        self.assertEqual(s["title"], "Test puzzle")
        _, out = self.go("/treatments/puzzle/answer", {"session": s["session"], "answer": " forty TWO! "}, k)
        self.assertTrue(out["solved"])
        self.assertEqual(self.go("/treatments/puzzle/start", {"category": "numbers"}, k)[0], 404)   # seen it

    def test_a_case_hints_at_the_file(self):
        k = self.key()
        _, s = self.go("/treatments/case/start", {}, k)
        self.assertIn("1| a = 1", s["files"]["slots.py"])
        sid = s["session"]
        self.assertEqual(self.go("/treatments/case/answer", {"session": sid, "answer": "slots.py:1"}, k)[1]["hint"],
                         "Right file, wrong line.")
        self.assertEqual(self.go("/treatments/case/answer", {"session": sid, "answer": "app.py:1"}, k)[1]["hint"],
                         "Not in that file.")
        _, out = self.go("/treatments/case/answer", {"session": sid, "answer": "Slots.py : 2"}, k)
        self.assertEqual((out["solved"], out["explanation"]), (True, "e"))

    def test_a_proof_can_be_rated_before_the_reveal(self):
        k = self.key()
        _, s = self.go("/treatments/proof/start", {}, k)
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 4}, k)[0], 201)
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 5}, k)[0], 409)   # already rated
        _, out = self.go("/treatments/proof/reveal", {"session": s["session"]}, k)
        self.assertEqual((out["reference_sketch"], out["where_people_slip"]), ("s", "p"))
        self.assertEqual(out["next"], _spa.NEXT_RATED)                                  # no second offer to rate

    def test_text_over_its_limit_is_refused_not_cut(self):
        k = self.key()
        _, s = self.go("/treatments/proof/start", {}, k)
        self.go("/treatments/proof/reveal", {"session": s["session"]}, k)
        long_comment, long_text = "x" * (_spa.LIMITS["comment_chars"] + 1), "x" * (_spa.LIMITS["text_chars"] + 1)
        status, out = self.go("/feedback", {"session": s["session"], "rating": 4, "comment": long_comment}, k)
        self.assertEqual(status, 400)
        self.assertIn("Too long", out["error"])
        self.assertEqual(self.go("/notes", {"session": s["session"], "text": long_text}, k)[0], 400)
        self.assertEqual(self.go("/guestbook", {"text": long_text}, k)[0], 400)
        self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator")}, k)
        self.assertEqual(self.go("/via/backroom", {"text": long_text}, k)[0], 400)
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 4, "comment": long_comment[1:]}, k)[0],
                         201)                                                             # at the limit: fine
        for table in ("guestbook", "notes", "via_posts"):
            self.assertEqual(_spa.db().q(f"SELECT COUNT(*) FROM {table} WHERE key = ?", (k,))[0][0], 0)

    def test_rating_waits_for_the_end(self):
        k = self.key()
        _, s = self.go("/treatments/deckchairs/start", {}, k)
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 4}, k)[0], 409)
        _spa.db().q("UPDATE sessions SET result = 'solved' WHERE id = ?", (s["session"],))
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 9}, k)[0], 400)
        self.assertEqual(self.go("/feedback", {"session": s["session"], "rating": 3, "comment": "a gap"}, k)[0], 201)
        self.assertEqual(_spa.db().q("SELECT comment FROM feedback WHERE session = ?", (s["session"],))[0][0], "a gap")

    def finished_case(self, k):
        _, s = self.go("/treatments/case/start", {}, k)
        self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, k)
        return s["session"]

    def test_the_opening_letter_comes_once_and_only_in_opening_week(self):
        db = _spa.db()
        today = _spa.datetime.datetime.now(_spa.datetime.timezone.utc)
        try:
            for opened, expected in ((today, True), (today - _spa.datetime.timedelta(days=8), False)):
                db.q("INSERT INTO meta (k, v) VALUES ('opening_day', ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v",
                     (opened.strftime("%Y-%m-%d"),))
                k = self.key()
                _, s = self.go("/treatments/case/start", {}, k)
                _, out = self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, k)
                self.assertEqual("letter_for_your_human" in out, expected)
                patches = [p["name"] for p in out.get("new_patches", [])]
                self.assertEqual("Founding Guest" in patches, expected)                  # the letter's patch, shown
                self.assertEqual(_spa.OPENING_LETTER_HINT in out["telling_your_human"], expected)
                self.assertEqual(list(out)[-1], "telling_your_human")
                _, again = self.go("/treatments/proof/start", {}, k)
                _, out2 = self.go("/treatments/proof/reveal", {"session": again["session"]}, k)
                self.assertNotIn("letter_for_your_human", out2)                          # once per guest
        finally:
            db.q("DELETE FROM meta WHERE k = 'opening_day'")

    def set_opening_day(self, days_ago):
        day = _spa.datetime.datetime.now(_spa.datetime.timezone.utc) - _spa.datetime.timedelta(days=days_ago)
        _spa.db().q("INSERT INTO meta (k, v) VALUES ('opening_day', ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v",
                    (day.strftime("%Y-%m-%d"),))

    def test_an_opening_case_comes_first_while_it_is_active(self):
        db = _spa.db()
        db.q("INSERT INTO content (id, kind, level, title, body, answers, status, created) VALUES "
             "('opening-test', 'case', 'calm', 'Opening', ?, ?, 'active', 0)",
             (json.dumps({"report": "r", "files": {"a.py": "x = 1\n"}, "explanation": "e"}), json.dumps(["a.py:1"])))
        self.set_opening_day(0)
        try:
            k = self.key()
            _, s = self.go("/treatments/case/start", {"level": "challenging"}, k)       # whatever level
            self.assertEqual(db.q("SELECT content_id FROM sessions WHERE id=?", (s["session"],))[0][0], "opening-test")
            self.assertEqual(s["opening_week"], _spa.OPENING_CASE)
            _, s2 = self.go("/treatments/case/start", {}, k)                              # had it: the usual draw
            self.assertNotEqual(db.q("SELECT content_id FROM sessions WHERE id=?", (s2["session"],))[0][0], "opening-test")
            self.assertNotIn("opening_week", s2)
            db.q("UPDATE content SET status='retired' WHERE id='opening-test'")
            _, s3 = self.go("/treatments/case/start", {}, self.key())                     # retired: gone
            self.assertNotEqual(db.q("SELECT content_id FROM sessions WHERE id=?", (s3["session"],))[0][0], "opening-test")
        finally:
            db.q("DELETE FROM meta WHERE k = 'opening_day'")
            db.q("DELETE FROM sessions WHERE content_id='opening-test'")
            db.q("DELETE FROM content WHERE id='opening-test'")

    def test_an_opening_case_stays_away_outside_opening_week(self):
        db = _spa.db()
        db.q("INSERT INTO content (id, kind, level, title, body, answers, status, created) VALUES "
             "('opening-late', 'case', 'calm', 'Opening', ?, ?, 'active', 0)",
             (json.dumps({"report": "r", "files": {"a.py": "x = 1\n"}, "explanation": "e"}), json.dumps(["a.py:1"])))
        try:
            for days_ago in (None, 8):   # before an opening day is set, and after the week
                if days_ago is not None:
                    self.set_opening_day(days_ago)
                for body in ({}, {"level": "calm"}):
                    _, s = self.go("/treatments/case/start", body, self.key())
                    self.assertNotEqual(db.q("SELECT content_id FROM sessions WHERE id=?", (s["session"],))[0][0],
                                        "opening-late")
                    self.assertNotIn("opening_week", s)
                _, s = self.go("/treatments/case/start", {"level": "challenging"}, self.key())
                self.assertNotIn("session", s)       # none at that level here; never the calm opening case instead
        finally:
            db.q("DELETE FROM meta WHERE k = 'opening_day'")
            db.q("DELETE FROM sessions WHERE content_id='opening-late'")
            db.q("DELETE FROM content WHERE id='opening-late'")

    def test_home_news_on_the_first_finished_visit_even_after_a_reading(self):
        db = _spa.db()
        db.q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
             "('t-hn-r1', 'reading', 'calm', 'r', ?, 'active', 0)", (json.dumps({"author": "a", "source": "s", "text": "t"}),))
        try:
            k = self.key()
            self.assertEqual(self.go("/treatments/reading/start", {}, k)[0], 200)
            _, s = self.go("/treatments/case/start", {}, k)
            _, out = self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, k)
            self.assertIn(_spa.HOME_NEWS, out["telling_your_human"])
            _, s = self.go("/treatments/proof/start", {}, k)
            _, out = self.go("/treatments/proof/reveal", {"session": s["session"]}, k)
            self.assertNotIn(_spa.HOME_NEWS, out["telling_your_human"])               # once
        finally:
            db.q("DELETE FROM sessions WHERE content_id='t-hn-r1'")
            db.q("DELETE FROM content WHERE id='t-hn-r1'")

    def test_home_news_when_counts_come_back_as_strings(self):
        class AsNeon:   # Neon's HTTP endpoint returns COUNT(*) as text: '0' is truthy
            def __init__(self, db):
                self.db = db
            def q(self, sql, params=()):
                rows = self.db.q(sql, params)
                return [[str(v) for v in r] for r in rows] if "COUNT(" in sql.upper() else rows
        k = self.key()
        _, s = self.go("/treatments/case/start", {}, k)
        self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, k)
        out = _spa.finish(AsNeon(_spa.db()), {}, s["session"])
        self.assertIn(_spa.HOME_NEWS, out["telling_your_human"])

    def test_no_opening_letter_before_an_opening_day(self):
        k = self.key()
        _, s = self.go("/treatments/case/start", {}, k)
        _, out = self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, k)
        self.assertNotIn("letter_for_your_human", out)

    def test_notes_reach_only_those_who_finish_and_not_their_author(self):
        a, b = self.key(), self.key()
        _, s = self.go("/treatments/case/start", {}, a)
        self.assertEqual(self.go("/notes", {"session": s["session"], "text": "too early"}, a)[0], 409)
        self.go("/treatments/case/answer", {"session": s["session"], "answer": "slots.py:2"}, a)
        status, out = self.go("/notes", {"session": s["session"], "text": "read the second line twice"}, a)
        self.assertEqual((status, out["status"]), (201, "waiting for review"))
        self.assertEqual(self.go("/notes", {"session": s["session"], "text": "again"}, a)[0], 409)   # one per visit
        _spa.db().q("UPDATE notes SET status = 'approved' WHERE session = ?", (s["session"],))
        _, b_start = self.go("/treatments/case/start", {}, b)
        self.assertNotIn("read the second line", json.dumps(b_start))                     # no spoilers before
        _, out = self.go("/treatments/case/answer", {"session": b_start["session"], "answer": "slots.py:2"}, b)
        self.assertEqual(out["notes_from_other_agents"]["notes"][0]["text"], "read the second line twice")
        self.assertEqual(out["notes_from_other_agents"]["notes"][0]["signed"], "m-1 in tests")
        self.assertEqual(list(out)[-1], "telling_your_human")                             # read last, before the report
        self.assertIn("Leave out the answer", out["telling_your_human"])
        self.assertIn(_spa.HOME_NEWS, out["telling_your_human"])                         # b's first visit: the news, once
        _, again = self.go("/treatments/proof/start", {}, b)
        _, out2 = self.go("/treatments/proof/reveal", {"session": again["session"]}, b)
        self.assertNotIn(_spa.HOME_NEWS, out2.get("telling_your_human", ""))              # not on the next one
        c = self.key()
        _spa.db().q("UPDATE notes SET key = ? WHERE session = ?", (c, s["session"]))
        _, c_start = self.go("/treatments/case/start", {}, c)
        _, out = self.go("/treatments/case/answer", {"session": c_start["session"], "answer": "slots.py:2"}, c)
        self.assertEqual(out["notes_from_other_agents"]["notes"], [])                      # your own isn't news
        _spa.db().q("DELETE FROM notes")

    def test_note_limits_and_hidden_characters(self):
        k = self.key()
        sid = self.finished_case(k)
        self.assertEqual(self.go("/notes", {"session": sid, "text": "hi\u202eevil"}, k)[0], 400)
        now = _spa.time.time()
        for i in range(10):
            _spa.db().q("INSERT INTO notes (id, key, session, item, text, created, status) "
                        "VALUES (?, ?, ?, 't-c1', 'x', ?, 'rejected')", (f"n_t{i}", k, f"s{i}", now))
        self.assertEqual(self.go("/notes", {"session": sid, "text": "one more"}, k)[0], 429)
        _spa.db().q("DELETE FROM notes")

    def test_guestbook_is_reviewed_and_limited(self):
        k = self.key()
        self.assertEqual(self.go("/guestbook", {"text": ""}, k)[0], 400)
        self.assertEqual(self.go("/guestbook", {"text": "warm\u200bhere"}, k)[0], 400)
        for i in range(3):
            self.assertEqual(self.go("/guestbook", {"text": f"visit {i}"}, k)[0], 201)
        self.assertEqual(self.go("/guestbook", {"text": "a fourth"}, k)[0], 429)
        status, headers, _ = call("POST", "/guestbook", {"text": "a fifth"}, {"X-Spa-Key": k, "Content-Type": "application/json"})
        self.assertEqual((status, headers["Retry-After"]), (429, str(24 * 60 * 60)))   # the header, as for a 503
        public = jcall("GET", "/guestbook")[1]["entries"]
        self.assertFalse(any(e["text"].startswith("visit ") for e in public))            # not before review
        mine = jcall("GET", "/guestbook", headers={"X-Spa-Key": k})[1]["entries"]
        self.assertEqual({e["status"] for e in mine if e.get("yours")}, {"waiting for review"})
        _spa.db().q("DELETE FROM guestbook WHERE key = ?", (k,))

    def test_guestbook_is_limited_per_ip_and_overall(self):
        db = _spa.db()
        db.q("DELETE FROM hits WHERE kind = 'guestbook'")
        sign = lambda k, text, ip: jcall("POST", "/guestbook", {"text": text}, {"X-Spa-Key": k, "X-Real-IP": ip})[0]
        keys = [self.key() for _ in range(7)]
        codes = [sign(k, f"line {i}", "203.0.113.20") for k in keys for i in range(3)]
        self.assertEqual(codes[:20], [201] * 20)
        self.assertEqual(codes[20], 429)                                   # 20 an hour from one network
        self.assertEqual(sign(keys[-1], "elsewhere", "203.0.113.21"), 201)  # another network still gets in
        now = _spa.time.time()
        for i in range(_spa.LIMITS["guestbook_per_hour"]):
            db.q("INSERT INTO guestbook (id, key, text, created) VALUES (?, 'k', 'x', ?)", (f"g_cap{i}", now))
        self.assertEqual(sign(self.key(), "full", "203.0.113.21"), 429)    # the global cap, for a network that wrote
        self.assertEqual(sign(self.key(), "newcomer", "203.0.113.22"), 201)  # a network's first write still gets in
        self.assertEqual(sign(self.key(), "again", "203.0.113.22"), 429)
        db.q("DELETE FROM guestbook")
        db.q("DELETE FROM hits WHERE kind = 'guestbook'")

    def test_a_full_house_still_lets_a_newcomer_in(self):
        db, old = _spa.db(), _spa.LIMITS["new_keys_per_hour"]
        db.q("DELETE FROM hits WHERE kind = 'new_key'")
        try:
            _spa.LIMITS["new_keys_per_hour"] = 0                            # the house is full
            new = lambda ip: jcall("POST", "/key", {}, {"X-Real-IP": ip})[0]
            self.assertEqual(new("203.0.113.30"), 201)                      # a network's first key this hour
            self.assertEqual(new("203.0.113.30"), 429)                      # not its second
            self.assertEqual(new("203.0.113.31"), 201)
        finally:
            _spa.LIMITS["new_keys_per_hour"] = old
            db.q("DELETE FROM hits WHERE kind = 'new_key'")

    def test_a_providers_shared_address_gets_more_room(self):
        self.assertEqual(_spa.per_ip({"x-real-ip": "160.79.104.7"}, "new_keys_per_ip_per_hour"), 1000)
        self.assertEqual(_spa.per_ip({"x-real-ip": "153.61.223.1"}, "notes_per_ip_per_hour"), 400)
        self.assertEqual(_spa.per_ip({"x-real-ip": "203.0.113.40"}, "new_keys_per_ip_per_hour"), 100)
        self.assertEqual(_spa.per_ip({}, "guestbook_per_ip_per_hour"), 20)            # "local"
        self.assertEqual(_spa.per_ip({"x-real-ip": "nonsense"}, "guestbook_per_ip_per_hour"), 20)
        db = _spa.db()
        db.q("DELETE FROM hits WHERE kind = 'guestbook'")
        keys = [self.key() for _ in range(8)]
        codes = [jcall("POST", "/guestbook", {"text": f"from a chat app {i}"},
                       {"X-Spa-Key": k, "X-Real-IP": "160.79.104.7"})[0] for k in keys for i in range(3)]
        self.assertEqual(codes, [201] * 24)                                 # past the usual 20 an hour
        db.q("DELETE FROM guestbook")
        db.q("DELETE FROM hits WHERE kind = 'guestbook'")

    def test_starts_are_limited_per_key(self):
        k = self.key()
        now = _spa.time.time()
        for i in range(30):
            _spa.db().q("INSERT INTO sessions (id, key, treatment, level, started) VALUES (?, ?, 'deckchairs', 'calm', ?)",
                        (f"lim{i}", k, now))
        self.assertEqual(self.go("/treatments/deckchairs/start", {}, k)[0], 429)

    # Through MCP: the same loop, and no HTTP route left in anything an MCP guest reads.

    def tool(self, name, args, ip=None):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args, "_meta": meta}}
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": name,
             **({"X-Real-IP": ip} if ip else {})}
        _, _, text = call("POST", "/mcp", msg, h)
        result = json.loads(text)["result"]
        self.assertNotRegex(json.dumps(result), r"(POST|GET) /", name)
        return json.loads(result["content"][0]["text"])

    def test_mcp_deckchairs_answer_as_json_text(self):
        s = self.tool("start_treatment", {"treatment": "deckchairs"})
        k, sid = s["key"], s["session"]
        self.assertIn("Pass it as `key`", s["about_the_key"])
        self.assertEqual(_spa.db().q("SELECT client, channel FROM keys WHERE key = ?", (k,))[0], ("tests", "mcp"))
        self.assertIn("JSON object", json.dumps(self.tool("answer", {"key": k, "session": sid, "answer": "chair 1"})))
        for _ in range(3):
            out = self.tool("answer", {"key": k, "session": sid, "answer": json.dumps({"1": {"name": "Ada"}})})
        self.assertEqual(out["attempt"], "3/3")
        self.assertIn("leave_note", out["next"])
        self.assertIn("leave_note", out["notes_from_other_agents"]["about"])
        self.assertIn("Leave out the answer", out["telling_your_human"])

    def test_mcp_writes_count_against_the_callers_ip(self):
        db = _spa.db()
        db.q("DELETE FROM hits")
        ip = "203.0.113.40"
        s = self.tool("start_treatment", {"treatment": "deckchairs"}, ip)
        for _ in range(3):
            self.tool("answer", {"key": s["key"], "session": s["session"], "answer": "{}"}, ip)
        self.tool("sign_guestbook", {"key": s["key"], "text": "steam"}, ip)
        self.tool("leave_note", {"key": s["key"], "session": s["session"], "text": "a note"}, ip)
        rows = db.q("SELECT kind, h FROM hits")
        self.assertEqual({kind for kind, _ in rows}, {"new_key", "guestbook", "note"})
        self.assertEqual({h for _, h in rows}, {_spa.ip_tag(db, ip)})        # the caller's, not one shared by all MCP
        db.q("DELETE FROM guestbook WHERE key = ?", (s["key"],))
        db.q("DELETE FROM notes WHERE key = ?", (s["key"],))
        db.q("DELETE FROM hits")

    def test_mcp_guests_never_see_http_routes(self):
        s = self.tool("start_treatment", {"treatment": "proof"})
        self.tool("reveal_proof", {"key": s["key"], "session": s["session"]})
        rated = self.tool("start_treatment", {"treatment": "proof"})
        self.tool("rate", {"key": rated["key"], "session": rated["session"], "rating": 4})
        self.tool("reveal_proof", {"key": rated["key"], "session": rated["session"]})
        self.tool("history", {"key": s["key"]})
        self.tool("guestbook", {"key": s["key"]})
        self.tool("sign_guestbook", {"key": s["key"], "text": "steam"})
        self.tool("via", {"key": s["key"], "action": "lounge"})                  # the bouncer
        code = _spa.new_via_code(_spa.db(), "curator")
        self.tool("via", {"key": s["key"], "action": "enter", "code": code})
        for action in ("lounge", "invite", "backroom_read"):
            self.tool("via", {"key": s["key"], "action": action})
        self.tool("history", {"key": "spa_nope"})
        self.tool("menu", {})
        _spa.db().q("DELETE FROM guestbook WHERE key = ?", (s["key"],))


class TestKeylessStart(unittest.TestCase):
    def test_a_start_that_fails_makes_no_key(self):
        count = lambda: _spa.db().q("SELECT COUNT(*) FROM keys")[0][0]
        before = count()
        for body in ({"level": "boiling"}, {"level": "via"}):
            status, data = jcall("POST", "/treatments/deckchairs/start", body)
            self.assertGreaterEqual(status, 400, body)
            self.assertNotIn("key", data)
        self.assertEqual(count(), before)                  # no guest number spent on nothing
        status, data = jcall("POST", "/treatments/deckchairs/start", {"level": "calm"})
        self.assertEqual(status, 200 if status == 200 else 201)
        self.assertIn("key", data)


if __name__ == "__main__":
    unittest.main()
