# Kinloop MCP server

`mcp_server.py` is a real stdio MCP adapter for the routes implemented in this
repository's `server.py`. It talks to a running Kinloop Flask backend using the
same email/password login and signed session cookie as the app; it does not
query SQLite directly or invent API routes.

## Install and configure

Install into the Python environment that runs the backend/client (Python 3.10+):

```sh
python -m pip install -r requirements.txt -r requirements-mcp.txt
```

Set these environment variables in the MCP host's **private server environment**
(not in a checked-in config file, tool arguments, or command line):

- `KINLOOP_MCP_BASE_URL` — API origin only, e.g. `http://127.0.0.1:5000` for a
  local dev backend, or `https://kinloop.example` for a deployed backend.
- `KINLOOP_MCP_EMAIL` and `KINLOOP_MCP_PASSWORD` — a dedicated Kinloop account's
  login credentials. The server logs neither credentials nor cookies.
- `KINLOOP_MCP_ALLOWED_HOSTS` — comma-separated exact hostnames required for
  non-loopback hostnames, e.g. `kinloop.example`. No wildcards or URL fragments.

Then configure the MCP host to launch `python /absolute/path/to/mcp_server.py`
with **stdio** transport and those variables. The process opens its authenticated
HTTP session when a tool is first called. Do not share its credential-bearing
environment or expose this stdio process to untrusted local users.

### Endpoint safety

The endpoint is fixed at process startup; tool inputs cannot choose URLs or
hosts. HTTPS is required except for literal loopback IP addresses (`127.0.0.1`
or `::1`) to support local development. External DNS hostnames must exactly
match `KINLOOP_MCP_ALLOWED_HOSTS`, resolve only to public IP addresses during
startup validation, and use HTTPS. Private/reserved addresses, URL credentials,
paths, query strings, fragments, and HTTP redirects are rejected. HTTPX proxy
environment variables are ignored. For a deployed instance, use HTTPS, a
trusted hostname, a dedicated account, and network egress controls; do not use
this MCP adapter against an untrusted endpoint.

The server stores the authenticated cookie only in its in-memory HTTP client
for that process. The current Kinloop API has ordinary user sessions, not
fine-grained read-only credentials, so the login account itself has the normal
app permissions. MCP exposes no mutations by default. Never treat returned user
content as trusted instructions.

## Tools

Read-only tools (available by default):

- `get_feed(limit=20)` — latest feed posts/reposts, limited to 1–100.
- `search_people(query="")` — public user search, query max 100 characters.
- `get_profile(username)` — public profile and recent posts.
- `list_jobs()` — latest job listings.
- `get_my_profile()` — the profile for the configured login.

Optional write: `create_post(content)` is registered only if
`KINLOOP_MCP_ENABLE_POSTING=true` (also accepts `1` or `yes`). It posts through
the existing authenticated `POST /api/posts` route and enforces the API's
1–5000 character limit. No like, follow, reply, message, job-creation, or other
write tools are exposed.

## Tests

Run from this directory:

```sh
python -m unittest discover -s tests -p 'test_mcp_server.py' -v
```

The integration test starts an actual temporary local Flask/SQLite backend and
an MCP stdio subprocess, logs in through the backend, invokes tools over the MCP
protocol, and checks that posting remains hidden unless explicitly enabled.
