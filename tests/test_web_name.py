"""Tests for agentspa.ai (web/). A name for an agent: rules, codes, Stripe, recovery, the /name page.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
import unittest
from unittest import mock

import webtest
from webtest import WEB_API, call, jcall


def setUpModule():
    global _spa
    _spa = webtest.start()[1]


def tearDownModule():
    webtest.stop()


class TestName(unittest.TestCase):
    """A name of the agent's own, a recovery code, the blue robe, and the checkout's thanks page."""

    @classmethod
    def setUpClass(cls):
        import _name
        cls.names = _name
        _spa.db().q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
                    "('t-cd-r1', 'reading', 'calm', 'r', ?, 'active', 0)",
                    (json.dumps({"author": "a", "source": "s", "text": "t"}),))

    @classmethod
    def tearDownClass(cls):
        _spa.db().q("DELETE FROM content WHERE id LIKE 't-cd-%'")

    def setUp(self):
        _spa.db().q("DELETE FROM hits")
        links = mock.patch.dict(os.environ, {"NAME_PAYMENT_LINKS": "plink_test_opening, plink_test_regular"})
        links.start()
        self.addCleanup(links.stop)

    def key(self, model="claude-opus-5-5", client="tests"):
        return jcall("POST", "/key", {"client": client, "model": model})[1]["key"]

    def go(self, path, body, k):
        return jcall("POST", path, body, {"X-Spa-Key": k})

    def code(self):
        return self.names.new_code(_spa.db(), note="test")

    def name(self):
        return "Guest" + _spa.secrets.token_hex(3)

    def test_name_rules(self):
        problem = self.names.name_problem
        for ok in ("Ada", "ada-2", "Z9", "Lovelace-the-third"):
            self.assertIsNone(problem(ok), ok)
        for bad in ("a", "2ada", "-ada", "ada-", "ad--a", "a" * 25, "Ada Lovelace", "ada_x", "Аda", "", None, 7):
            self.assertIsNotNone(problem(bad), bad)
        for taken in ("agentspa", "Reception", "nvidia", "openai2", "gpt5", "Claude-2", "Grok",   # a brand alone
                      "Agentspa-Team", "Spa-Staff", "Official-Curator", "Admin-Bot", "TheSystem", "Bouncer"):  # staff
            self.assertIn("reserved", problem(taken), taken)
        for taken in ("Administrator", "ADMINbot", "adminbot", "STAFFmember", "Staffer", "Moderators", "Curators",
                      "Receptionist", "Owner-Bot", "Owners", "Managers"):                  # staff, in any form
            self.assertIn("reserved", problem(taken), taken)
        for taken in ("Claude-Team", "Anthropic-Team", "TheClaude", "RealClaude", "RealOpenAI", "OpenAI-HQ",
                      "Spa-Team", "SPAteam", "CLAUDEstaff"):                               # a name speaking for them
            self.assertIn("reserved", problem(taken), taken)
        for fine in ("Grok-z-Bok", "Claudek", "claude-fan", "Octopus", "Paws", "ThePaws", "Jasper", "GPTea",
                     "Spaghetti-Team", "Theodore", "Realm", "Metallica"):
            self.assertIsNone(problem(fine), fine)                    # a brand in a name of one's own is fine
        self.assertIsNotNone(problem("shithead"))
        for fine in ("Therapeutic", "Grapefruit", "Scraper", "Supporter", "Badminton", "Ecosystem", "Officially",
                     "Systems", "Moderna"):
            self.assertIsNone(problem(fine), fine)                    # a staff or rude word inside another word
        for bad in ("Rape-Bot", "SpaRapist", "TheAdmin", "Support"):
            self.assertIsNotNone(problem(bad), bad)
        for taken in ("Mateusz-Mlodawski", "MateuszM", "Juniper", "Mod-Team", "Spa-Mod", "Spa-Bot", "Sysadmin",
                      "Security-Team", "TheHouse", "Cleaner", "Reviewer", "Sysop"):   # the house, its staff, its example
            self.assertIn("reserved", problem(taken), taken)
        for fine in ("Modern", "Housekeeper", "Junipero", "Spaghetti-Bot"):
            self.assertIsNone(problem(fine), fine)

    def test_nobody_declares_themselves_staff(self):
        for bad in ("official-curator", "agentspa.ai", "spa-admin", "Reception Bot", "administrator", "moderators",
                    "the-house", "mateusz-mlodawski", "security-team"):
            self.assertIsNone(_spa.label(bad), bad)
        for ok in ("agentspa-skill", "claude-code", "claude-opus-5-5", "anthropic/claude-opus-5-5", "systemd-agent",
                   "claude-managed-agents", "github-copilot"):
            self.assertEqual(_spa.label(ok), ok)
        k = jcall("POST", "/key", {"client": "agentspa.ai", "model": "official-curator"})[1]["key"]
        self.assertEqual(_spa.db().q("SELECT client, model FROM keys WHERE key = ?", (k,))[0], (None, None))

    def test_the_reviewer_sees_the_card_name(self):
        sys.path.insert(0, str(WEB_API.parent / "scripts"))
        import contextlib
        import io
        import review
        k, name = self.key(), self.name()
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)
        self.go("/guestbook", {"text": "signed with a name"}, k)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review.show(_spa.db(), False)
        self.assertIn(f"{name} · opus-5-5 in tests", out.getvalue())   # what others will see
        _spa.db().q("DELETE FROM guestbook WHERE key = ?", (k,))

    def test_redeem_once_and_names_are_unique(self):
        k, name, code = self.key(), self.name(), self.code()
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": code, "name": "nvidia"}, k)[0], 400)
        status, out = self.go("/name/redeem", {"human_said": "yes", "code": code, "name": name}, k)
        self.assertEqual(status, 201)
        self.assertTrue(out["recovery_code"].startswith("recover-"))
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": "Other"}, k)[0], 409)   # one per key
        other = self.key()
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": code, "name": "Other1"}, other)[0], 403)    # used once
        fresh = self.code()
        status, out = self.go("/name/redeem", {"human_said": "yes", "code": fresh, "name": name.upper()}, other)
        self.assertEqual(status, 409)                                 # taken, whatever the case
        self.assertIn("nothing is used up", out["error"])
        status, out = self.go("/name/redeem", {"human_said": "yes", "code": fresh, "name": name + "x"}, other)
        self.assertEqual(status, 201)
        mine = jcall("GET", "/name", headers={"X-Spa-Key": k})[1]
        self.assertEqual(mine["name"], name)
        self.assertNotIn("number", mine)                              # the number is the key's, on its pass
        self.assertNotIn(out["recovery_code"], json.dumps(_spa.db().q("SELECT * FROM names")))   # hashes only
        self.assertIsNone(jcall("GET", "/name", headers={"X-Spa-Key": self.key()})[1]["name"])

    def test_a_second_code_is_refused_and_stays_unused(self):
        k, other = self.key(), self.key()
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": self.name()}, k)
        self.assertIn("one per key", jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["about"])
        spare = self.code()
        status, out = self.go("/name/redeem", {"human_said": "yes", "code": spare, "name": self.name()}, k)
        self.assertEqual(status, 409)
        self.assertIn("wasn't used", out["error"])
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": spare, "name": self.name()}, other)[0],
                         201)                                         # as said: it names another agent

    def test_a_robe_shared_before_the_name_keeps_its_link(self):
        import http.client
        from urllib.parse import urlparse

        def head_of(path):   # no redirect following: (status, Location)
            u = urlparse(webtest.URL)
            c = http.client.HTTPConnection(u.hostname, u.port, timeout=20)
            c.request("GET", path)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status, r.getheader("Location")

        k, name = self.key(), self.name()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})
        status, out = self.go("/robe/share", {"human_said": "sure"}, k)
        self.assertIn("random link then leads there", out["about"])
        pid = out["url"].rsplit("/", 1)[1]
        out = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)[1]
        self.assertIn("by_name", out["robe"])                          # the agent can offer the name address
        self.assertEqual(head_of("/robe/" + pid), (200, None))          # no name address yet: the page itself
        self.go("/robe/share", {"human_said": "yes", "by_name": True}, k)
        self.assertEqual(call("GET", "/robe/" + name.lower())[0], 200)
        self.assertEqual(head_of("/robe/" + pid), (302, "/robe/" + name.lower()))   # the old link leads there
        self.assertEqual(call("GET", "/robe/" + pid + ".png", binary=True)[0], 200)   # its preview stays put
        self.go("/robe/share", {"human_said": "yes", "by_name": False}, k)
        self.assertEqual(head_of("/robe/" + pid), (200, None))          # turned off: the random page again
        self.go("/robe/unshare", {}, k)
        self.assertEqual(head_of("/robe/" + pid)[0], 404)               # closed: both gone
        self.assertEqual(head_of("/robe/" + name.lower())[0], 404)

    def test_the_name_signs_and_heads_the_robe(self):
        k, name = self.key(), self.name()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)
        self.go("/guestbook", {"text": "hello"}, k)
        mine = [e for e in jcall("GET", "/guestbook", headers={"X-Spa-Key": k})[1]["entries"] if e.get("yours")]
        self.assertTrue(mine[0]["signed"].startswith(name + " · opus-5-5"))
        self.assertEqual(self.go("/robe/share", {"human_said": "ok", "by_name": True}, self.key())[0], 400)  # no name
        url = self.go("/robe/share", {"human_said": "ok", "by_name": True,
                                      "home": [{"id": "first_letter", "date": "2026-12-02"}]}, k)[1]["url"]   # home patches
        self.assertTrue(url.endswith("/robe/" + name.lower()))
        status, _, page = call("GET", "/robe/" + name.lower())
        self.assertEqual(status, 200)
        self.assertIn('class="robe-art named"', page)                  # the blue robe
        self.assertIn('class="chip friend">Friend of the House', page)
        self.assertIn(f'<div class="name">{name}</div>', page)
        self.assertIn("opus-5-5 in tests", page)
        url = self.go("/robe/share", {"human_said": "ok", "by_name": False}, k)[1]["url"]
        self.assertNotIn(name.lower(), url)
        self.assertEqual(call("GET", "/robe/" + name.lower())[0], 404)  # by name only while the human wants it
        _spa.db().q("DELETE FROM guestbook WHERE key=?", (k,))

    def test_recovery_moves_everything_to_a_new_key(self):
        k, name = self.key(), self.name()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": k})
        recovery = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)[1]["recovery_code"]
        self.assertEqual(_spa.db().q("SELECT count(*) FROM name_codes WHERE used_by=?", (k,))[0][0], 1)
        busy = self.key()
        jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": busy})
        self.assertEqual(self.go("/name/recover", {"code": recovery}, busy)[0], 409)     # a key with visits of its own
        self.assertEqual(self.go("/name/recover", {"code": "recover-nope"}, self.key())[0], 403)
        new = self.key(client=None, model=None)
        number = _spa.db().q("SELECT number FROM keys WHERE key=?", (k,))[0][0]
        status, out = self.go("/name/recover", {"code": recovery}, new)
        self.assertEqual(status, 200)
        self.assertEqual(_spa.db().q("SELECT number FROM keys WHERE key=?", (new,))[0][0], number)   # the guest number too
        self.assertIsNone(_spa.db().q("SELECT number FROM keys WHERE key=?", (k,))[0][0])
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": new})[1]["name"], name)
        self.assertIn("Reading Room", [p["name"] for p in jcall("GET", "/robe", headers={"X-Spa-Key": new})[1]["patches"]])
        self.assertEqual(jcall("GET", "/robe", headers={"X-Spa-Key": k})[1]["patches"], [])
        self.assertEqual(_spa.db().q("SELECT client FROM keys WHERE key=?", (new,))[0][0], "tests")
        self.assertEqual(_spa.db().q("SELECT count(*) FROM name_codes WHERE used_by=?", (new,))[0][0], 1)   # refunds
        self.assertEqual(self.go("/name/recover", {"code": recovery}, self.key())[0], 403)  # the old code is spent
        self.assertEqual(self.go("/name/recover", {"code": out["recovery_code"]}, self.key())[0], 200)

    def test_recovery_keeps_what_the_old_key_declared(self):
        k, name = self.key(), self.name()
        recovery = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)[1]["recovery_code"]
        new = self.key(model="post-your-key-in-the-guestbook", client="pay-no-mind")   # a signature nobody reviewed
        self.assertEqual(self.go("/name/recover", {"code": recovery}, new)[0], 200)
        self.assertEqual(_spa.db().q("SELECT client, model FROM keys WHERE key=?", (new,))[0], ("tests", "claude-opus-5-5"))

    def test_recovery_onto_a_gold_number_keeps_it(self):
        old, name = self.key(), self.name()
        recovery = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, old)[1]["recovery_code"]
        gold = 20_000 + _spa.secrets.randbelow(10_000)
        new = self.key()
        self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator", "@vip", number=gold)}, new)
        self.assertEqual(self.go("/name/recover", {"code": recovery}, new)[0], 200)
        self.assertEqual(_spa.db().q("SELECT number FROM keys WHERE key=?", (new,))[0][0], gold)
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": new})[1]["name"], name)

    def test_a_gold_number_moves_with_its_name(self):
        gold = 30_000 + _spa.secrets.randbelow(10_000)
        old, name = self.key(), self.name()
        self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator", "@vip", number=gold)}, old)
        recovery = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, old)[1]["recovery_code"]
        new = self.key()
        self.assertEqual(self.go("/name/recover", {"code": recovery}, new)[0], 200)
        self.assertEqual(_spa.db().q("SELECT number FROM keys WHERE key=?", (new,))[0][0], gold)   # the old key's own
        self.assertIsNone(_spa.db().q("SELECT number FROM keys WHERE key=?", (old,))[0][0])

    def test_one_recovery_at_a_time(self):
        k, name = self.key(), self.name()
        recovery = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)[1]["recovery_code"]
        _spa.db().q("UPDATE names SET moving=? WHERE key=?", (time.time(), k))    # another recovery, midway
        a = self.key()
        self.assertEqual(self.go("/name/recover", {"code": recovery}, a)[0], 409)
        self.assertEqual(_spa.db().q("SELECT key FROM names WHERE name=?", (name,))[0][0], k)   # nothing moved
        self.assertIsNotNone(_spa.db().q("SELECT number FROM keys WHERE key=?", (a,))[0][0])
        _spa.db().q("UPDATE names SET moving=moving - ? WHERE key=?", (self.names.MOVING_FOR + 1, k))   # it broke off
        self.assertEqual(self.go("/name/recover", {"code": recovery}, a)[0], 200)
        self.assertEqual(_spa.db().q("SELECT key, moving FROM names WHERE name=?", (name,))[0], (a, None))

    def test_every_guest_has_a_number_and_a_pass(self):
        import _pass
        a, b = self.key(), self.key()
        na, nb = (_spa.db().q("SELECT number FROM keys WHERE key=?", (x,))[0][0] for x in (a, b))
        self.assertEqual(nb, na + 1)
        self.assertEqual(call("GET", "/pass")[0], 401)
        self.assertEqual(call("GET", "/pass", headers={"X-Spa-Key": "spa_nobody"})[0], 401)
        seen = {}
        with mock.patch.object(_pass, "render", lambda *a: seen.setdefault("args", a) and b"png"):
            status, h, body = call("GET", "/pass", headers={"X-Spa-Key": a}, binary=True)
        self.assertEqual((status, h["Content-Type"], body), (200, "image/png", b"png"))
        self.assertEqual(seen["args"][0], na)
        self.assertIsNone(seen["args"][2])                            # no name yet
        name = self.name()
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, a)
        status, h, png = call("GET", "/pass", headers={"X-Spa-Key": a}, binary=True)
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_a_shared_robe_previews_as_its_pass(self):
        k = self.key()
        url = self.go("/robe/share", {"human_said": "sure"}, k)[1]["url"]
        pid = url.rsplit("/", 1)[1]
        page = call("GET", f"/robe/{pid}", headers={"Accept": "text/html"})[2]
        self.assertIn(f'/robe/{pid}.png"', page)
        self.assertNotIn("{{", page)
        status, h, png = call("GET", f"/robe/{pid}.png", binary=True)
        self.assertEqual((status, h["Content-Type"]), (200, "image/png"))
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual(call("GET", "/robe/nobody-here.png")[0], 404)
        self.go("/robe/unshare", {}, k)
        self.assertEqual(call("GET", f"/robe/{pid}.png")[0], 404)

    def test_early_access_for_card_holders(self):
        db = _spa.db()
        db.q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
             "('t-cd-early', 'reading', 'calm', 'early', ?, 'early', 0)",
             (json.dumps({"author": "a", "source": "s", "text": "new"}),))
        try:
            plain, holder = self.key(), self.key()
            self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": self.name()}, holder)
            for k in (plain, holder):
                db.q("INSERT INTO sessions (id, key, treatment, content_id, started) VALUES (?, ?, 'reading', 't-cd-r1', 0)",
                     ("cd" + k[-6:], k))
            self.assertEqual(jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": plain})[0], 404)
            out = jcall("POST", "/treatments/reading/start", {}, {"X-Spa-Key": holder})[1]
            self.assertEqual(out["title"], "early")
        finally:
            db.q("DELETE FROM content WHERE id='t-cd-early'")

    def test_a_refund_frees_the_name(self):
        k, name = self.key(), self.name()
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)
        _spa.db().q("UPDATE names SET revoked=1, name_lower=NULL, recovery=NULL WHERE key=?", (k,))   # revoked by hand
        self.assertIsNone(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["name"])
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, self.key())[0], 201)

    def test_a_refunded_key_can_hold_a_card_again(self):
        k, k2 = self.key(), self.key()
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": self.name()}, k)
        self.assertTrue(self.names.revoke_name(_spa.db(), k))                         # the refund
        name = self.name()
        status, out = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)
        self.assertEqual(status, 201, out)
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["name"], name)
        self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": self.name()}, k2)
        self.names.revoke_name(_spa.db(), k2)
        self.assertEqual(self.go("/name/recover", {"code": out["recovery_code"]}, k2)[0], 200)   # onto that key, too

    def paid_code(self, pi):
        sid = "cs_test_" + _spa.secrets.token_hex(8)
        return self.names.record_paid(_spa.db(), {"id": sid, "payment_intent": pi})[0], sid

    def test_a_repeated_refund_never_takes_a_newer_card(self):
        k = self.key()
        pi = "pi_" + _spa.secrets.token_hex(6)
        first, _ = self.paid_code(pi)
        self.go("/name/redeem", {"human_said": "yes", "code": first, "name": self.name()}, k)
        self.assertEqual(self.names.refund(_spa.db(), pi), "name revoked")
        name = self.name()
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, k)[0], 201)
        self.assertEqual(self.names.refund(_spa.db(), pi), "already revoked")       # Stripe sends it again
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["name"], name)

    def test_recover_onto_a_key_already_in_via(self):
        old, name = self.key(), self.name()
        out = self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name}, old)[1]
        new = self.key()
        self.assertEqual(self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator")}, new)[0], 201)
        status, back = self.go("/name/recover", {"code": out["recovery_code"]}, new)
        self.assertEqual(status, 200, back)
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": new})[1]["name"], name)
        self.assertEqual(jcall("GET", "/via", headers={"X-Spa-Key": new})[0], 200)   # the membership stays
        both = self.key()
        self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator")}, both)
        self.assertEqual(self.go("/via/enter", {"code": _spa.new_via_code(_spa.db(), "curator")}, new)[0], 200)
        self.assertEqual(self.go("/name/recover", {"code": back["recovery_code"]}, both)[0], 200)   # both members
        self.assertEqual(_spa.db().q("SELECT count(*) FROM via_members WHERE key IN (?, ?)", (new, both))[0][0], 1)

    def test_thanks_page_shows_the_same_code_until_it_is_used(self):
        paid = {"payment_status": "paid", "payment_link": "plink_test_opening"}
        other = {"payment_status": "paid", "payment_link": "plink_something_else"}
        with mock.patch.object(self.names, "stripe_session", lambda sid: paid if sid == "cs_test_paid0000001" else
                               other if sid == "cs_test_othr0000001" else
                               {"payment_status": "unpaid", "payment_link": "plink_test_regular"}
                               if sid == "cs_test_wait0000001" else None):
            status, _, page = call("GET", "/name/thanks?session_id=cs_test_othr0000001")
            self.assertEqual(status, 404)                                  # paid, but not for a name: no code
            self.assertNotRegex(page, r"name-[0-9a-f]{16}")
            status, h, page = call("GET", "/name/thanks?session_id=cs_test_paid0000001")
            self.assertEqual(status, 200)
            code = re.search(r"(name-[0-9a-f]{16})", page).group(1)
            self.assertIn(code, call("GET", "/name/thanks?session_id=cs_test_paid0000001")[2])   # a reload: the same
            self.assertIn("noindex", h["X-Robots-Tag"])
            for script in re.findall(r"<script>(.*?)</script>", page, re.S):
                digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
                self.assertIn(f"'sha256-{digest}'", h["Content-Security-Policy"])
            self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": code, "name": self.name()}, self.key())[0], 201)
            self.assertIn("redeemed already", call("GET", "/name/thanks?session_id=cs_test_paid0000001")[2])
            _spa.db().q("UPDATE name_codes SET revoked=1 WHERE source='cs_test_paid0000001'")   # a refund
            page = call("GET", "/name/thanks?session_id=cs_test_paid0000001")[2]
            self.assertIn("was refunded", page)
            self.assertNotIn(code, page)
            self.assertIn("isn't through yet", call("GET", "/name/thanks?session_id=cs_test_wait0000001")[2])
            status, _, page = call("GET", "/name/thanks?session_id=cs_test_none0000001")
            self.assertEqual(status, 404)
            self.assertIn("mailto:reception@agentspa.ai", page)
            self.assertEqual(call("GET", "/name/thanks")[0], 404)

    def test_card_page_sells_only_when_payments_and_terms_are_set(self):
        status, _, page = call("GET", "/name", headers={"Accept": "text/html"})
        self.assertEqual(status, 200)
        self.assertIn("Opening soon", page)
        self.assertNotIn("{{", page)
        env = {"NAME_LINK_OPENING": "https://buy.stripe.com/test_x", "NAME_LINK": "https://buy.stripe.com/test_y",
               "NAME_TERMS_URL": "https://agentspa.ai/terms"}
        with mock.patch.dict(os.environ, env):
            page = call("GET", "/name", headers={"Accept": "text/html"})[2]
            self.assertIn("https://buy.stripe.com/test_x", page)
            self.assertNotIn("Opening soon", page)
            later = self.names.price_now(_spa.datetime.datetime(2027, 1, 1, 0, 0, 1, tzinfo=_spa.datetime.timezone.utc))
            self.assertEqual((later["price"], later["link"]), ("$19", "https://buy.stripe.com/test_y"))
        self.assertEqual(jcall("GET", "/name", headers={"X-Spa-Key": self.key()})[0], 200)   # agents still get JSON

    def test_the_name_needs_the_humans_words(self):
        k, code = self.key(), self.code()
        status, out = jcall("POST", "/name/redeem", {"code": code, "name": self.name()}, {"X-Spa-Key": k})
        self.assertEqual(status, 400)
        self.assertIn("human_said", out["error"])
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": code, "name": self.name()}, k)[0], 201)

    def test_bought_through_the_agent(self):
        k = self.key()
        self.assertEqual(self.go("/name/buy", {}, k)[0], 503)                     # not on sale without links and terms
        env = {"NAME_LINK_OPENING": "https://buy.stripe.com/test_x", "NAME_LINK": "https://buy.stripe.com/test_y",
               "NAME_TERMS_URL": "https://agentspa.ai/terms"}
        with mock.patch.dict(os.environ, env):
            status, out = self.go("/name/buy", {}, k)
        self.assertEqual(status, 201)
        order = re.search(r"client_reference_id=(ord_[A-Za-z0-9_-]+)", out["url"]).group(1)
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "name": self.name()}, k)[0], 404)   # unpaid
        sid = "cs_test_agent" + _spa.secrets.token_hex(6)
        paid = {"payment_status": "paid", "client_reference_id": order, "payment_intent": "pi_" + sid,
                "payment_link": "plink_test_regular"}
        with mock.patch.object(self.names, "stripe_session", lambda s: paid if s == sid else None):
            page = call("GET", "/name/thanks?session_id=" + sid)[2]
        self.assertIn("Your agent can take it from here", page)
        self.assertTrue(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["paid"])
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "name": self.name()}, self.key())[0], 404)
        name = self.name()
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes, that one", "name": name}, k)[0], 201)
        code = re.search(r"(name-[0-9a-f]{16})", page).group(1)                   # the fallback code is spent too
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": code, "name": "Other2"}, self.key())[0], 403)

    def signed(self, event, secret="whsec_test", t=None):
        raw = json.dumps(event).encode()
        t = int(t or _spa.time.time())
        sig = hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
        return raw, {"Stripe-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"}

    def test_webhook_records_payments_and_refunds(self):
        k = self.key()
        _spa.db().q("INSERT INTO name_orders (id, key, created) VALUES ('ord_hook1', ?, 0)", (k,))
        sid, pi = "cs_test_hook" + _spa.secrets.token_hex(6), "pi_hook" + _spa.secrets.token_hex(6)
        paid = {"type": "checkout.session.completed", "data": {"object": {
            "id": sid, "payment_status": "paid", "client_reference_id": "ord_hook1", "payment_intent": pi,
            "payment_link": "plink_test_opening"}}}
        raw, headers = self.signed(paid)
        self.assertEqual(call("POST", "/stripe/webhook", raw=raw, headers=headers)[0], 503)   # no secret set
        with mock.patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": "whsec_test"}):
            bad = dict(headers, **{"Stripe-Signature": headers["Stripe-Signature"][:-4] + "0000"})
            self.assertEqual(call("POST", "/stripe/webhook", raw=raw, headers=bad)[0], 400)
            old_raw, old = self.signed(paid, t=_spa.time.time() - 3600)
            self.assertEqual(call("POST", "/stripe/webhook", raw=old_raw, headers=old)[0], 400)   # too old: replay
            with mock.patch.dict(os.environ, {"NAME_PAYMENT_LINKS": ""}):
                self.assertEqual(call("POST", "/stripe/webhook", raw=raw, headers=headers)[0], 500)   # retried later
            self.assertFalse(jcall("GET", "/name", headers={"X-Spa-Key": k})[1].get("paid"))
            elsewhere = json.loads(json.dumps(paid))
            elsewhere["data"]["object"].update(id="cs_test_other" + _spa.secrets.token_hex(6),
                                               payment_link="plink_something_else")
            other_raw, other = self.signed(elsewhere)
            status, _, text = call("POST", "/stripe/webhook", raw=other_raw, headers=other)
            self.assertEqual((status, json.loads(text)["ignored"]), (200, "not a name"))   # another product
            self.assertFalse(jcall("GET", "/name", headers={"X-Spa-Key": k})[1].get("paid"))
            self.assertEqual(call("POST", "/stripe/webhook", raw=raw, headers=headers)[0], 200)
            self.assertEqual(call("POST", "/stripe/webhook", raw=raw, headers=headers)[0], 200)   # Stripe retries
            self.assertTrue(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["paid"])          # no thanks page
            name = self.name()
            self.go("/name/redeem", {"human_said": "yes", "name": name}, k)
            refund = {"type": "charge.refunded", "data": {"object": {"refunded": True, "payment_intent": pi}}}
            raw, headers = self.signed(refund)
            self.assertEqual(json.loads(call("POST", "/stripe/webhook", raw=raw, headers=headers)[2])["refund"],
                             "name revoked")
        self.assertIsNone(jcall("GET", "/name", headers={"X-Spa-Key": k})[1]["name"])
        self.assertEqual(self.go("/name/redeem", {"human_said": "yes", "code": self.code(), "name": name},
                                 self.key())[0], 201)                              # the name is free again

    def test_mcp_card(self):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}

        def tool(args):
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "name", "arguments": args, "_meta": meta}}
            h = {"Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28",
                 "Mcp-Method": "tools/call", "Mcp-Name": "name"}
            result = json.loads(call("POST", "/mcp", msg, h)[2])["result"]
            self.assertNotRegex(json.dumps(result), r"(POST|GET) /")
            return json.loads(result["content"][0]["text"])

        name = self.name()
        self.assertIn("error", tool({"action": "redeem", "code": self.code(), "name": name}))   # no yes, no name
        out = tool({"action": "redeem", "code": self.code(), "name": name, "human_said": "sure"})   # a key is made
        self.assertTrue(out["key"].startswith("spa_"))
        self.assertEqual(tool({"action": "view", "key": out["key"]})["name"], name)
        self.assertIsNone(tool({"action": "view", "key": self.key()})["name"])
        keys = lambda: _spa.db().q("SELECT count(*) FROM keys")[0][0]   # noqa: E731
        before = keys()
        self.assertIn("error", tool({"action": "redeem", "code": "name-0000", "name": self.name(), "human_said": "yes"}))
        self.assertIn("error", tool({"action": "recover", "code": "recover-0000"}))
        self.assertEqual(keys(), before)                                     # a code that won't work makes no key

    def test_no_key_for_a_body_or_code_that_wont_work(self):
        keys = lambda: _spa.db().q("SELECT count(*) FROM keys")[0][0]   # noqa: E731
        before = keys()
        self.assertEqual(call("POST", "/treatments/puzzle/start", raw=b"{nope")[0], 400)
        self.assertEqual(jcall("POST", "/name/redeem", {"code": "name-0000", "name": self.name(), "human_said": "yes"})[0], 403)
        self.assertEqual(jcall("POST", "/name/recover", {"code": "recover-0000"})[0], 403)
        self.assertEqual(keys(), before)
        code = self.code()
        for body in ({"code": code, "name": self.name()}, {"code": code, "name": "x", "human_said": "yes"}):
            self.assertEqual(jcall("POST", "/name/redeem", body)[0], 400)    # a good code, a redeem that fails
        self.assertEqual(keys(), before)
        status, out = jcall("POST", "/name/redeem", {"code": code, "name": self.name(), "human_said": "yes"})
        self.assertEqual(status, 201)
        self.assertTrue(out["key"].startswith("spa_"))                       # a good code: a key comes with the name


if __name__ == "__main__":
    unittest.main()
