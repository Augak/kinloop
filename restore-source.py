# Restore the complete text source from the checked-in compressed bundle.
import base64, json, zlib
from pathlib import Path
root=Path(__file__).resolve().parent
parts=sorted((root / "source-bundle").glob("part-*.txt"))
if not parts: raise SystemExit("Source bundle missing")
files=json.loads(zlib.decompress(base64.b64decode("".join(p.read_text().strip() for p in parts))))
for name,content in files.items():
 p=root / name
 p.parent.mkdir(parents=True,exist_ok=True)
 p.write_text(content, encoding="utf-8")
print("Restored", len(files), "source files.")
