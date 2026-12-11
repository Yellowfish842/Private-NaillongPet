"""Build FreeVideo-generated sprite sheets (model pixels only).

Input: an MP4 from the FreeVideo engine (VDN-H3), a white-background clip of
one action. Output: the 2560x1536 / 10x6 / 256px sheet contract used by
`nailongpet/desktop/pet_window.py`.

Only assembly happens here: ffmpeg extracts frames, Apple's Vision foreground
segmentation model produces alpha, and frames are cropped/scaled/packed into
the sheet. The character pixels themselves are never repainted.

Expected input: `<video_dir>/{idle,walk,greet,eat,cheer,dance,sleep,
sleep_loop,wake,shy}.mp4` from FreeVideo (white background, fixed camera,
4 s, one action per clip). `sleep_loop.mp4` may be a copy of `sleep.mp4`; this
script uses its sleeping tail as the loop.

The matte step runs `tools/matte.swift` (macOS + Swift + Apple Vision). On a
non-macOS machine, replace it with another segmentation model and keep the
packing contract unchanged.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

FRAME = 256
COLS = 10
ROWS = 6
FOOT_Y = 246
MAX_SIDE = 236
HERE = Path(__file__).resolve().parent
MATTE = HERE / "matte.swift"


def extract(video: Path, outdir: Path) -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    pattern = str(outdir / "f_%05d.png")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(video), pattern],
        check=True,
    )
    return sorted(outdir.glob("f_*.png"))


def mattes(frames: list[Path], outdir: Path) -> list[Image.Image]:
    outdir.mkdir(parents=True, exist_ok=True)
    picked_dir = outdir.parent / "picked"
    picked_dir.mkdir(parents=True, exist_ok=True)
    for path in frames:
        dst = picked_dir / path.name
        if not dst.exists():
            dst.write_bytes(path.read_bytes())
    subprocess.run(
        ["swift", str(MATTE), str(picked_dir), str(outdir)],
        check=True,
    )
    out = []
    for path in frames:
        matte_path = outdir / path.name
        if matte_path.exists():
            out.append(Image.open(matte_path).convert("RGBA"))
    return out


def union_box(images: list[Image.Image]):
    boxes = [im.getchannel("A").getbbox() for im in images]
    boxes = [b for b in boxes if b]
    if not boxes:
        raise RuntimeError("no foreground found")
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def pack(images: list[Image.Image]) -> Image.Image:
    x0, y0, x1, y1 = union_box(images)
    w, h = x1 - x0, y1 - y0
    scale = min(MAX_SIDE / max(1, w), MAX_SIDE / max(1, h))
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    sheet = Image.new("RGBA", (COLS * FRAME, ROWS * FRAME), (0, 0, 0, 0))
    for i, im in enumerate(images):
        crop = im.crop((x0, y0, x1, y1)).resize((nw, nh), Image.LANCZOS)
        cell = Image.new("RGBA", (FRAME, FRAME), (0, 0, 0, 0))
        cell.alpha_composite(crop, ((FRAME - nw) // 2, FOOT_Y - nh))
        sheet.alpha_composite(cell, ((i % COLS) * FRAME,
                                     (i // COLS) * FRAME))
    return sheet


def build(name: str, video: Path, outdir: Path, count: int, fps: float,
          start: float = 0.0, end: float = 1.0):
    with tempfile.TemporaryDirectory(prefix="fv_frames_") as tmp:
        tmpdir = Path(tmp)
        frames = extract(video, tmpdir / "frames")
        if not frames:
            raise RuntimeError("ffmpeg extracted no frames from " + str(video))
        n = len(frames)
        a = max(0, min(n - 1, int(round(start * (n - 1)))))
        b = max(a + 1, min(n, int(round(end * n))))
        span = b - a
        idx = [a + round(i * (span - 1) / max(1, count - 1))
               for i in range(count)]
        idx = sorted(set(idx))
        picked = [frames[i] for i in idx]
        print(name, "frames", n, "picked", len(picked), flush=True)
        images = mattes(picked, tmpdir / "matte")
        sheet = pack(images)
        sheet.save(outdir / f"{name}_sheet.png", optimize=True)
        meta = {"frames": len(images), "fps": fps, "frame_w": FRAME,
                "frame_h": FRAME, "cols": COLS, "rows": ROWS,
                "seconds": round(len(images) / fps, 2)}
        (outdir / f"{name}_sheet.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print("wrote", outdir / f"{name}_sheet.png", meta, flush=True)


ACTION_SPECS = {
    "idle": (52, 12.0, 0.06, 0.90),
    "walk": (40, 12.0, 0.06, 1.0),
    "greet": (52, 12.0, 0.06, 0.65),
    "eat": (52, 16.0, 0.06, 0.95),
    "cheer": (52, 16.0, 0.06, 0.85),
    "dance": (52, 15.0, 0.06, 0.95),
    "sleep": (52, 13.0, 0.04, 1.0),
    "sleep_loop": (40, 12.0, 0.55, 1.0),
    "wake": (52, 15.0, 0.06, 0.95),
    "shy": (52, 15.0, 0.06, 0.95),
}


def main(argv):
    if len(argv) < 3:
        raise SystemExit("usage: build_sheets_from_videos.py <video_dir> <out_dir>")
    video_dir = Path(argv[1])
    outdir = Path(argv[2])
    outdir.mkdir(parents=True, exist_ok=True)
    for name, (count, fps, start, end) in ACTION_SPECS.items():
        video = video_dir / f"{name}.mp4"
        if not video.exists():
            print("skip missing", video, flush=True)
            continue
        build(name, video, outdir, count, fps, start, end)


if __name__ == "__main__":
    main(sys.argv)
