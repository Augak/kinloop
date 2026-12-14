from __future__ import annotations

from contextlib import asynccontextmanager
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from werkzeug.serving import make_server

from mcp_server import ConfigurationError, validate_base_url
from server import create_app

ROOT = Path(__file__).resolve().parents[1]


class EndpointSafetyTests(unittest.TestCase):
    def test_loopback_http_is_allowed_and_external_http_is_not(self):
        self.assertEqual(validate_base_url("http://127.0.0.1:5000"), "http://127.0.0.1:5000/")
        with self.assertRaises(ConfigurationError):
            validate_base_url("http://example.com")

    def test_rejects_credentials_paths_queries_fragments_and_private_ips(self):
        for url in (
            "https://user:pass@example.com",
            "https://example.com/private/path",
            "https://example.com/?q=x",
            "https://example.com/#fragment",
            "https://192.168.1.2",
        ):
            with self.subTest(url=url), self.assertRaises(ConfigurationError):
                validate_base_url(url)

    def test_external_hostname_requires_exact_allowlist(self):
        with patch.dict(os.environ, {"KINLOOP_MCP_ALLOWED_HOSTS": ""}, clear=False):
            with self.assertRaisesRegex(ConfigurationError, "exactly match"):
                validate_base_url("https://example.com")
        with patch.dict(os.environ, {"KINLOOP_MCP_ALLOWED_HOSTS": "example.com"}, clear=False):
            # A public DNS answer is required; use a literal public IP in other
            # tests where deterministic resolution is important.
            with patch("mcp_server.socket.getaddrinfo", return_value=[(None, None, None, None, ("93.184.216.34", 443))]):
                self.assertEqual(validate_base_url("https://example.com"), "https://example.com/")


class MCPProtocolIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db_path = str(Path(self.temp.name) / "kinloop.sqlite3")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": db_path,
            "SECRET_KEY": "mcp-test-secret-key-long-enough",
            "SESSION_COOKIE_SECURE": False,
        })
        seed = self.app.test_client()
        response = seed.post("/api/register", json={
            "name": "MCP Test", "username": "mcp_test", "email": "mcp@example.test",
            "password": "test-password-123",
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        seed.post("/api/posts", json={"content": "Backend integration post"})
        self.http_server = make_server("127.0.0.1", 0, self.app, threaded=True)
        self.port = self.http_server.server_port
        self.thread = threading.Thread(target=self.http_server.serve_forever, daemon=True)
        self.thread.start()

    async def asyncTearDown(self):
        self.http_server.shutdown()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    @asynccontextmanager
    async def connected_server(self, *, enable_posting: bool = False):
        env = os.environ.copy()
        env.update({
            "KINLOOP_MCP_BASE_URL": f"http://127.0.0.1:{self.port}",
            "KINLOOP_MCP_EMAIL": "mcp@example.test",
            "KINLOOP_MCP_PASSWORD": "test-password-123",
        })
        env.pop("KINLOOP_MCP_ALLOWED_HOSTS", None)
        if enable_posting:
            env["KINLOOP_MCP_ENABLE_POSTING"] = "true"
        else:
            env.pop("KINLOOP_MCP_ENABLE_POSTING", None)
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(ROOT / "mcp_server.py")],
            cwd=str(ROOT),
            env=env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield await session.list_tools(), session

    async def test_real_backend_session_and_default_read_only_tools_via_mcp_protocol(self):
        async with self.connected_server() as (tools, session):
            names = {item.name for item in tools.tools}
            self.assertEqual(names, {"get_feed", "search_people", "get_profile", "list_jobs", "get_my_profile"})
            feed_result = await session.call_tool("get_feed", {"limit": 1})
            self.assertFalse(feed_result.isError)
            feed = feed_result.structuredContent
            self.assertEqual(feed["posts"][0]["content"], "Backend integration post")
            profile = await session.call_tool("get_profile", {"username": "mcp_test"})
            self.assertEqual(profile.structuredContent["user"]["username"], "mcp_test")
            search = await session.call_tool("search_people", {"query": "mcp"})
            self.assertEqual(search.structuredContent["users"][0]["username"], "mcp_test")
            me = await session.call_tool("get_my_profile")
            self.assertEqual(me.structuredContent["user"]["username"], "mcp_test")
            self.assertEqual((await session.call_tool("list_jobs")).structuredContent["jobs"], [])
            hidden_write = await session.call_tool("create_post", {"content": "should not exist"})
            self.assertTrue(hidden_write.isError)
            self.assertEqual(len(self.app.test_client().get("/api/feed").get_json()["posts"]), 1)

    async def test_post_tool_requires_opt_in_and_writes_to_existing_endpoint(self):
        async with self.connected_server(enable_posting=True) as (tools, session):
            self.assertIn("create_post", {item.name for item in tools.tools})
            result = await session.call_tool("create_post", {"content": "Opt-in MCP post"})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent["post"]["content"], "Opt-in MCP post")
            feed = self.app.test_client().get("/api/feed").get_json()["posts"]
            self.assertEqual(len(feed), 2)
            self.assertEqual(feed[0]["content"], "Opt-in MCP post")


if __name__ == "__main__":
    unittest.main()
