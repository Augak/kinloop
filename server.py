"""Small Flask + SQLite backend for the professional-social MVP.

Development/local use only. Before deployment, configure a strong SECRET_KEY,
serve behind HTTPS, set COOKIE_SECURE=1, and add operational protections such as
rate limiting, backups, logging, and CSRF controls appropriate to the client.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, g, jsonify, request, send_file, session
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = Path(__file__).resolve().parent
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,30}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    headline TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_sessions_expiry_idx ON auth_sessions(expires_at);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS posts_created_idx ON posts(created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS post_views (
    viewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    viewed_at TEXT NOT NULL,
    PRIMARY KEY (viewer_id, post_id)
);
CREATE INDEX IF NOT EXISTS post_views_post_idx ON post_views(post_id, viewer_id);
CREATE TABLE IF NOT EXISTS likes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, post_id)
);
CREATE TABLE IF NOT EXISTS reposts (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, post_id)
);
CREATE TABLE IF NOT EXISTS replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS replies_post_idx ON replies(post_id, created_at, id);
CREATE TABLE IF NOT EXISTS follows (
    follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    following_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (follower_id, following_id),
    CHECK (follower_id <> following_id)
);
CREATE TABLE IF NOT EXISTS bookmarks (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, post_id)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (sender_id <> recipient_id)
);
CREATE INDEX IF NOT EXISTS messages_conversation_idx ON messages(sender_id, recipient_id, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('like', 'follow', 'reply', 'message')),
    post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    read INTEGER NOT NULL DEFAULT 0 CHECK (read IN (0, 1))
);
CREATE INDEX IF NOT EXISTS notifications_recipient_idx ON notifications(recipient_id, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS push_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    community_updates INTEGER NOT NULL DEFAULT 1 CHECK (community_updates IN (0, 1)),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS push_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    token_ciphertext TEXT NOT NULL,
    platform TEXT NOT NULL CHECK (platform IN ('ios', 'android')),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS push_devices_user_idx ON push_devices(user_id);
CREATE TABLE IF NOT EXISTS push_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sent_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS push_deliveries_user_idx ON push_deliveries(user_id, sent_at DESC);
CREATE TABLE IF NOT EXISTS used_invites (
    code_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    used_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_limits (
    bucket TEXT PRIMARY KEY,
    window_start INTEGER NOT NULL,
    hits INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT NOT NULL,
    description TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_created_idx ON jobs(created_at DESC, id DESC);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_push_message(messaging: Any, token: str, title: str, body: str) -> Any:
    """Build an alert push that the OS can display while the app is backgrounded."""
    return messaging.Message(
        notification=messaging.Notification(title=title, body=body),
        token=token,
        android=messaging.AndroidConfig(
            priority="high",
            notification=messaging.AndroidNotification(
                channel_id="kinloop_activity",
            ),
        ),
        apns=messaging.APNSConfig(
            headers={"apns-push-type": "alert", "apns-priority": "10"},
            payload=messaging.APNSPayload(aps=messaging.Aps(sound="default")),
        ),
    )


def parse_cors_origins(value: str | list[str] | tuple[str, ...] | None) -> set[str]:
    """Parse an exact origin allowlist. Wildcards and URLs with paths are invalid."""
    if not value:
        return set()
    entries = value.split(",") if isinstance(value, str) else value
    origins: set[str] = set()
    for entry in entries:
        origin = str(entry).strip().rstrip("/")
        parsed = urlparse(origin)
        if (origin == "*" or parsed.scheme not in {"http", "https", "capacitor"}
                or not parsed.netloc or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment
                or (parsed.scheme == "capacitor" and parsed.netloc != "localhost")):
            raise ValueError(f"Invalid CORS origin {entry!r}; configure exact origins only")
        origins.add(origin)
    return origins


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    environment = os.environ.get("KINLOOP_ENV", os.environ.get("RAILWAY_ENVIRONMENT", "development")).lower()
    production = environment in {"production", "prod"}
    default_database = "/data/kinloop.sqlite3" if production else str(BASE_DIR / "instance" / "social.sqlite3")
    app.config.from_mapping(
        DATABASE=os.environ.get("DATABASE_PATH", default_database),
        SECRET_KEY=os.environ.get("SECRET_KEY") or (None if production else secrets.token_urlsafe(48)),
        KINLOOP_ENV=environment,
        KINLOOP_PUBLIC_ORIGIN=os.environ.get("KINLOOP_PUBLIC_ORIGIN", ""),
        KINLOOP_INVITE_CODES=os.environ.get("KINLOOP_INVITE_CODES", ""),
        KINLOOP_REQUIRE_INVITE=production,
        KINLOOP_RATE_LIMIT_ENABLED=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0").lower() in {"1", "true", "yes"},
        PERMANENT_SESSION_LIFETIME=14 * 24 * 60 * 60,
        KINLOOP_CORS_ORIGINS=os.environ.get("KINLOOP_CORS_ORIGINS", ""),
        KINLOOP_MOBILE_CORS=os.environ.get("KINLOOP_MOBILE_CORS", "0").lower() in {"1", "true", "yes"},
        MAX_CONTENT_LENGTH=64 * 1024,
        KINLOOP_PUSH_TOKEN_KEY=os.environ.get("KINLOOP_PUSH_TOKEN_KEY", ""),
        KINLOOP_PUSH_ADMIN_TOKEN=os.environ.get("KINLOOP_PUSH_ADMIN_TOKEN", ""),
        JSON_SORT_KEYS=False,
    )
    if test_config:
        app.config.update(test_config)
    production = str(app.config["KINLOOP_ENV"]).lower() in {"production", "prod"}
    if production and (not test_config or "KINLOOP_REQUIRE_INVITE" not in test_config):
        app.config["KINLOOP_REQUIRE_INVITE"] = True

    public_origin = str(app.config["KINLOOP_PUBLIC_ORIGIN"]).rstrip("/")
    if production:
        secret_key = app.config.get("SECRET_KEY")
        if not isinstance(secret_key, str) or len(secret_key.encode()) < 32:
            raise ValueError("Production requires SECRET_KEY with at least 32 bytes")
        if not app.config["SESSION_COOKIE_SECURE"]:
            raise ValueError("Production requires COOKIE_SECURE=1")
        parsed_public = urlparse(public_origin)
        if parsed_public.scheme != "https" or not parsed_public.netloc or parsed_public.path or parsed_public.query or parsed_public.fragment:
            raise ValueError("Production requires KINLOOP_PUBLIC_ORIGIN as an exact https:// origin")
        if not str(app.config["KINLOOP_INVITE_CODES"]).strip():
            raise ValueError("Production requires KINLOOP_INVITE_CODES; registration is fail-closed")
        if not app.config.get("TESTING") and not Path(app.config["DATABASE"]).resolve().is_relative_to(Path("/data")):
            raise ValueError("Production DATABASE_PATH must be inside the mounted /data volume")
        app.config["TRUSTED_HOSTS"] = [parsed_public.netloc]

    cors_origins = parse_cors_origins(app.config["KINLOOP_CORS_ORIGINS"])
    mobile_cors = bool(app.config["KINLOOP_MOBILE_CORS"])
    if mobile_cors and not app.config["SESSION_COOKIE_SECURE"]:
        raise ValueError("Mobile CORS requires SESSION_COOKIE_SECURE=True; serve the API over HTTPS")
    if mobile_cors:
        app.config["SESSION_COOKIE_SAMESITE"] = "None"
    if production:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    @app.before_request
    def enforce_transport_and_origin():
        if production and request.endpoint != "health" and not request.is_secure:
            return jsonify(error="HTTPS is required"), 400
        if not request.path.startswith("/api/"):
            return None
        origin = request.headers.get("Origin")
        same_origin = bool(origin and origin.rstrip("/") == (public_origin if production else request.host_url.rstrip("/")))
        allowed_origin = same_origin or bool(origin and origin.rstrip("/") in cors_origins)
        unsafe = request.method in {"POST", "PUT", "PATCH", "DELETE"}
        if production and unsafe and not allowed_origin:
            return jsonify(error="A same-origin or explicitly allowed Origin is required"), 403
        if origin and not allowed_origin:
            return jsonify(error="Origin is not allowed"), 403
        if origin and origin.rstrip("/") in cors_origins and mobile_cors and not request.is_secure:
            return jsonify(error="Mobile API requests require HTTPS"), 400
        if request.method == "OPTIONS":
            method = request.headers.get("Access-Control-Request-Method", "").upper()
            headers = {h.strip().lower() for h in request.headers.get("Access-Control-Request-Headers", "").split(",") if h.strip()}
            if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"} or not headers.issubset({"accept", "content-type"}):
                return jsonify(error="CORS preflight is not allowed"), 403
        return None

    @app.after_request
    def add_cors_headers(response):
        if request.path.startswith("/api/"):
            # API responses may contain account or private social data; never cache them.
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if production and request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        origin = request.headers.get("Origin")
        if origin and request.path.startswith("/api/") and origin in cors_origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, PUT, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Accept, Content-Type"
            response.headers.add("Vary", "Origin")
        return response

    def connect_db() -> sqlite3.Connection:
        conn = sqlite3.connect(app.config["DATABASE"], timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    def init_db() -> None:
        Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
        with connect_db() as conn:
            conn.executescript(SCHEMA)
            # Expired sessions cannot authenticate, but remove their records on startup.
            conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (utc_now(),))

    @app.before_request
    def open_db() -> None:
        g.db = connect_db()

    @app.before_request
    def apply_rate_limits():
        if request.endpoint == "health" or request.method in {"GET", "HEAD", "OPTIONS"}:
            return None
        if not app.config.get("KINLOOP_RATE_LIMIT_ENABLED", True):
            return None
        now = int(datetime.now(timezone.utc).timestamp())
        if request.path == "/api/register":
            group, limit, period = "register", 8, 3600
        elif request.path == "/api/login":
            group, limit, period = "login", 12, 900
        elif request.path.startswith("/api/messages/"):
            group, limit, period = "message", 40, 60
        else:
            group, limit, period = "write", 120, 60
        window = now // period * period
        remote = request.remote_addr or "unknown"
        digest = hmac.new(str(app.config["SECRET_KEY"]).encode(), remote.encode(), hashlib.sha256).hexdigest()
        bucket = f"{group}:{digest}"
        row = db().execute("SELECT window_start, hits FROM rate_limits WHERE bucket=?", (bucket,)).fetchone()
        hits = row["hits"] + 1 if row and row["window_start"] == window else 1
        db().execute("INSERT INTO rate_limits(bucket, window_start, hits) VALUES (?, ?, ?) "
                     "ON CONFLICT(bucket) DO UPDATE SET window_start=excluded.window_start, hits=excluded.hits",
                     (bucket, window, hits))
        db().commit()
        if hits > limit:
            response = jsonify(error="Too many requests; try again later")
            response.status_code = 429
            response.headers["Retry-After"] = str(period - now % period)
            return response
        return None

    @app.teardown_appcontext
    def close_db(_error: BaseException | None = None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def db() -> sqlite3.Connection:
        return g.db

    def error(message: str, status: int):
        return jsonify(error=message), status

    def json_body() -> dict[str, Any] | None:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    def require_user() -> sqlite3.Row | None:
        user_id = session.get("user_id")
        token = session.get("session_id")
        # Legacy signed cookies only had user_id. Reject them after this upgrade.
        if not isinstance(user_id, int) or not isinstance(token, str) or not 32 <= len(token) <= 128:
            return None
        token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
        return db().execute(
            """SELECT users.* FROM users JOIN auth_sessions
               ON auth_sessions.user_id = users.id
               WHERE users.id = ? AND auth_sessions.token_hash = ? AND auth_sessions.expires_at > ?""",
            (user_id, token_hash, utc_now()),
        ).fetchone()

    def issue_session(user_id: int) -> None:
        """Create a distinct, durable revocation handle for this login/device."""
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(seconds=int(app.permanent_session_lifetime.total_seconds()))).isoformat(
            timespec="seconds").replace("+00:00", "Z")
        db().execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (utc_now(),))
        db().execute("INSERT INTO auth_sessions(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                     (hashlib.sha256(token.encode("ascii")).hexdigest(), user_id, utc_now(), expires_at))
        db().commit()
        session.clear()
        session.permanent = True
        session["user_id"] = user_id
        session["session_id"] = token

    def user_payload(user: sqlite3.Row, viewer_id: int | None = None) -> dict[str, Any]:
        counts = db().execute(
            """SELECT
                 (SELECT COUNT(*) FROM follows WHERE following_id = ?) AS followers,
                 (SELECT COUNT(*) FROM follows WHERE follower_id = ?) AS following,
                 EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?) AS is_following""",
            (user["id"], user["id"], viewer_id or -1, user["id"]),
        ).fetchone()
        return {
            "id": user["id"], "name": user["name"], "username": user["username"],
            "headline": user["headline"], "bio": user["bio"],
            "followers": counts["followers"], "following": counts["following"],
            "is_following": bool(counts["is_following"]),
        }

    def post_payload(post: sqlite3.Row, viewer_id: int | None = None) -> dict[str, Any]:
        post_id = post["id"]
        stats = db().execute(
            """SELECT
                 (SELECT COUNT(*) FROM likes WHERE post_id = ?) AS likes,
                 (SELECT COUNT(*) FROM reposts WHERE post_id = ?) AS reposts,
                 (SELECT COUNT(*) FROM replies WHERE post_id = ?) AS replies,
                 (SELECT COUNT(*) FROM post_views WHERE post_id = ?) AS views,
                 EXISTS(SELECT 1 FROM likes WHERE post_id = ? AND user_id = ?) AS liked,
                 EXISTS(SELECT 1 FROM reposts WHERE post_id = ? AND user_id = ?) AS reposted,
                 EXISTS(SELECT 1 FROM bookmarks WHERE post_id = ? AND user_id = ?) AS bookmarked""",
            (post_id, post_id, post_id, post_id, post_id, viewer_id or -1, post_id, viewer_id or -1,
             post_id, viewer_id or -1),
        ).fetchone()
        author = db().execute("SELECT * FROM users WHERE id = ?", (post["user_id"],)).fetchone()
        return {
            "id": post_id, "content": post["content"], "created_at": post["created_at"],
            "user": user_payload(author, viewer_id), "likes": stats["likes"],
            "reposts": stats["reposts"], "replies": stats["replies"], "views": stats["views"],
            "liked": bool(stats["liked"]), "reposted": bool(stats["reposted"]),
            "bookmarked": bool(stats["bookmarked"]),
        }

    def notify(recipient_id: int, actor_id: int, kind: str, post_id: int | None = None) -> None:
        if recipient_id != actor_id:
            db().execute(
                "INSERT INTO notifications(recipient_id, actor_id, kind, post_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (recipient_id, actor_id, kind, post_id, utc_now()),
            )
            db().commit()
            if kind in {"follow", "message"}:
                send_push_to_user(recipient_id, "New Kinloop activity", "Someone in your community reached out.")

    def message_payload(row: sqlite3.Row) -> dict[str, Any]:
        sender = db().execute("SELECT * FROM users WHERE id = ?", (row["sender_id"],)).fetchone()
        recipient = db().execute("SELECT * FROM users WHERE id = ?", (row["recipient_id"],)).fetchone()
        return {"id": row["id"], "sender": user_payload(sender), "recipient": user_payload(recipient),
                "content": row["content"], "created_at": row["created_at"]}

    def current_id() -> int | None:
        user = require_user()
        return user["id"] if user else None

    def token_cipher():
        key = app.config.get("KINLOOP_PUSH_TOKEN_KEY")
        if not key:
            return None
        try:
            from cryptography.fernet import Fernet
            return Fernet(key.encode("ascii"))
        except Exception as exc:
            raise RuntimeError("KINLOOP_PUSH_TOKEN_KEY is invalid") from exc

    def send_push_to_user(user_id: int, title: str, body: str, community: bool = False) -> bool:
        """Deliver only to opted-in users, with a hard cap of 3 pushes per rolling day."""
        pref = db().execute("SELECT enabled, community_updates FROM push_preferences WHERE user_id=?", (user_id,)).fetchone()
        try:
            cipher = token_cipher()
        except RuntimeError:
            logging.getLogger(__name__).warning("Kinloop push token encryption is misconfigured")
            return False
        if not pref or not pref["enabled"] or (community and not pref["community_updates"]) or not cipher:
            return False
        if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or not os.environ.get("FIREBASE_PROJECT_ID"):
            return False
        since = datetime.now(timezone.utc).timestamp() - 86400
        recent = db().execute("SELECT COUNT(*) AS n FROM push_deliveries WHERE user_id=? AND sent_at >= ?",
                              (user_id, datetime.fromtimestamp(since, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"))).fetchone()["n"]
        if recent >= 3:
            return False
        try:
            import firebase_admin
            from firebase_admin import credentials, messaging
            try:
                firebase_app = firebase_admin.get_app("kinloop")
            except ValueError:
                firebase_app = firebase_admin.initialize_app(
                    credentials.ApplicationDefault(), {"projectId": os.environ["FIREBASE_PROJECT_ID"]}, name="kinloop")
            devices = db().execute("SELECT id, token_ciphertext FROM push_devices WHERE user_id=?", (user_id,)).fetchall()
            sent = False
            for device in devices:
                try:
                    token = cipher.decrypt(device["token_ciphertext"].encode()).decode()
                    messaging.send(build_push_message(messaging, token, title, body), app=firebase_app)
                    sent = True
                except Exception:
                    # Keep provider errors/tokens out of API responses and logs.
                    logging.getLogger(__name__).warning("Kinloop push delivery failed for a device")
            if sent:
                db().execute("INSERT INTO push_deliveries(user_id, sent_at) VALUES (?, ?)", (user_id, utc_now()))
                db().commit()
            return sent
        except Exception:
            logging.getLogger(__name__).warning("Kinloop push provider unavailable or misconfigured")
            return False

    @app.get("/healthz")
    def health():
        db().execute("SELECT 1").fetchone()
        return jsonify(ok=True)

    @app.get("/")
    def index():
        index_path = BASE_DIR / "index.html"
        if not index_path.is_file():
            return error("index.html is not present yet", 404)
        return send_file(index_path)

    @app.get("/manifest.webmanifest")
    def pwa_manifest():
        path = BASE_DIR / "manifest.webmanifest"
        if not path.is_file():
            return error("PWA manifest is not present", 404)
        response = send_file(path, mimetype="application/manifest+json", max_age=0, conditional=False)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/service-worker.js")
    def pwa_service_worker():
        path = BASE_DIR / "service-worker.js"
        if not path.is_file():
            return error("PWA service worker is not present", 404)
        response = send_file(path, mimetype="application/javascript", max_age=0, conditional=False)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/icons/<icon_name>")
    def pwa_icon(icon_name: str):
        # Serve only the named app icons; never expose arbitrary filesystem paths.
        if icon_name not in {"kinloop-180.png", "kinloop-192.png", "kinloop-512.png", "kinloop-maskable-512.png"}:
            return error("Icon not found", 404)
        path = BASE_DIR / "icons" / icon_name
        if not path.is_file():
            return error("Icon not found", 404)
        response = send_file(path, mimetype="image/png", max_age=0, conditional=False)
        response.headers["Cache-Control"] = "public, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.post("/api/register")
    def register():
        data = json_body()
        if data is None:
            return error("Expected a JSON object", 400)
        name = data.get("name")
        username = data.get("username")
        email = data.get("email")
        password = data.get("password")
        if not all(isinstance(x, str) for x in (name, username, email, password)):
            return error("name, username, email and password are required", 400)
        invite_code = data.get("invite_code", "")
        if app.config.get("KINLOOP_REQUIRE_INVITE"):
            configured = {code.strip() for code in str(app.config["KINLOOP_INVITE_CODES"]).split(",") if code.strip()}
            if not isinstance(invite_code, str) or not invite_code.strip() or not any(
                    hmac.compare_digest(invite_code.strip(), code) for code in configured):
                return error("A valid unused invite code is required", 403)
            invite_hash = hashlib.sha256(invite_code.strip().encode()).hexdigest()
        else:
            invite_hash = None
        name, username, email = name.strip(), username.strip(), email.strip().lower()
        if not name or len(name) > 80:
            return error("Name must be 1–80 characters", 400)
        if not USERNAME_RE.fullmatch(username):
            return error("Username must be 3–30 letters, numbers or underscores", 400)
        if len(email) > 254 or not EMAIL_RE.fullmatch(email):
            return error("Enter a valid email address", 400)
        if len(password) < 8 or len(password) > 128:
            return error("Password must be 8–128 characters", 400)
        try:
            if invite_hash:
                db().execute("BEGIN IMMEDIATE")
                used = db().execute("SELECT 1 FROM used_invites WHERE code_hash=?", (invite_hash,)).fetchone()
                if used:
                    db().rollback()
                    return error("A valid unused invite code is required", 403)
            cur = db().execute(
                "INSERT INTO users(name, username, email, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, username, email, generate_password_hash(password), utc_now()),
            )
            if invite_hash:
                db().execute("INSERT INTO used_invites(code_hash, user_id, used_at) VALUES (?, ?, ?)",
                             (invite_hash, cur.lastrowid, utc_now()))
            db().commit()
        except sqlite3.IntegrityError:
            db().rollback()
            return error("Email or username is already registered", 409)
        issue_session(cur.lastrowid)
        created = db().execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(user=user_payload(created, created["id"])), 201

    @app.post("/api/login")
    def login():
        data = json_body()
        if data is None or not isinstance(data.get("email"), str) or not isinstance(data.get("password"), str):
            return error("Email and password are required", 400)
        user = db().execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (data["email"].strip(),)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], data["password"]):
            return error("Invalid email or password", 401)
        issue_session(user["id"])
        return jsonify(user=user_payload(user, user["id"]))

    @app.post("/api/logout")
    def logout():
        user = require_user()
        if user is not None:
            token = session.get("session_id")
            if isinstance(token, str):
                token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
                db().execute("DELETE FROM auth_sessions WHERE token_hash=? AND user_id=?", (token_hash, user["id"]))
            # A shared device must not continue receiving one account's alerts after logout.
            db().execute("DELETE FROM push_devices WHERE user_id=?", (user["id"],))
            db().commit()
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/me")
    def me():
        user = require_user()
        return jsonify(user=user_payload(user, user["id"]) if user else None)

    @app.patch("/api/me")
    def update_me():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        data = json_body()
        if data is None:
            return error("Expected a JSON object", 400)
        allowed = {"name": (80, True), "headline": (160, False), "bio": (1000, False)}
        updates: dict[str, str] = {}
        for key, (max_len, required) in allowed.items():
            if key in data:
                val = data[key]
                if not isinstance(val, str) or (required and not val.strip()) or len(val.strip()) > max_len:
                    return error(f"{key} must be a valid string of at most {max_len} characters", 400)
                updates[key] = val.strip()
        if not updates:
            return error("No editable profile fields supplied", 400)
        assignments = ", ".join(f"{key} = ?" for key in updates)
        db().execute(f"UPDATE users SET {assignments} WHERE id = ?", (*updates.values(), user["id"]))
        db().commit()
        user = db().execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        return jsonify(user=user_payload(user, user["id"]))

    @app.get("/api/push/preferences")
    def get_push_preferences():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        row = db().execute("SELECT enabled, community_updates FROM push_preferences WHERE user_id=?", (user["id"],)).fetchone()
        return jsonify(enabled=bool(row["enabled"]) if row else False,
                       community_updates=bool(row["community_updates"]) if row else True,
                       ready=bool(app.config.get("KINLOOP_PUSH_TOKEN_KEY") and os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") and os.environ.get("FIREBASE_PROJECT_ID")))

    @app.put("/api/push/preferences")
    def put_push_preferences():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        data = json_body()
        if data is None or set(data) - {"enabled", "community_updates"}:
            return error("Expected enabled and optional community_updates booleans", 400)
        enabled = data.get("enabled")
        community = data.get("community_updates", True)
        if not isinstance(enabled, bool) or not isinstance(community, bool):
            return error("Preferences must be booleans", 400)
        db().execute("INSERT INTO push_preferences(user_id, enabled, community_updates, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled, community_updates=excluded.community_updates, updated_at=excluded.updated_at",
                     (user["id"], int(enabled), int(community), utc_now()))
        if not enabled:
            db().execute("DELETE FROM push_devices WHERE user_id=?", (user["id"],))
        db().commit()
        return jsonify(enabled=enabled, community_updates=community)

    @app.post("/api/push/device")
    def register_push_device():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        pref = db().execute("SELECT enabled FROM push_preferences WHERE user_id=?", (user["id"],)).fetchone()
        if not pref or not pref["enabled"]:
            return error("Enable push notifications first", 403)
        data = json_body()
        token = data.get("token") if data else None
        platform = data.get("platform") if data else None
        if not isinstance(token, str) or not 20 <= len(token) <= 4096 or platform not in {"ios", "android"}:
            return error("A valid device token and ios/android platform are required", 400)
        try:
            cipher = token_cipher()
        except RuntimeError:
            return error("Push token encryption is not configured on this server", 503)
        if cipher is None:
            return error("Push token encryption is not configured on this server", 503)
        digest = hashlib.sha256(token.encode()).hexdigest()
        encrypted = cipher.encrypt(token.encode()).decode()
        db().execute("INSERT INTO push_devices(user_id, token_hash, token_ciphertext, platform, updated_at) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(token_hash) DO UPDATE SET user_id=excluded.user_id, token_ciphertext=excluded.token_ciphertext, platform=excluded.platform, updated_at=excluded.updated_at",
                     (user["id"], digest, encrypted, platform, utc_now()))
        db().commit()
        return jsonify(ok=True), 201

    @app.delete("/api/push/device")
    def remove_push_device():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        data = json_body() or {}
        token = data.get("token")
        if token is not None and (not isinstance(token, str) or len(token) > 4096):
            return error("Invalid device token", 400)
        if token:
            db().execute("DELETE FROM push_devices WHERE user_id=? AND token_hash=?",
                         (user["id"], hashlib.sha256(token.encode()).hexdigest()))
        else:
            db().execute("DELETE FROM push_devices WHERE user_id=?", (user["id"],))
        db().commit()
        return jsonify(ok=True)

    @app.post("/api/admin/push/community")
    def send_community_push():
        secret = app.config.get("KINLOOP_PUSH_ADMIN_TOKEN")
        supplied = request.headers.get("Authorization", "")
        if not secret or not hmac.compare_digest(supplied, "Bearer " + secret):
            return error("Not found", 404)
        data = json_body()
        user_id, message = (data or {}).get("user_id"), (data or {}).get("message")
        if not isinstance(user_id, int) or user_id < 1 or not isinstance(message, str) or not 1 <= len(message.strip()) <= 140:
            return error("user_id and a 1–140 character message are required", 400)
        sent = send_push_to_user(user_id, "A Kinloop community invite", message.strip(), community=True)
        return (jsonify(sent=True), 200) if sent else (jsonify(sent=False, reason="not opted in, no active device, daily limit reached, or provider unavailable"), 202)

    @app.get("/api/feed")
    def feed():
        viewer = current_id()
        events = db().execute(
            """SELECT post_id, created_at, user_id AS actor_id, 1 AS is_repost
                 FROM reposts
               UNION ALL
               SELECT id AS post_id, created_at, user_id AS actor_id, 0 AS is_repost
                 FROM posts
               ORDER BY created_at DESC, post_id DESC LIMIT 100"""
        ).fetchall()
        posts = []
        for event in events:
            post = db().execute("SELECT * FROM posts WHERE id = ?", (event["post_id"],)).fetchone()
            if post is None:
                continue
            payload = post_payload(post, viewer)
            if event["is_repost"]:
                reposter = db().execute("SELECT * FROM users WHERE id = ?", (event["actor_id"],)).fetchone()
                payload["reposted_by"] = user_payload(reposter, viewer)
            posts.append(payload)
        return jsonify(posts=posts)

    @app.post("/api/posts")
    def create_post():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        data = json_body()
        content = data.get("content") if data else None
        if not isinstance(content, str) or not content.strip() or len(content.strip()) > 5000:
            return error("Post content must be 1–5000 characters", 400)
        cur = db().execute("INSERT INTO posts(user_id, content, created_at) VALUES (?, ?, ?)", (user["id"], content.strip(), utc_now()))
        db().commit()
        post = db().execute("SELECT * FROM posts WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(post=post_payload(post, user["id"])), 201

    def post_for_id(raw_id: str) -> sqlite3.Row | None:
        if not raw_id.isdigit():
            return None
        return db().execute("SELECT * FROM posts WHERE id = ?", (int(raw_id),)).fetchone()

    @app.post("/api/posts/<post_id>/view")
    def record_post_view(post_id: str):
        """Count one view per authenticated account and post, across sessions."""
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        inserted = db().execute(
            "INSERT OR IGNORE INTO post_views(viewer_id, post_id, viewed_at) VALUES (?, ?, ?)",
            (user["id"], post["id"], utc_now()),
        ).rowcount == 1
        views = db().execute("SELECT COUNT(*) FROM post_views WHERE post_id = ?", (post["id"],)).fetchone()[0]
        db().commit()
        return jsonify(views=views, recorded=inserted)

    @app.post("/api/posts/<post_id>/like")
    def toggle_like(post_id: str):
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        existing = db().execute("SELECT 1 FROM likes WHERE user_id = ? AND post_id = ?", (user["id"], post["id"])).fetchone()
        if existing:
            db().execute("DELETE FROM likes WHERE user_id = ? AND post_id = ?", (user["id"], post["id"]))
            liked = False
        else:
            db().execute("INSERT INTO likes(user_id, post_id, created_at) VALUES (?, ?, ?)", (user["id"], post["id"], utc_now()))
            notify(post["user_id"], user["id"], "like", post["id"])
            liked = True
        db().commit()
        return jsonify(post=post_payload(post, user["id"]), liked=liked)

    @app.post("/api/posts/<post_id>/repost")
    def toggle_repost(post_id: str):
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        existing = db().execute("SELECT 1 FROM reposts WHERE user_id = ? AND post_id = ?", (user["id"], post["id"])).fetchone()
        if existing:
            db().execute("DELETE FROM reposts WHERE user_id = ? AND post_id = ?", (user["id"], post["id"]))
            reposted = False
        else:
            db().execute("INSERT INTO reposts(user_id, post_id, created_at) VALUES (?, ?, ?)", (user["id"], post["id"], utc_now()))
            reposted = True
        db().commit()
        return jsonify(post=post_payload(post, user["id"]), reposted=reposted)

    @app.post("/api/posts/<post_id>/replies")
    def create_reply(post_id: str):
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        data = json_body()
        content = data.get("content") if data else None
        if not isinstance(content, str) or not content.strip() or len(content.strip()) > 2000:
            return error("Reply content must be 1–2000 characters", 400)
        cur = db().execute("INSERT INTO replies(user_id, post_id, content, created_at) VALUES (?, ?, ?, ?)", (user["id"], post["id"], content.strip(), utc_now()))
        notify(post["user_id"], user["id"], "reply", post["id"])
        db().commit()
        row = db().execute("SELECT * FROM replies WHERE id = ?", (cur.lastrowid,)).fetchone()
        reply = {"id": row["id"], "content": row["content"], "created_at": row["created_at"],
                 "user": user_payload(user, user["id"])}
        return jsonify(reply=reply), 201

    @app.get("/api/posts/<post_id>/replies")
    def get_replies(post_id: str):
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        viewer = current_id()
        rows = db().execute("SELECT * FROM replies WHERE post_id = ? ORDER BY created_at, id", (post["id"],)).fetchall()
        replies = []
        for row in rows:
            author = db().execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
            replies.append({"id": row["id"], "content": row["content"], "created_at": row["created_at"], "user": user_payload(author, viewer)})
        return jsonify(replies=replies)

    @app.get("/api/users")
    def search_users():
        query = request.args.get("q", "").strip()
        viewer = current_id()
        if len(query) > 100:
            return error("Search query must be at most 100 characters", 400)
        if query:
            rows = db().execute("SELECT * FROM users WHERE username LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' ORDER BY username LIMIT 50",
                                (f"%{query.replace('%', r'\%').replace('_', r'\_')}%", f"%{query.replace('%', r'\%').replace('_', r'\_')}%" )).fetchall()
        else:
            rows = db().execute("SELECT * FROM users ORDER BY created_at DESC, id DESC LIMIT 50").fetchall()
        return jsonify(users=[user_payload(row, viewer) for row in rows])

    @app.get("/api/users/<username>")
    def get_user(username: str):
        user = db().execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        if user is None:
            return error("User not found", 404)
        viewer = current_id()
        rows = db().execute("SELECT * FROM posts WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 100", (user["id"],)).fetchall()
        return jsonify(user=user_payload(user, viewer), posts=[post_payload(row, viewer) for row in rows])

    @app.post("/api/users/<username>/follow")
    def toggle_follow(username: str):
        viewer = require_user()
        if viewer is None:
            return error("Authentication required", 401)
        target = db().execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        if target is None:
            return error("User not found", 404)
        if target["id"] == viewer["id"]:
            return error("You cannot follow yourself", 400)
        exists = db().execute("SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (viewer["id"], target["id"])).fetchone()
        if exists:
            db().execute("DELETE FROM follows WHERE follower_id = ? AND following_id = ?", (viewer["id"], target["id"]))
            following = False
        else:
            db().execute("INSERT INTO follows(follower_id, following_id, created_at) VALUES (?, ?, ?)", (viewer["id"], target["id"], utc_now()))
            notify(target["id"], viewer["id"], "follow")
            following = True
        db().commit()
        target = db().execute("SELECT * FROM users WHERE id = ?", (target["id"],)).fetchone()
        return jsonify(user=user_payload(target, viewer["id"]), following=following)


    @app.post("/api/posts/<post_id>/bookmark")
    def toggle_bookmark(post_id: str):
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        post = post_for_id(post_id)
        if post is None:
            return error("Post not found", 404)
        existing = db().execute("SELECT 1 FROM bookmarks WHERE user_id = ? AND post_id = ?", (user["id"], post["id"])).fetchone()
        if existing:
            db().execute("DELETE FROM bookmarks WHERE user_id = ? AND post_id = ?", (user["id"], post["id"]))
            bookmarked = False
        else:
            db().execute("INSERT INTO bookmarks(user_id, post_id, created_at) VALUES (?, ?, ?)", (user["id"], post["id"], utc_now()))
            bookmarked = True
        db().commit()
        return jsonify(post=post_payload(post, user["id"]), bookmarked=bookmarked)

    @app.get("/api/bookmarks")
    def get_bookmarks():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        rows = db().execute(
            "SELECT posts.* FROM posts JOIN bookmarks ON bookmarks.post_id = posts.id "
            "WHERE bookmarks.user_id = ? ORDER BY bookmarks.created_at DESC, posts.id DESC",
            (user["id"],),
        ).fetchall()
        return jsonify(posts=[post_payload(row, user["id"]) for row in rows])

    @app.get("/api/messages")
    def get_conversations():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        rows = db().execute(
            """SELECT m.*, CASE WHEN m.sender_id = ? THEN m.recipient_id ELSE m.sender_id END AS other_id
                 FROM messages m WHERE m.sender_id = ? OR m.recipient_id = ?
                 ORDER BY m.created_at DESC, m.id DESC""",
            (user["id"], user["id"], user["id"]),
        ).fetchall()
        latest = {}
        for row in rows:
            if row["other_id"] not in latest:
                latest[row["other_id"]] = row
        conversations = []
        for other_id, row in latest.items():
            other = db().execute("SELECT * FROM users WHERE id = ?", (other_id,)).fetchone()
            conversations.append({"user": user_payload(other, user["id"]), "last_message": row["content"],
                                  "created_at": row["created_at"]})
        return jsonify(conversations=conversations)

    @app.route("/api/messages/<username>", methods=["GET", "POST"])
    def direct_messages(username: str):
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        other = db().execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        if other is None:
            return error("User not found", 404)
        if other["id"] == user["id"]:
            return error("You cannot message yourself", 400)
        if request.method == "GET":
            rows = db().execute(
                """SELECT * FROM messages WHERE
                     (sender_id = ? AND recipient_id = ?) OR (sender_id = ? AND recipient_id = ?)
                   ORDER BY created_at, id""",
                (user["id"], other["id"], other["id"], user["id"]),
            ).fetchall()
            return jsonify(messages=[message_payload(row) for row in rows])
        data = json_body()
        content = data.get("content") if data else None
        if not isinstance(content, str) or not content.strip() or len(content.strip()) > 5000:
            return error("Message content must be 1–5000 characters", 400)
        cur = db().execute(
            "INSERT INTO messages(sender_id, recipient_id, content, created_at) VALUES (?, ?, ?, ?)",
            (user["id"], other["id"], content.strip(), utc_now()),
        )
        notify(other["id"], user["id"], "message")
        db().commit()
        row = db().execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(ok=True, message=message_payload(row)), 201

    @app.get("/api/notifications")
    def get_notifications():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        rows = db().execute("SELECT * FROM notifications WHERE recipient_id = ? ORDER BY created_at DESC, id DESC LIMIT 100",
                            (user["id"],)).fetchall()
        notifications = []
        for row in rows:
            actor = db().execute("SELECT * FROM users WHERE id = ?", (row["actor_id"],)).fetchone()
            notifications.append({"id": row["id"], "actor": user_payload(actor, user["id"]), "kind": row["kind"],
                                  "post_id": row["post_id"], "created_at": row["created_at"], "read": bool(row["read"])})
        return jsonify(notifications=notifications)

    @app.post("/api/notifications/read")
    def mark_notifications_read():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        cur = db().execute("UPDATE notifications SET read = 1 WHERE recipient_id = ? AND read = 0", (user["id"],))
        db().commit()
        return jsonify(ok=True, updated=cur.rowcount)

    def job_payload(row: sqlite3.Row) -> dict[str, Any]:
        author = db().execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        return {"id": row["id"], "title": row["title"], "company": row["company"], "location": row["location"],
                "description": row["description"], "url": row["url"], "created_at": row["created_at"],
                "user": user_payload(author)}

    @app.get("/api/jobs")
    def get_jobs():
        rows = db().execute("SELECT * FROM jobs ORDER BY created_at DESC, id DESC LIMIT 100").fetchall()
        return jsonify(jobs=[job_payload(row) for row in rows])

    @app.post("/api/jobs")
    def create_job():
        user = require_user()
        if user is None:
            return error("Authentication required", 401)
        data = json_body()
        if data is None:
            return error("Expected a JSON object", 400)
        limits = {"title": 150, "company": 150, "location": 150, "description": 5000}
        values = {}
        for field, max_len in limits.items():
            value = data.get(field)
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_len:
                return error(f"{field} must be 1–{max_len} characters", 400)
            values[field] = value.strip()
        url = data.get("url", "")
        if not isinstance(url, str) or len(url.strip()) > 2048:
            return error("url must be a valid http(s) URL or blank", 400)
        url = url.strip()
        if url:
            try:
                parsed = urlparse(url)
                hostname = parsed.hostname
                parsed.port  # Access validates malformed or out-of-range ports.
            except ValueError:
                return error("url must be a valid http(s) URL or blank", 400)
            if (parsed.scheme.lower() not in {"http", "https"} or not hostname
                    or any(char.isspace() for char in url)):
                return error("url must be a valid http(s) URL or blank", 400)
        cur = db().execute(
            "INSERT INTO jobs(user_id, title, company, location, description, url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user["id"], values["title"], values["company"], values["location"], values["description"], url, utc_now()),
        )
        db().commit()
        row = db().execute("SELECT * FROM jobs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(job=job_payload(row)), 201

    @app.errorhandler(413)
    def too_large(_exc):
        return error("Request body is too large", 413)

    init_db()
    if app.config["DATABASE"] != ":memory:":
        try:
            os.chmod(app.config["DATABASE"], 0o600)
        except OSError:
            if production:
                raise
    return app


app = create_app()

if __name__ == "__main__":
    # Local development only; use a production WSGI server for deployment.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
