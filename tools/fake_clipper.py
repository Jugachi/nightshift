"""Stand-in for the real clipper: creates 2 dummy clips + sidecar JSON per recording.

Usage: python fake_clipper.py --input <recording> --out <clips_dir>
The real clipper only needs to: write clips into --out and (optionally) a
<clip>.json sidecar with title/description/tags/game/main.
"""
import argparse, json, struct, zlib
from pathlib import Path


def write_png(path: Path, w: int, h: int, c1: tuple, c2: tuple):
    """Tiny gradient PNG as a stand-in thumbnail (no image library needed)."""
    rows = b"".join(b"\0" + bytes(int(c1[k] + (c2[k] - c1[k]) * (x + y) / (w + h)) for x in range(w) for k in range(3)) for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))

ap = argparse.ArgumentParser()
ap.add_argument("--input", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
src, out = Path(a.input), Path(a.out)
out.mkdir(parents=True, exist_ok=True)
ideas = [("This boss nearly ended the run", True), ("Tank forgot to pull... again", False)]
for i, (title, main) in enumerate(ideas, 1):
    clip = out / f"{src.stem}_clip{i}.mp4"
    clip.write_bytes(b"\0" * 2048)
    if i == 1:  # only the first clip gets a thumbnail, so both looks are visible
        write_png(clip.with_suffix(".png"), 320, 180, (245, 165, 36), (14, 116, 144))
    clip.with_suffix(".json").write_text(json.dumps({
        "title": title, "description": f"Highlight #{i} from today's stream.",
        "tags": ["highlight", "gaming"], "game": "My Game", "main": main,
        "source_recording": src.name}, indent=2), encoding="utf-8")
    print(f"created {clip}")
