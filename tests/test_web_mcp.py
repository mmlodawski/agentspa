"""Tests for agentspa.ai (web/). MCP in both protocol eras.

    python3 -m unittest discover tests

The server runs in-process on a temporary SQLite file (webtest.py). Never web/spa.db, never production.
"""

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


if __name__ == "__main__":
    unittest.main()
