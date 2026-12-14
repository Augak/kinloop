import sqlite3
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

from types import SimpleNamespace

from server import build_push_message, create_app


class PushPayloadTests(unittest.TestCase):
    def test_alert_payload_uses_background_display_configuration_for_both_platforms(self):
        def value(**kwargs):
            return SimpleNamespace(**kwargs)

        messaging = SimpleNamespace(
            Message=value,
            Notification=value,
            AndroidConfig=value,
            AndroidNotification=value,
            APNSConfig=value,
            APNSPayload=value,
            Aps=value,
        )
        message = build_push_message(messaging, "device-token", "Kinloop activity", "A new message")
        self.assertEqual(message.token, "device-token")
        self.assertEqual((message.notification.title, message.notification.body), ("Kinloop activity", "A new message"))
        self.assertEqual(message.android.priority, "high")
        self.assertEqual(message.android.notification.channel_id, "kinloop_activity")
        self.assertEqual(message.apns.headers["apns-push-type"], "alert")
        self.assertEqual(message.apns.headers["apns-priority"], "10")
        self.assertEqual(message.apns.payload.aps.sound, "default")
        self.assertFalse(hasattr(message.apns.payload.aps, "content_available"))


class PushApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "push.sqlite3")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-secret-key-that-is-long-enough",
            "KINLOOP_PUSH_TOKEN_KEY": Fernet.generate_key().decode(),
            "KINLOOP_PUSH_ADMIN_TOKEN": "test-admin-secret",
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def register(self):
        response = self.client.post("/api/register", json={
            "name": "Push User", "username": "push_user", "email": "push@example.test",
            "password": "correct-horse-battery",
        })
        self.assertEqual(response.status_code, 201)
        return response.get_json()["user"]

    def test_registration_requires_auth_and_opt_in_and_keeps_token_encrypted(self):
        token = "fcm-device-token-" + "x" * 40
        self.assertEqual(self.client.get("/api/push/preferences").status_code, 401)
        self.assertEqual(self.client.post("/api/push/device", json={"token": token, "platform": "android"}).status_code, 401)
        self.register()
        prefs = self.client.get("/api/push/preferences").get_json()
        self.assertFalse(prefs["enabled"])
        self.assertFalse(prefs["ready"])
        denied = self.client.post("/api/push/device", json={"token": token, "platform": "android"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.put("/api/push/preferences", json={"enabled": True, "community_updates": True}).status_code, 200)
        saved = self.client.post("/api/push/device", json={"token": token, "platform": "android"})
        self.assertEqual(saved.status_code, 201, saved.get_json())
        self.assertNotIn(token, str(saved.get_json()))
        with sqlite3.connect(self.db_path) as conn:
            encrypted = conn.execute("SELECT token_ciphertext FROM push_devices").fetchone()[0]
        self.assertNotEqual(encrypted, token)
        self.assertNotIn(token, encrypted)

    def test_opt_out_and_logout_remove_server_token(self):
        self.register()
        self.client.put("/api/push/preferences", json={"enabled": True})
        self.client.post("/api/push/device", json={"token": "fcm-device-token-" + "y" * 40, "platform": "ios"})
        self.assertEqual(self.client.put("/api/push/preferences", json={"enabled": False}).get_json()["enabled"], False)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM push_devices").fetchone()[0], 0)
        self.client.put("/api/push/preferences", json={"enabled": True})
        self.client.post("/api/push/device", json={"token": "fcm-device-token-" + "z" * 40, "platform": "ios"})
        self.client.post("/api/logout")
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM push_devices").fetchone()[0], 0)

    def test_admin_community_send_requires_secret_and_opt_in(self):
        self.assertEqual(self.client.post("/api/admin/push/community", json={"user_id": 1, "message": "Join me"}).status_code, 404)
        self.register()
        self.client.put("/api/push/preferences", json={"enabled": True, "community_updates": True})
        headers = {"Authorization": "Bearer test-admin-secret"}
        result = self.client.post("/api/admin/push/community", json={"user_id": 1, "message": "Hey, do this with me."}, headers=headers)
        self.assertEqual(result.status_code, 202)  # Deliberately no Firebase credentials in tests.
        self.client.put("/api/push/preferences", json={"enabled": True, "community_updates": False})
        result = self.client.post("/api/admin/push/community", json={"user_id": 1, "message": "Join me"}, headers=headers)
        self.assertEqual(result.status_code, 202)
        self.assertFalse(result.get_json()["sent"])

    def test_preferences_validate_unknown_fields_and_types(self):
        self.register()
        self.assertEqual(self.client.put("/api/push/preferences", json={"enabled": "yes"}).status_code, 400)
        self.assertEqual(self.client.put("/api/push/preferences", json={"enabled": True, "quiet_hours": True}).status_code, 400)
        self.assertEqual(self.client.post("/api/push/device", json={"token": "too-short", "platform": "web"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
