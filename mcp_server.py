"""Read-only-by-default MCP adapter for the Kinloop Flask API.

Run as a stdio MCP server with credentials supplied only through environment
variables. HTTP routes deliberately mirror the existing server.py API.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp.server.fastmcp import FastMCP

MAX_RESPONSE_BYTES = 1_000_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")


class ConfigurationError(ValueError):
    """Missing or unsafe MCP endpoint configuration."""


class KinloopAPI:
    """HTTP session client for the existing cookie-authenticated API."""

    def __init__(self, base_url: str, email: str, password: str, *, timeout: float = 10.0):
        self.base_url = validate_base_url(base_url)
        if not email or not password:
            raise ConfigurationError("KINLOOP_MCP_EMAIL and KINLOOP_MCP_PASSWORD are required")
        self._email = email
        self._password = password
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5.0)),
            follow_redirects=False,
            trust_env=False,
            headers={"Accept": "application/json", "User-Agent": "Kinloop-MCP/1.0"},
        )
        self._authenticated = False

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        # Hard-coded relative paths; never accept a URL/path from tool arguments.
        if not path.startswith("/api/") or ".." in path:
            raise RuntimeError("Internal API route rejected")
        if not self._authenticated and path != "/api/login":
            self._login()
        try:
            response = self._client.request(method, path.lstrip("/"), json=payload)
        except httpx.HTTPError:
            raise RuntimeError("Kinloop API request failed; check the configured endpoint") from None
        return self._decode(response)

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise RuntimeError("Kinloop API response exceeded the 1 MB safety limit")
        if 300 <= response.status_code < 400:
            raise RuntimeError("Kinloop API redirects are blocked")
        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError):
            raise RuntimeError(f"Kinloop API returned a non-JSON response (HTTP {response.status_code})") from None
        if not isinstance(data, dict):
            raise RuntimeError("Kinloop API returned an unexpected response")
        if response.is_error:
            message = data.get("error")
            # Backend error fields are safe, but avoid echoing submitted credentials or headers.
            if response.status_code == 401:
                raise RuntimeError("Kinloop authentication failed; verify account credentials")
            if isinstance(message, str) and len(message) <= 200:
                raise RuntimeError(f"Kinloop API returned HTTP {response.status_code}: {message}")
            raise RuntimeError(f"Kinloop API returned HTTP {response.status_code}")
        return data

    def _login(self) -> None:
        try:
            response = self._client.post("api/login", json={"email": self._email, "password": self._password})
        except httpx.HTTPError:
            raise RuntimeError("Kinloop login request failed; check the configured endpoint") from None
        self._decode(response)
        self._authenticated = True

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        if params:
            # The API client only accepts internally assembled query parameters.
            response = self._request_with_params(path, params)
            return response
        return self._request("GET", path)

    def _request_with_params(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        if not path.startswith("/api/") or ".." in path:
            raise RuntimeError("Internal API route rejected")
        if not self._authenticated:
            self._login()
        try:
            response = self._client.get(path.lstrip("/"), params=params)
        except httpx.HTTPError:
            raise RuntimeError("Kinloop API request failed; check the configured endpoint") from None
        return self._decode(response)

    def create_post(self, content: str) -> dict[str, Any]:
        return self._request("POST", "/api/posts", payload={"content": content})


def validate_base_url(value: str) -> str:
    """Require HTTPS, or literal loopback HTTP; external hosts need exact allowlisting."""
    if not value or len(value) > 2048:
        raise ConfigurationError("Set KINLOOP_MCP_BASE_URL to a valid API origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
    except ValueError:
        raise ConfigurationError("KINLOOP_MCP_BASE_URL is not a valid URL") from None
    if (parsed.scheme not in {"https", "http"} or not host or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ConfigurationError("KINLOOP_MCP_BASE_URL must be an origin URL without credentials, path, query, or fragment")
    if any(c.isspace() for c in value):
        raise ConfigurationError("KINLOOP_MCP_BASE_URL contains whitespace")

    literal_ip = None
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    is_loopback_literal = literal_ip is not None and literal_ip.is_loopback
    if parsed.scheme == "http" and not is_loopback_literal:
        raise ConfigurationError("HTTP is allowed only for a literal loopback IP; use HTTPS otherwise")
    if is_loopback_literal:
        return _origin(parsed, host, port)
    if literal_ip is not None:
        if not literal_ip.is_global:
            raise ConfigurationError("Non-public IP endpoints are blocked")
        normalized_host = str(literal_ip)
    else:
        normalized_host = host.rstrip(".").lower()
        allowed = {h.strip().rstrip(".").lower() for h in os.environ.get("KINLOOP_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()}
        if normalized_host not in allowed:
            raise ConfigurationError("External endpoint host must exactly match KINLOOP_MCP_ALLOWED_HOSTS")
        # Fail closed if the configured host resolves to any private, reserved, or local address.
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(normalized_host, port or 443, type=socket.SOCK_STREAM)}
        except (OSError, ValueError):
            raise ConfigurationError("Allowlisted endpoint host did not resolve safely") from None
        if not addresses or any(not address.is_global for address in addresses):
            raise ConfigurationError("Allowlisted endpoint resolves to a non-public address")
    if parsed.scheme != "https":
        raise ConfigurationError("External Kinloop endpoints must use HTTPS")
    return _origin(parsed, normalized_host, port)


def _origin(parsed: Any, host: str, port: int | None) -> str:
    formatted_host = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{formatted_host}{':' + str(port) if port else ''}/"


def make_mcp(api: KinloopAPI, *, enable_posting: bool = False) -> FastMCP:
    server = FastMCP("Kinloop", instructions=(
        "Kinloop data tools. Reads use the configured signed-in account session. "
        "Publishing is available only when the operator explicitly enabled it."
    ))

    @server.tool()
    def get_feed(limit: int = 20) -> dict[str, Any]:
        """Read the latest Kinloop posts and reposts (up to 100)."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        result = api.get("/api/feed")
        result["posts"] = result.get("posts", [])[:limit]
        return result

    @server.tool()
    def search_people(query: str = "") -> dict[str, Any]:
        """Find public profiles by username or display name (query max 100 chars)."""
        if len(query) > 100:
            raise ValueError("query must be at most 100 characters")
        return api.get("/api/users", {"q": query})

    @server.tool()
    def get_profile(username: str) -> dict[str, Any]:
        """Read a public profile and its recent posts."""
        if not USERNAME_RE.fullmatch(username):
            raise ValueError("username must be 3–30 letters, numbers, or underscores")
        return api.get(f"/api/users/{username}")

    @server.tool()
    def list_jobs() -> dict[str, Any]:
        """Read the latest Kinloop job listings (up to 100)."""
        return api.get("/api/jobs")

    @server.tool()
    def get_my_profile() -> dict[str, Any]:
        """Read the profile belonging to the configured Kinloop login."""
        return api.get("/api/me")

    if enable_posting:
        @server.tool()
        def create_post(content: str) -> dict[str, Any]:
            """Publish a post to Kinloop. Enabled only by KINLOOP_MCP_ENABLE_POSTING=true."""
            if not isinstance(content, str) or not content.strip() or len(content.strip()) > 5000:
                raise ValueError("content must be 1–5000 non-blank characters")
            return api.create_post(content.strip())

    return server


def main() -> None:
    try:
        base_url = os.environ.get("KINLOOP_MCP_BASE_URL", "")
        email = os.environ.get("KINLOOP_MCP_EMAIL", "")
        password = os.environ.get("KINLOOP_MCP_PASSWORD", "")
        api = KinloopAPI(base_url, email, password)
        posting = os.environ.get("KINLOOP_MCP_ENABLE_POSTING", "").strip().lower() in {"1", "true", "yes"}
    except ConfigurationError as exc:
        print(f"Kinloop MCP configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    try:
        make_mcp(api, enable_posting=posting).run(transport="stdio")
    finally:
        api.close()


if __name__ == "__main__":
    main()
