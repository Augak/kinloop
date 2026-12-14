#!/usr/bin/env python3
"""Copy the existing Kinloop UI into Capacitor www and install a mobile API bridge."""
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent.parent
SOURCE = HERE.parent / 'index.html'
OUT = HERE / 'www'
RUNTIME = HERE / 'mobile-runtime.js'
if not SOURCE.is_file():
    raise SystemExit(f'Kinloop frontend not found: {SOURCE}')
if not RUNTIME.is_file():
    raise SystemExit(f'Mobile runtime not found: {RUNTIME}')
html = SOURCE.read_text(encoding='utf-8')
# Keep API requests relative so the runtime bridge can map both URL and Request fetches.
if not re.search(r"const API=['\"]\/api['\"]", html):
    raise SystemExit("Could not locate the expected relative API declaration; refusing to build.")
marker = '<head>'
if marker not in html:
    raise SystemExit('HTML head marker missing')
html = html.replace(marker, marker + '\n<script src="mobile-runtime.js"></script>', 1)
OUT.mkdir(parents=True, exist_ok=True)
(OUT / 'index.html').write_text(html, encoding='utf-8')
(OUT / 'mobile-runtime.js').write_text(RUNTIME.read_text(encoding='utf-8'), encoding='utf-8')
print(f'Prepared {OUT}: copied frontend, mobile setup screen, and HTTPS API bridge.')
