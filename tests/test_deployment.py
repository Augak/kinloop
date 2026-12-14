import tempfile
import unittest
from pathlib import Path

from server import create_app


class PrivateBetaDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "beta.sqlite3")
        self.app = create_app({
            "TESTING": True,
            "KINLOOP_ENV": "production",
            "DATABASE": self.db_path,
            "SECRET_KEY": "a-test-secret-with-more-than-32-bytes",
            "SESSION_COOKIE_SECURE": True,
            "KINLOOP_PUBLIC_ORIGIN": "https://beta.example",
            "KINLOOP_INVITE_CODES": "friend-one,friend-two",
        })
        self.client = self.app.test_client()
        self.secure = {"base_url": "https://beta.example", "headers": {"Origin": "https://beta.example"}}

    def tearDown(self):
        self.temp.cleanup()

    def register(self, invite, username="beta_user"):
        return self.client.post("/api/register", json={
            "name": "Beta User", "username": username,
            "email": f"{username}@example.test", "password": "correct-horse-battery",
            "invite_code": invite,
        }, **self.secure)

    def test_production_startup_fails_closed_for_missing_requirements(self):
        with self.assertRaisesRegex(ValueError, "SECRET_KEY"):
            create_app({"KINLOOP_ENV": "production", "SECRET_KEY": "short"})
        with self.assertRaisesRegex(ValueError, "COOKIE_SECURE"):
            create_app({"KINLOOP_ENV": "production", "SECRET_KEY": "s" * 40,
                        "KINLOOP_PUBLIC_ORIGIN": "https://beta.example", "KINLOOP_INVITE_CODES": "one"})
        with self.assertRaisesRegex(ValueError, "KINLOOP_PUBLIC_ORIGIN"):
            create_app({"KINLOOP_ENV": "production", "SECRET_KEY": "s" * 40,
                        "SESSION_COOKIE_SECURE": True, "KINLOOP_INVITE_CODES": "one"})
        with self.assertRaisesRegex(ValueError, "KINLOOP_INVITE_CODES"):
            create_app({"KINLOOP_ENV": "production", "SECRET_KEY": "s" * 40,
                        "SESSION_COOKIE_SECURE": True, "KINLOOP_PUBLIC_ORIGIN": "https://beta.example"})

    def test_registration_requires_single_use_invite_and_sets_secure_cookie(self):
        base = {"name": "Test", "username": "beta_user", "email": "beta@example.test", "password": "correct-horse-battery"}
        no_code = self.client.post("/api/register", json=base, **self.secure)
        self.assertEqual(no_code.status_code, 403)
        invalid = self.client.post("/api/register", json={**base, "invite_code": "wrong"}, **self.secure)
        self.assertEqual(invalid.status_code, 403)
        created = self.register("friend-one")
        self.assertEqual(created.status_code, 201, created.get_json())
        cookie = created.headers["Set-Cookie"]
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        reuse = self.client.post("/api/register", json={**base, "username": "second_user", "email": "second@example.test", "invite_code": "friend-one"}, **self.secure)
        self.assertEqual(reuse.status_code, 403)

    def test_https_origin_cache_headers_and_health_exception(self):
        self.assertEqual(self.client.get("/healthz", base_url="http://beta.example").status_code, 200)
        insecure = self.client.get("/api/me", base_url="http://beta.example")
        self.assertEqual(insecure.status_code, 400)
        cross_site = self.client.post("/api/login", json={"email": "x", "password": "y"},
                                      base_url="https://beta.example", headers={"Origin": "https://attacker.example"})
        self.assertEqual(cross_site.status_code, 403)
        missing_origin = self.client.post("/api/logout", base_url="https://beta.example")
        self.assertEqual(missing_origin.status_code, 403)
        ok = self.client.get("/api/me", **self.secure)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["Cache-Control"], "no-store")
        self.assertEqual(ok.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("Strict-Transport-Security", ok.headers)

    def test_login_rate_limit(self):
        app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "rate-limit-test-secret-long-enough"})
        client = app.test_client()
        statuses = [client.post("/api/login", json={"email": "nobody@example.test", "password": "wrong-password"}).status_code for _ in range(13)]
        self.assertEqual(statuses[:12], [401] * 12)
        self.assertEqual(statuses[12], 429)


if __name__ == "__main__":
    unittest.main()
