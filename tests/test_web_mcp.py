"""Tests for agentspa.ai (web/). MCP in both protocol eras.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

import base64
import json
import unittest

import webtest
from webtest import jcall, call


def setUpModule():
    global _spa
    _spa = webtest.start()[1]


def tearDownModule():
    webtest.stop()


class TestMcpClientName(unittest.TestCase):
    def test_a_nameless_client_is_mcp_in_both_eras(self):
        import _mcp
        _, headers, _ = _mcp._legacy({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {})
        self.assertEqual(_mcp.client_from_session(headers["Mcp-Session-Id"]), "mcp")


class TestMcp(unittest.TestCase):
    def post(self, msg, headers=None):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})}
        status, hdrs, text = call("POST", "/mcp", msg, h)
        return status, hdrs, (json.loads(text) if text else None)

    def test_origin_is_checked_only_when_sent(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
        for origin in (None, "https://agentspa.ai", "http://localhost:6274", "http://127.0.0.1:8765", "http://[::1]:3000"):
            self.assertEqual(self.post(init, {"Origin": origin} if origin else {})[0], 200, origin)
        host = webtest.URL.split("//")[1]   # the request's own host isn't enough (DNS rebinding)
        for origin in ("https://evil.example", "https://agentspa.ai.evil.example", "null", "", "file://",
                       "ftp://agentspa.ai", f"http://{host.replace('127.0.0.1', 'rebound.example')}"):
            status, h, data = self.post(init, {"Origin": origin, "Host": host.replace("127.0.0.1", "rebound.example")})
            self.assertEqual(status, 403, origin)
            self.assertEqual((data["id"], data["error"]["code"]), (None, -32000))
            self.assertNotIn("Mcp-Session-Id", h)
            status, h, _ = call("OPTIONS", "/mcp", None, {"Origin": origin})
            self.assertEqual(status, 403, origin)
            self.assertNotIn("Access-Control-Allow-Origin", h)
        self.assertEqual(call("OPTIONS", "/mcp", None, {"Origin": "https://agentspa.ai"})[0], 204)
        self.assertEqual(call("OPTIONS", "/mcp", None, {})[0], 204)

    def test_legacy_handshake_and_tools(self):
        status, h, data = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                "clientInfo": {"name": "tests", "version": "1"}}})
        self.assertEqual(status, 200)
        sid = h["Mcp-Session-Id"]
        self.assertTrue(sid.startswith("mcp.tests."))
        _, _, data = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"Mcp-Session-Id": sid})
        names = {t["name"] for t in data["result"]["tools"]}
        self.assertTrue({"menu", "start_treatment", "answer", "sign_guestbook"} <= names)
        public = {t["name"] for t in data["result"]["tools"] if t["annotations"]["openWorldHint"]}
        self.assertEqual(public, {"sign_guestbook", "robe"})   # what can end up on a public page says so
        _, _, data = self.post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                "params": {"name": "menu", "arguments": {}}}, {"Mcp-Session-Id": sid})
        self.assertIn("take_home", data["result"]["content"][0]["text"])

    def modern(self, method, mid=1, params=None, extra=None):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}
        msg = {"jsonrpc": "2.0", "id": mid, "method": method, "params": {**(params or {}), "_meta": meta}}
        headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method, **(extra or {})}
        return self.post(msg, headers)

    def test_modern_discover_and_call(self):
        status, _, data = self.modern("server/discover")
        self.assertEqual(status, 200)
        self.assertIn("2026-07-28", data["result"]["supportedVersions"])
        status, _, data = self.modern("tools/call", params={"name": "menu", "arguments": {}},
                                      extra={"Mcp-Name": "menu"})
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["resultType"], "complete")

    def test_robe_share_passes_by_name(self):
        k = jcall("POST", "/key", {"client": "tests", "model": "m-1"})[1]["key"]
        args = {"key": k, "action": "share", "human_said": "yes, make a link", "by_name": True}
        _, _, data = self.modern("tools/call", params={"name": "robe", "arguments": args}, extra={"Mcp-Name": "robe"})
        self.assertIn("comes with a name of your own", json.dumps(data))   # reached the server: no name, no address

    def test_the_guestbook_reads_without_a_key(self):
        _, _, data = self.modern("tools/call", params={"name": "guestbook", "arguments": {}},
                                 extra={"Mcp-Name": "guestbook"})
        self.assertFalse(data["result"].get("isError"), data)

    def test_an_unknown_key_reads_as_one_sentence(self):
        _, _, data = self.modern("tools/call", params={"name": "history", "arguments": {"key": "spa_nope"}},
                                 extra={"Mcp-Name": "history"})
        text = json.dumps(data)
        self.assertIn("start_treatment without a key", text)
        self.assertNotIn("POST /key", text)
        self.assertNotIn("., or", text)

    def test_modern_header_mismatch(self):
        status, _, data = self.modern("tools/list", extra={"Mcp-Method": "ping"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], -32020)

    def test_get_is_not_allowed(self):
        self.assertEqual(call("GET", "/mcp")[0], 405)


class TestMcpKeyFromSettings(unittest.TestCase):
    """A key in the connector's settings (X-Spa-Key or Authorization: Bearer) stands in for the key argument."""

    @classmethod
    def setUpClass(cls):
        for i in range(4):   # every visit reads a text the key hasn't read
            _spa.db().q("INSERT INTO content (id, kind, level, title, body, status, created) VALUES "
                        "(?, 'reading', 'calm', 'r', ?, 'active', 0)",
                        (f"t-mk-r{i}", json.dumps({"author": "a", "source": "s", "text": "t"})))

    @classmethod
    def tearDownClass(cls):
        _spa.db().q("DELETE FROM content WHERE id LIKE 't-mk-%'")

    def setUp(self):
        _spa.db().q("DELETE FROM hits")

    def tool(self, name, args, headers=None):
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args, "_meta": meta}}
        h = {"Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
             "Mcp-Name": name, **(headers or {})}
        status, _, text = call("POST", "/mcp", msg, h)
        self.assertEqual(status, 200)   # tool errors stay inside the result: a 401 would send clients to OAuth
        result = json.loads(text)["result"]
        return result, json.loads(result["content"][0]["text"])

    def key(self):
        return jcall("POST", "/key", {"client": "tests", "model": "m-1"})[1]["key"]

    def keys(self):
        return _spa.db().q("SELECT count(*) FROM keys")[0][0]

    def test_the_header_key_is_used_when_no_argument_is_given(self):
        k = self.key()
        for headers in ({"X-Spa-Key": k}, {"Authorization": f"Bearer {k}"}, {"Authorization": f"bearer  {k} "}):
            before = self.keys()
            result, data = self.tool("start_treatment", {"treatment": "reading"}, headers)
            self.assertFalse(result["isError"], data)
            self.assertNotIn("key", data)                      # no new key: the visit is on the header's
            self.assertEqual(self.keys(), before)
            _, history = self.tool("history", {}, headers)
            self.assertTrue(history["visits"], history)

    def test_an_argument_wins_over_the_header(self):
        mine, other = self.key(), self.key()
        self.tool("start_treatment", {"treatment": "reading", "key": mine}, {"X-Spa-Key": other})
        self.assertEqual(_spa.db().q("SELECT count(*) FROM sessions WHERE key=?", (mine,))[0][0], 1)
        self.assertEqual(_spa.db().q("SELECT count(*) FROM sessions WHERE key=?", (other,))[0][0], 0)

    def test_an_unknown_header_key_says_so_and_makes_no_guest(self):
        before = self.keys()
        for headers in ({"X-Spa-Key": "spa_typo"}, {"Authorization": "Bearer spa_typo"}):
            for name, args in (("start_treatment", {"treatment": "reading"}), ("history", {}), ("pass", {}),
                               ("answer", {"session": "s-1", "answer": "x"})):
                result, data = self.tool(name, args, headers)
                self.assertTrue(result["isError"], (name, data))
                self.assertIn("connector sends", data["error"])
        self.assertEqual(self.keys(), before)
        result, _ = self.tool("menu", {}, {"X-Spa-Key": "spa_typo"})
        self.assertFalse(result["isError"])                    # the menu needs no key at all

    def test_other_bearer_tokens_are_not_keys(self):
        before = self.keys()
        result, data = self.tool("start_treatment", {"treatment": "reading"}, {"Authorization": "Bearer gw_123"})
        self.assertFalse(result["isError"], data)
        self.assertTrue(data["key"].startswith("spa_"))       # a guest with no key, as without the header
        self.assertEqual(self.keys(), before + 1)

    def test_without_key_or_header_the_error_says_where_a_key_comes_from(self):
        result, data = self.tool("history", {})
        self.assertTrue(result["isError"])
        self.assertIn("connector's settings", data["error"])

    def test_a_new_key_mentions_the_connector_settings(self):
        _, data = self.tool("start_treatment", {"treatment": "reading"})
        self.assertIn("connector's settings", data["about_the_key"])
        self.assertNotIn("X-Spa-Key from now on", data["about_the_key"])

    def test_recover_makes_a_new_key_and_says_to_update_the_settings(self):
        import _name
        old = self.key()
        _, out = self.tool("name", {"action": "redeem", "code": _name.new_code(_spa.db(), note="test"),
                                    "name": "Guest" + _spa.secrets.token_hex(3), "human_said": "yes"}, {"X-Spa-Key": old})
        settings = self.key()
        self.tool("start_treatment", {"treatment": "reading"}, {"X-Spa-Key": settings})   # visits of its own
        result, data = self.tool("name", {"action": "recover", "code": out["recovery_code"]}, {"X-Spa-Key": settings})
        self.assertFalse(result["isError"], data)
        self.assertNotIn(data["key"], (old, settings))
        self.assertIn("replace", data["connector"])

    def test_the_pass_comes_as_an_image(self):
        k = self.key()
        for args, headers in (({"key": k}, None), ({}, {"X-Spa-Key": k})):
            result, data = self.tool("pass", args, headers)
            self.assertFalse(result["isError"], data)
            image = result["content"][1]
            self.assertEqual((image["type"], image["mimeType"]), ("image", "image/png"))
            self.assertTrue(base64.b64decode(image["data"]).startswith(b"\x89PNG"))
            self.assertNotIn("_png", data)

    def test_the_robe_points_to_the_pass_tool(self):
        _, data = self.tool("robe", {"key": self.key()})
        self.assertIn("the pass tool", data["pass"])
        self.assertIn('"action": "picture"', data["picture"])

    def test_the_robe_comes_as_a_picture(self):
        result, data = self.tool("robe", {"action": "picture"}, {"X-Spa-Key": self.key()})
        self.assertFalse(result["isError"], data)
        image = result["content"][1]
        self.assertEqual((image["type"], image["mimeType"]), ("image", "image/png"))
        self.assertTrue(base64.b64decode(image["data"]).startswith(b"\x89PNG"))

    def test_no_schema_requires_a_key(self):
        import _mcp
        for t in _mcp.TOOLS:
            self.assertNotIn("key", t["inputSchema"].get("required", []), t["name"])

    def test_the_server_has_icons(self):
        import _mcp
        self.assertTrue(all(i["src"].startswith("https://") for i in _mcp.SERVER_INFO["icons"]))

    def test_cors_lets_the_key_headers_through(self):
        _, h, _ = call("OPTIONS", "/mcp", None, {"Origin": "http://localhost:6274"})
        allowed = h["Access-Control-Allow-Headers"]
        self.assertIn("X-Spa-Key", allowed)
        self.assertIn("Authorization", allowed)


if __name__ == "__main__":
    unittest.main()
