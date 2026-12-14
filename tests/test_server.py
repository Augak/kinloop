import tempfile
import unittest
from pathlib import Path

from server import create_app


class SocialApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "test.sqlite3")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-secret-key-that-is-long-enough",
            "SESSION_COOKIE_SECURE": False,
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def register(self, client, name, username, email):
        response = client.post("/api/register", json={
            "name": name, "username": username, "email": email,
            "password": "correct-horse-battery",
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["user"]

    def test_end_to_end_social_features_and_persistence(self):
        alice = self.register(self.client, "Alice Example", "alice_1", "alice@example.com")
        self.assertEqual(set(alice), {"id", "name", "username", "headline", "bio", "followers", "following", "is_following"})
        post_response = self.client.post("/api/posts", json={"content": "A real first post"})
        self.assertEqual(post_response.status_code, 201)
        post = post_response.get_json()["post"]
        self.assertEqual(post["content"], "A real first post")

        bob_client = self.app.test_client()
        bob = self.register(bob_client, "Bob Example", "bob_2", "bob@example.com")
        self.assertEqual(bob_client.post(f"/api/posts/{post['id']}/like").status_code, 200)
        liked_post = bob_client.post(f"/api/posts/{post['id']}/like").get_json()["post"]
        self.assertEqual(liked_post["likes"], 0)  # toggle removes the like
        liked_post = bob_client.post(f"/api/posts/{post['id']}/like").get_json()["post"]
        self.assertTrue(liked_post["liked"])
        self.assertEqual(liked_post["likes"], 1)

        repost = bob_client.post(f"/api/posts/{post['id']}/repost").get_json()
        self.assertTrue(repost["reposted"])
        self.assertEqual(repost["post"]["reposts"], 1)
        reply_response = bob_client.post(f"/api/posts/{post['id']}/replies", json={"content": "Good point."})
        self.assertEqual(reply_response.status_code, 201)
        replies = self.client.get(f"/api/posts/{post['id']}/replies").get_json()["replies"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["content"], "Good point.")

        follow = bob_client.post("/api/users/alice_1/follow").get_json()
        self.assertTrue(follow["following"])
        self.assertTrue(follow["user"]["is_following"])
        self.assertEqual(follow["user"]["followers"], 1)
        profile = self.client.get("/api/users/bob_2").get_json()["user"]
        self.assertEqual(profile["following"], 1)
        self.assertEqual(self.client.get("/api/users?q=alice").get_json()["users"][0]["username"], "alice_1")

        updated = self.client.patch("/api/me", json={"headline": "Building things", "bio": "Hi"}).get_json()["user"]
        self.assertEqual(updated["headline"], "Building things")
        self.assertEqual(updated["bio"], "Hi")
        self.assertEqual(len(self.client.get("/api/feed").get_json()["posts"]), 2)  # original plus Bob's repost

        # Recreate the app against the same SQLite file: users and content persist.
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret-key-that-is-long-enough"})
        login_client = restarted.test_client()
        login = login_client.post("/api/login", json={"email": "alice@example.com", "password": "correct-horse-battery"})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login_client.get("/api/me").get_json()["user"]["headline"], "Building things")
        persisted_post = login_client.get("/api/feed").get_json()["posts"][0]
        self.assertEqual(persisted_post["likes"], 1)
        self.assertEqual(persisted_post["reposts"], 1)
        self.assertEqual(persisted_post["replies"], 1)

    def test_mobile_cors_secure_session_and_preflight(self):
        origin = "capacitor://localhost"
        mobile = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-secret-key-that-is-long-enough",
            "SESSION_COOKIE_SECURE": True,
            "KINLOOP_MOBILE_CORS": True,
            "KINLOOP_CORS_ORIGINS": [origin, "http://localhost"],
        })
        client = mobile.test_client()
        https = {"base_url": "https://localhost"}
        preflight = client.options("/api/register", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        }, **https)
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers["Access-Control-Allow-Origin"], origin)
        self.assertEqual(preflight.headers["Access-Control-Allow-Credentials"], "true")
        self.assertIn("Origin", preflight.headers["Vary"])

        registered = client.post("/api/register", json={
            "name": "Mobile User", "username": "mobile_1", "email": "mobile@example.com",
            "password": "correct-horse-battery",
        }, headers={"Origin": origin}, **https)
        self.assertEqual(registered.status_code, 201, registered.get_json())
        cookie = registered.headers["Set-Cookie"]
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=None", cookie)
        current = client.get("/api/me", headers={"Origin": origin}, **https)
        self.assertEqual(current.get_json()["user"]["username"], "mobile_1")
        self.assertEqual(current.headers["Access-Control-Allow-Origin"], origin)

        forbidden = client.get("/api/me", headers={"Origin": "https://attacker.example"}, **https)
        self.assertEqual(forbidden.status_code, 403)
        insecure = client.get("/api/me", headers={"Origin": origin}, base_url="http://localhost")
        self.assertEqual(insecure.status_code, 400)

    def test_mobile_cors_fails_closed_without_secure_cookie_and_rejects_wildcard(self):
        with self.assertRaisesRegex(ValueError, "SESSION_COOKIE_SECURE"):
            create_app({"KINLOOP_MOBILE_CORS": True, "KINLOOP_CORS_ORIGINS": "capacitor://localhost"})
        with self.assertRaisesRegex(ValueError, "Invalid CORS origin"):
            create_app({"KINLOOP_CORS_ORIGINS": "*"})

    def test_auth_validation_logout_and_duplicate_accounts(self):
        self.assertEqual(self.client.post("/api/posts", json={"content": "no"}).status_code, 401)
        self.assertEqual(self.client.get("/api/me").get_json(), {"user": None})
        self.assertEqual(self.client.post("/api/register", json={"name": "A", "username": "x", "email": "bad", "password": "short"}).status_code, 400)
        self.register(self.client, "Alice", "alice_1", "alice@example.com")
        duplicate = self.client.post("/api/register", json={"name": "Other", "username": "alice_1", "email": "other@example.com", "password": "correct-horse-battery"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertIsNone(self.client.get("/api/me").get_json()["user"])
        bad_login = self.client.post("/api/login", json={"email": "alice@example.com", "password": "wrong-password"})
        self.assertEqual(bad_login.status_code, 401)


    def test_bookmarks_are_private_toggleable_and_persisted(self):
        self.assertEqual(self.client.get("/api/bookmarks").status_code, 401)
        alice = self.register(self.client, "Alice", "alice_1", "alice@example.com")
        post = self.client.post("/api/posts", json={"content": "Save this"}).get_json()["post"]
        bob_client = self.app.test_client()
        self.register(bob_client, "Bob", "bob_2", "bob@example.com")
        self.assertEqual(bob_client.post(f"/api/posts/{post['id']}/bookmark").status_code, 200)
        self.assertEqual(self.client.get("/api/bookmarks").get_json()["posts"], [])
        saved = bob_client.post(f"/api/posts/{post['id']}/bookmark").get_json()
        self.assertFalse(saved["bookmarked"])
        saved = bob_client.post(f"/api/posts/{post['id']}/bookmark").get_json()
        self.assertTrue(saved["post"]["bookmarked"])
        self.assertEqual(bob_client.get("/api/bookmarks").get_json()["posts"][0]["content"], "Save this")
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret-key-that-is-long-enough"})
        login_client = restarted.test_client()
        login_client.post("/api/login", json={"email": "bob@example.com", "password": "correct-horse-battery"})
        self.assertTrue(login_client.get("/api/feed").get_json()["posts"][0]["bookmarked"])

    def test_messages_conversations_privacy_and_notification_persistence(self):
        self.assertEqual(self.client.get("/api/messages").status_code, 401)
        self.register(self.client, "Alice", "alice_1", "alice@example.com")
        bob_client = self.app.test_client()
        self.register(bob_client, "Bob", "bob_2", "bob@example.com")
        charlie_client = self.app.test_client()
        self.register(charlie_client, "Charlie", "charlie_3", "charlie@example.com")
        sent = bob_client.post("/api/messages/alice_1", json={"content": "Hello Alice"})
        self.assertEqual(sent.status_code, 201, sent.get_json())
        self.assertEqual(sent.get_json()["message"]["sender"]["username"], "bob_2")
        self.assertEqual(self.client.get("/api/messages/bob_2").get_json()["messages"][0]["content"], "Hello Alice")
        self.assertEqual(bob_client.get("/api/messages").get_json()["conversations"][0]["last_message"], "Hello Alice")
        self.assertEqual(charlie_client.get("/api/messages/alice_1").get_json()["messages"], [])
        self.assertEqual(charlie_client.post("/api/messages/missing", json={"content": "Hi"}).status_code, 404)
        self.assertEqual(bob_client.post("/api/messages/bob_2", json={"content": "self"}).status_code, 400)
        notifications = self.client.get("/api/notifications").get_json()["notifications"]
        self.assertEqual(len(notifications), 1)
        self.assertEqual((notifications[0]["kind"], notifications[0]["actor"]["username"], notifications[0]["post_id"]),
                         ("message", "bob_2", None))
        self.assertFalse(notifications[0]["read"])
        self.assertEqual(self.client.post("/api/notifications/read").get_json()["ok"], True)
        self.assertTrue(self.client.get("/api/notifications").get_json()["notifications"][0]["read"])
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret-key-that-is-long-enough"})
        login_client = restarted.test_client()
        login_client.post("/api/login", json={"email": "alice@example.com", "password": "correct-horse-battery"})
        self.assertEqual(login_client.get("/api/messages/bob_2").get_json()["messages"][0]["content"], "Hello Alice")

    def test_notifications_for_social_actions_and_reposts_in_feed(self):
        self.register(self.client, "Alice", "alice_1", "alice@example.com")
        post = self.client.post("/api/posts", json={"content": "Original"}).get_json()["post"]
        bob_client = self.app.test_client()
        self.register(bob_client, "Bob", "bob_2", "bob@example.com")
        bob_client.post(f"/api/posts/{post['id']}/like")
        bob_client.post(f"/api/posts/{post['id']}/replies", json={"content": "Reply"})
        bob_client.post("/api/users/alice_1/follow")
        bob_client.post(f"/api/posts/{post['id']}/repost")
        notifications = self.client.get("/api/notifications").get_json()["notifications"]
        self.assertEqual({item["kind"] for item in notifications}, {"like", "reply", "follow"})
        self.assertTrue(all(item["actor"]["username"] == "bob_2" for item in notifications))
        feed = self.client.get("/api/feed").get_json()["posts"]
        reposted = next(item for item in feed if item.get("reposted_by"))
        self.assertEqual(reposted["reposted_by"]["username"], "bob_2")

    def test_jobs_validation_auth_and_persistence(self):
        self.assertEqual(self.client.get("/api/jobs").get_json(), {"jobs": []})
        self.assertEqual(self.client.post("/api/jobs", json={"title": "Engineer"}).status_code, 401)
        self.register(self.client, "Alice", "alice_1", "alice@example.com")
        base = {"title": "Engineer", "company": "Acme", "location": "Remote", "description": "Build things"}
        for url in ("javascript:alert(1)", "ftp://example.com/job", "https:///missing-host"):
            response = self.client.post("/api/jobs", json={**base, "url": url})
            self.assertEqual(response.status_code, 400, (url, response.get_json()))
        created = self.client.post("/api/jobs", json={**base, "url": "https://jobs.example.com/1"})
        self.assertEqual(created.status_code, 201, created.get_json())
        self.assertEqual(created.get_json()["job"]["user"]["username"], "alice_1")
        self.assertEqual(self.client.post("/api/jobs", json={**base, "url": ""}).status_code, 201)
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret-key-that-is-long-enough"})
        self.assertEqual(len(restarted.test_client().get("/api/jobs").get_json()["jobs"]), 2)

    def test_migration_creates_new_tables_for_existing_database_without_seed_accounts(self):
        self.assertEqual(self.client.get("/api/users").get_json()["users"], [])
        # Simulate a database created by the prior release, which lacks only the new tables.
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript("DROP TABLE jobs; DROP TABLE notifications; DROP TABLE messages; DROP TABLE bookmarks;")
        migrated = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret-key-that-is-long-enough"})
        with sqlite3.connect(self.db_path) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"jobs", "notifications", "messages", "bookmarks"}.issubset(tables))
        self.assertEqual(migrated.test_client().get("/api/users").get_json()["users"], [])


if __name__ == "__main__":
    unittest.main()
