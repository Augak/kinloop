#!/usr/bin/env python3
"""Install Kinloop's canonical PNG into a generated Capacitor Android project."""
from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError as exc:  # pragma: no cover - exercised by the workflow setup
    raise SystemExit("Pillow is required: install it with `python3 -m pip install Pillow`.") from exc

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "icon-square.png"
ANDROID_MAIN = ROOT / "mobile" / "android" / "app" / "src" / "main"
DENSITIES = {
    "mdpi": (48, 108),
    "hdpi": (72, 162),
    "xhdpi": (96, 216),
    "xxhdpi": (144, 324),
    "xxxhdpi": (192, 432),
}
NAVY = (16, 43, 78)
ANDROID_NS = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", ANDROID_NS)


def rounded_square_mask(size: int, inset: int = 0) -> Image.Image:
    """Antialiased mask matching the 15/64 corner radius in icon-square.svg."""
    scale = 4
    mask = Image.new("L", (size * scale, size * scale), 0)
    draw = ImageDraw.Draw(mask)
    radius = round(size * 15 / 64) * scale
    edge = inset * scale
    draw.rounded_rectangle(
        (edge, edge, size * scale - 1 - edge, size * scale - 1 - edge),
        radius=max(0, radius - edge),
        fill=255,
    )
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def canonical_icon() -> Image.Image:
    image = Image.open(SOURCE).convert("RGBA")
    if image.size != (512, 512):
        raise ValueError(f"Expected the 512x512 canonical icon at {SOURCE}, got {image.size}.")
    image.putalpha(ImageChops.multiply(image.getchannel("A"), rounded_square_mask(512)))
    return image


def adaptive_foreground(source: Image.Image, size: int) -> Image.Image:
    """Extract the original white/blue loops, leaving the launcher background transparent."""
    foreground = source.copy()
    # The PNG's outer rounded rectangle was antialiased against white; inset its edge
    # before keying out navy to avoid carrying a faint white square into the maskable layer.
    foreground.putalpha(
        ImageChops.multiply(foreground.getchannel("A"), rounded_square_mask(512, inset=4))
    )
    pixels = foreground.load()
    for y in range(foreground.height):
        for x in range(foreground.width):
            red, green, blue, alpha = pixels[x, y]
            if (red, green, blue) == NAVY:
                pixels[x, y] = (red, green, blue, 0)
            elif alpha == 0:
                continue
    # Keep the mark inside Android's adaptive-icon safe zone, centered on the 108dp canvas.
    mark_size = round(size * 0.80)
    foreground = foreground.resize((mark_size, mark_size), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.alpha_composite(foreground, ((size - mark_size) // 2, (size - mark_size) // 2))
    return canvas


def adaptive_xml() -> str:
    return '''<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/ic_launcher_background" />
    <foreground android:drawable="@mipmap/ic_launcher_foreground" />
</adaptive-icon>
'''


def verify_resources(res_dir: Path, manifest_path: Path) -> None:
    android_attr = f"{{{ANDROID_NS}}}"
    manifest = ET.parse(manifest_path).getroot()
    application = manifest.find("application")
    if application is None:
        raise ValueError(f"No <application> element in {manifest_path}.")
    icon_ref = application.get(android_attr + "icon")
    round_ref = application.get(android_attr + "roundIcon")
    if icon_ref != "@mipmap/ic_launcher":
        raise ValueError(f"Expected the generated app to use @mipmap/ic_launcher, found {icon_ref!r}.")
    if round_ref not in (None, "@mipmap/ic_launcher_round"):
        raise ValueError(f"Unexpected roundIcon reference: {round_ref!r}.")

    for density, (legacy_size, foreground_size) in DENSITIES.items():
        folder = res_dir / f"mipmap-{density}"
        for filename in ("ic_launcher.png", "ic_launcher_round.png"):
            with Image.open(folder / filename) as img:
                if img.size != (legacy_size, legacy_size):
                    raise ValueError(f"{folder / filename} has unexpected size {img.size}.")
                if img.mode != "RGBA" or img.getpixel((0, 0))[3] != 0:
                    raise ValueError(f"{folder / filename} must be RGBA with transparent rounded corners.")
        foreground = folder / "ic_launcher_foreground.png"
        with Image.open(foreground) as img:
            if img.size != (foreground_size, foreground_size) or img.mode != "RGBA":
                raise ValueError(f"{foreground} must be {foreground_size}x{foreground_size} RGBA.")
            if img.getchannel("A").getbbox() is None:
                raise ValueError(f"{foreground} has no visible mark.")

    for filename in ("ic_launcher.xml", "ic_launcher_round.xml"):
        path = res_dir / "mipmap-anydpi-v26" / filename
        root = ET.parse(path).getroot()
        if root.tag != "adaptive-icon":
            raise ValueError(f"{path} is not an adaptive icon resource.")
        layers = {node.tag: node for node in root}
        if layers.get("background", {}).get(android_attr + "drawable") != "@color/ic_launcher_background":
            raise ValueError(f"{path} has an unexpected adaptive background.")
        if layers.get("foreground", {}).get(android_attr + "drawable") != "@mipmap/ic_launcher_foreground":
            raise ValueError(f"{path} has an unexpected adaptive foreground.")

    colors_path = res_dir / "values" / "ic_launcher_background.xml"
    colors = ET.parse(colors_path).getroot()
    background = colors.find("color[@name='ic_launcher_background']")
    if background is None or (background.text or "").strip().lower() != "#102b4e":
        raise ValueError(f"{colors_path} must define the Kinloop navy adaptive background (#102b4e).")


def generate(res_dir: Path, manifest_path: Path) -> None:
    source = canonical_icon()
    for density, (legacy_size, foreground_size) in DENSITIES.items():
        folder = res_dir / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        legacy = source.resize((legacy_size, legacy_size), Image.Resampling.LANCZOS)
        legacy.save(folder / "ic_launcher.png", optimize=True)
        legacy.save(folder / "ic_launcher_round.png", optimize=True)
        adaptive_foreground(source, foreground_size).save(
            folder / "ic_launcher_foreground.png", optimize=True
        )

    adaptive_dir = res_dir / "mipmap-anydpi-v26"
    adaptive_dir.mkdir(parents=True, exist_ok=True)
    for filename in ("ic_launcher.xml", "ic_launcher_round.xml"):
        (adaptive_dir / filename).write_text(adaptive_xml(), encoding="utf-8")

    values_dir = res_dir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    (values_dir / "ic_launcher_background.xml").write_text(
        '''<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="ic_launcher_background">#102b4e</color>
</resources>
''',
        encoding="utf-8",
    )
    verify_resources(res_dir, manifest_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--android-main", type=Path, default=ANDROID_MAIN,
                        help="Generated Android app/src/main directory")
    args = parser.parse_args()
    manifest = args.android_main / "AndroidManifest.xml"
    res_dir = args.android_main / "res"
    if not manifest.is_file():
        raise SystemExit(f"Generated Android manifest not found: {manifest}")
    generate(res_dir, manifest)
    print(f"Installed and verified Kinloop launcher icons from {SOURCE} in {res_dir}.")


if __name__ == "__main__":
    main()
