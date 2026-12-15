"""Fast fixture-level verification for Capacitor launcher-icon generation."""
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from generate_android_icons import ANDROID_NS, DENSITIES, generate, verify_resources


class AndroidIconGenerationTests(unittest.TestCase):
    def test_generates_verified_legacy_and_adaptive_assets_without_branding_edits(self):
        with tempfile.TemporaryDirectory() as temp:
            main = Path(temp) / "app" / "src" / "main"
            main.mkdir(parents=True)
            manifest_path = main / "AndroidManifest.xml"
            manifest_path.write_text(
                '''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
                    <application android:label="Kinloop" android:icon="@mipmap/ic_launcher"
                        android:roundIcon="@mipmap/ic_launcher_round" />
                </manifest>''',
                encoding="utf-8",
            )
            manifest_before = ET.tostring(ET.parse(manifest_path).getroot())

            generate(main / "res", manifest_path)
            verify_resources(main / "res", manifest_path)

            manifest_after = ET.tostring(ET.parse(manifest_path).getroot())
            self.assertEqual(manifest_before, manifest_after)
            application = ET.parse(manifest_path).getroot().find("application")
            self.assertEqual(application.get(f"{{{ANDROID_NS}}}label"), "Kinloop")
            self.assertEqual(application.get(f"{{{ANDROID_NS}}}icon"), "@mipmap/ic_launcher")
            self.assertEqual(application.get(f"{{{ANDROID_NS}}}roundIcon"), "@mipmap/ic_launcher_round")

            for density, (legacy_size, foreground_size) in DENSITIES.items():
                folder = main / "res" / f"mipmap-{density}"
                for filename in ("ic_launcher.png", "ic_launcher_round.png"):
                    from PIL import Image
                    with Image.open(folder / filename) as image:
                        self.assertEqual(image.size, (legacy_size, legacy_size))
                        self.assertEqual(image.mode, "RGBA")
                        self.assertEqual(image.getpixel((0, 0))[3], 0)
                with Image.open(folder / "ic_launcher_foreground.png") as image:
                    self.assertEqual(image.size, (foreground_size, foreground_size))
                    self.assertGreater(image.getchannel("A").getbbox()[2], 0)

            adaptive = main / "res" / "mipmap-anydpi-v26" / "ic_launcher.xml"
            self.assertEqual(ET.parse(adaptive).getroot().tag, "adaptive-icon")


if __name__ == "__main__":
    unittest.main()
