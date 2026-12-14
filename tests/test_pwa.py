import json
import unittest

from server import create_app


class PwaDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "DATABASE": ":memory:",
            "SECRET_KEY": "test-secret-key-that-is-long-enough",
            "SESSION_COOKIE_SECURE": False,
        })
        self.client = self.app.test_client()

    def test_index_has_install_metadata_and_secure_registration(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for expected in (
            'rel="manifest" href="/manifest.webmanifest"',
            'rel="apple-touch-icon" sizes="180x180" href="/icons/kinloop-180.png"',
            'name="apple-mobile-web-app-capable" content="yes"',
            "window.isSecureContext",
            "register('/service-worker.js', {scope: '/'}).catch",
        ):
            self.assertIn(expected, html)
        self.assertIn("viewport-fit=cover", html)

    def test_manifest_is_valid_and_references_served_png_icons(self):
        response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/manifest+json", response.content_type)
        manifest = json.loads(response.get_data(as_text=True))
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["theme_color"], "#f3f5f2")
        for icon in manifest["icons"]:
            with self.subTest(icon=icon["src"]):
                icon_response = self.client.get(icon["src"])
                self.assertEqual(icon_response.status_code, 200)
                self.assertEqual(icon_response.content_type, "image/png")
                self.assertTrue(icon_response.data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_worker_has_root_scope_and_only_static_asset_cache_allowlist(self):
        response = self.client.get("/service-worker.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/javascript", response.content_type)
        self.assertEqual(response.headers["Service-Worker-Allowed"], "/")
        self.assertIn("no-cache", response.headers["Cache-Control"])
        worker = response.get_data(as_text=True)
        self.assertIn("cache.addAll(STATIC_ASSETS)", worker)
        self.assertIn("!STATIC_PATHS.has(url.pathname)", worker)
        self.assertIn("request.mode === 'navigate' && url.pathname === '/' && !url.search", worker)
        self.assertIn("API responses are never cached", worker)
        self.assertNotIn("/api/", worker)
        self.assertNotIn("caches.match(request).then", worker)  # no broad response cache fallback

    def test_icon_route_rejects_unlisted_files_and_api_responses_are_not_cached(self):
        self.assertEqual(self.client.get("/icons/../../server.py").status_code, 404)
        api_response = self.client.get("/api/me")
        self.assertEqual(api_response.status_code, 200)
        self.assertEqual(api_response.headers.get("Cache-Control"), "no-store")


if __name__ == "__main__":
    unittest.main()
