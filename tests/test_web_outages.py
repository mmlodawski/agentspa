"""Tests for agentspa.ai (web/). When the database is down or fails midway.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from unittest import mock

import webtest
from webtest import call, jcall


def setUpModule():
    global _spa
    _spa = webtest.start()[1]


def tearDownModule():
    webtest.stop()


class TestClosed(unittest.TestCase):
    """When the database can't be reached, guests hear that the city spa is closed for a while, not that it broke."""

    class Down:
        def q(self, sql, params=()):
            raise _spa.Closed("neon unreachable: test")

    def setUp(self):
        self.kept, _spa._db = _spa._db, self.Down()

    def tearDown(self):
        _spa._db = self.kept

    def test_the_api_says_closed_with_a_retry(self):
        status, headers, text = call("POST", "/key", {"client": "tests", "model": "m-1"})
        self.assertEqual(status, 503)
        self.assertEqual(headers["Retry-After"], "1800")
        data = json.loads(text)
        self.assertIn("closed for a little while", data["error"])
        self.assertEqual(data["retry_after_minutes"], 30)

    def test_mcp_says_closed_in_the_tool_result(self):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "start_treatment", "arguments": {"treatment": "deckchairs"},
                          "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                    "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}}}
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "start_treatment"}
        _, _, text = call("POST", "/mcp", msg, h)
        result = json.loads(text)["result"]
        self.assertTrue(result["isError"])
        self.assertIn("closed for a little while", result["content"][0]["text"])

    def test_pages_and_the_menu_still_open(self):
        self.assertEqual(call("GET", "/", headers={"Accept": "text/html"})[0], 200)
        self.assertEqual(call("GET", "/menu")[0], 200)

    def test_a_shared_robe_says_closed_not_unshared(self):
        status, h, page = call("GET", "/robe/r_whatever", headers={"Accept": "text/html"})
        self.assertEqual(status, 503)
        self.assertIn("closed", page.lower())
        self.assertNotIn("isn't shared", page)

    def test_pictures_say_closed_too(self):
        for path, h in (("/pass", {"X-Spa-Key": "spa_x"}), ("/robe.png", {"X-Spa-Key": "spa_x"}),
                        ("/robe/r_whatever.png", {}), ("/via/card/whatever.png", {})):
            status, headers, text = call("GET", path, headers=h)
            self.assertEqual((path, status, headers["Retry-After"]), (path, 503, "1800"))
            self.assertIn("closed for a little while", json.loads(text)["error"])

    def test_the_thanks_page_asks_for_a_reload_not_a_receipt(self):
        import _name
        paid = {"payment_status": "paid", "payment_link": "plink_test_opening"}
        with mock.patch.dict(os.environ, {"NAME_PAYMENT_LINKS": "plink_test_opening, plink_test_regular"}), \
                mock.patch.object(_name, "stripe_session", lambda _: paid):
            status, headers, page = call("GET", "/name/thanks?session_id=cs_test_x", headers={"Accept": "text/html"})
        self.assertEqual((status, headers["Retry-After"]), (503, "300"))
        self.assertIn("reload this page in a few minutes", page)
        self.assertNotIn("couldn't find that checkout", page)


class TestOutageMidway(unittest.TestCase):
    """The database fails in the middle of a write: the guest hears "closed", and nothing paid for is lost."""

    def failing(self, prefix):
        real = _spa._db

        class Flaky:
            def q(self, sql, params=()):
                if sql.startswith(prefix):
                    raise _spa.Closed("neon unreachable: test")
                return real.q(sql, params)
        return real, Flaky()

    def test_a_new_key_says_closed(self):
        real, _spa._db = self.failing("INSERT INTO keys")
        try:
            status, data = jcall("POST", "/key")
        finally:
            _spa._db = real
        self.assertEqual(status, 503)
        self.assertIn("closed for a little while", data["error"])

    def test_a_paid_code_survives_an_outage(self):
        card = sys.modules["_name"]
        k = jcall("POST", "/key")[1]["key"]
        code = card.new_code(_spa.db(), note="test")
        body = {"human_said": "yes", "code": code, "name": "Guest" + _spa.secrets.token_hex(3)}
        real, _spa._db = self.failing("INSERT INTO names")
        try:
            status, _ = jcall("POST", "/name/redeem", body, {"X-Spa-Key": k})
        finally:
            _spa._db = real
        self.assertEqual(status, 503)
        status, data = jcall("POST", "/name/redeem", body, {"X-Spa-Key": k})   # the same key tries again
        self.assertEqual(status, 201, data)


class TestNeonErrors(unittest.TestCase):
    """An outage closes the city spa; a bad query stays a bug."""

    def fail_with(self, exc):
        real = _spa.urllib.request.urlopen
        def urlopen(*a, **k):
            raise exc
        _spa.urllib.request.urlopen = urlopen
        try:
            _spa.Neon("postgres://u:p@ep-x.example.invalid/db").q("SELECT 1")
        finally:
            _spa.urllib.request.urlopen = real

    def http(self, code, body):
        import io
        return urllib.error.HTTPError("https://x/sql", code, "err", {}, io.BytesIO(body.encode()))

    def test_outages_close(self):
        for exc in (urllib.error.URLError("no route"), TimeoutError("slow"), self.http(503, "unavailable"),
                    self.http(400, '{"message": "Your project has exceeded the compute time quota."}')):
            with self.assertRaises(_spa.Closed, msg=repr(exc)):
                self.fail_with(exc)

    def test_a_bad_query_is_a_bug(self):
        with self.assertRaises(RuntimeError) as cm:
            self.fail_with(self.http(400, '{"message": "syntax error at or near SELEC"}'))
        self.assertNotIsInstance(cm.exception, _spa.Closed)


if __name__ == "__main__":
    unittest.main()
