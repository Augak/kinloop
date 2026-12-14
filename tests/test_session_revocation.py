import sqlite3
import tempfile
import unittest
from pathlib import Path

from server import create_app


class SessionRevocationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "sessions.sqlite3")
        self.config = {"TESTING": True, "DATABASE": self.db_path,
                       "SECRET_KEY": "session-test-secret-key-that-is-long-enough"}
        self.app = create_app(self.config)
        self.client = self.app.test_client()
        result = self.client.post("/api/register", json={
            "name": "Session User", "username": "session_user",
            "email": "session@example.test", "password": "correct-horse-battery",
        })
        self.assertEqual(result.status_code, 201, result.get_json())

    def tearDown(self):
        self.temp.cleanup()

    def test_logout_revokes_copied_cookie_and_survives_app_restart(self):
        copied_cookie = self.client.get_cookie("session").value
        replay = self.app.test_client()
        replay.set_cookie("session", copied_cookie)
        self.assertIsNotNone(replay.get("/api/me").get_json()["user"])

        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertIsNone(replay.get("/api/me").get_json()["user"])
        self.assertEqual(replay.get("/api/push/preferences").status_code, 401)
        restarted_app = create_app(self.config)
        after_restart = restarted_app.test_client()
        after_restart.set_cookie("session", copied_cookie)
        self.assertIsNone(after_restart.get("/api/me").get_json()["user"])
        self.assertEqual(after_restart.get("/api/push/preferences").status_code, 401)

    def test_logout_does_not_revoke_another_login(self):
        other_device = self.app.test_client()
        logged_in = other_device.post("/api/login", json={
            "email": "session@example.test", "password": "correct-horse-battery",
        })
        self.assertEqual(logged_in.status_code, 200)
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertIsNotNone(other_device.get("/api/me").get_json()["user"])

    def test_legacy_cookie_fails_closed(self):
        serializer = self.app.session_interface.get_signing_serializer(self.app)
        old_cookie = serializer.dumps({"user_id": 1, "_permanent": True})
        legacy_client = self.app.test_client()
        legacy_client.set_cookie("session", old_cookie)
        response = legacy_client.get("/api/push/preferences")
        self.assertEqual(response.status_code, 401)

    def test_expired_sessions_are_rejected_and_cleaned_on_startup(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE auth_sessions SET expires_at='2000-01-01T00:00:00Z'")
        self.assertIsNone(self.client.get("/api/me").get_json()["user"])
        create_app(self.config)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0], 0)

    def test_existing_database_migration_creates_session_table(self):
        # Drop only the new table to represent a pre-upgrade SQLite database.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DROP TABLE auth_sessions")
        create_app(self.config)
        with sqlite3.connect(self.db_path) as conn:
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("auth_sessions", names)


if __name__ == "__main__":
    unittest.main()
