"""Image/video helpers: Pillow for stills, the bundled ffmpeg (imageio-ffmpeg) for video."""

import io
import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageOps

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def fit_png(data: bytes, width: int, height: int) -> bytes:
    """Scale to cover the target and centre-crop (keeps the frame exactly 9:16)."""
    image = Image.open(io.BytesIO(data))
    if image.size == (width, height):
        return data
    fitted = ImageOps.fit(image.convert("RGB"), (width, height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    fitted.save(buf, "PNG")
    return buf.getvalue()


def to_jpeg(data: bytes, quality: int = 90, max_side: int | None = None) -> bytes:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if max_side and max(image.size) > max_side:
        image.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def _run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", *args], check=True, capture_output=True, **kw
    )


def make_test_video(still_png: bytes, *, seconds: int, path: Path) -> None:
    """A real H.264 9:16 MP4 from one still (fake provider + tests)."""
    still = Path(f"{path}.png")
    still.write_bytes(still_png)
    try:
        _run(
            [
                "-y",
                "-loop",
                "1",
                "-i",
                str(still),
                "-t",
                str(seconds),
                "-r",
                "12",
                "-vf",
                "scale=432:768",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                str(path),
            ]
        )
    finally:
        still.unlink(missing_ok=True)


def extract_frames(path: Path, count: int = 4) -> list[bytes]:
    """`count` evenly spaced JPEG frames (used for clip QC)."""
    _, seconds = imageio_ffmpeg.count_frames_and_secs(str(path))
    stills = []
    for i in range(count):
        at = seconds * (i + 0.5) / count
        out = _run(
            [
                "-ss",
                f"{at:.3f}",
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-",
            ]
        )
        stills.append(out.stdout)
    return stills


STILL_FPS = 30
STILL_SIZE = (1080, 1920)
STILL_ZOOM = 0.12  # how far the camera travels over the shot


def render_still(still_png: bytes, *, seconds: float, motion: str, path: Path) -> None:
    """Keyframe → MP4 with a slow camera move (Ken Burns). Upscaled first so zoompan's
    integer-pixel steps don't jitter."""
    frames_total = max(1, round(seconds * STILL_FPS))
    step = STILL_ZOOM / frames_total
    centre = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    zoom_max = 1 + STILL_ZOOM
    move = {
        "push_in": f"z='min(zoom+{step:.6f},{zoom_max})':{centre}",
        "pull_out": f"z='if(eq(on,0),{zoom_max},max(zoom-{step:.6f},1))':{centre}",
        "pan_left": f"z={zoom_max}:x='(iw-iw/zoom)*(1-on/{frames_total})':y='ih/2-(ih/zoom/2)'",
        "pan_right": f"z={zoom_max}:x='(iw-iw/zoom)*on/{frames_total}':y='ih/2-(ih/zoom/2)'",
    }[motion]
    width, height = STILL_SIZE
    still = Path(f"{path}.png")
    still.write_bytes(still_png)
    try:
        _run(
            [
                "-y",
                "-i",
                str(still),
                "-vf",
                f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                f"crop={width * 2}:{height * 2},"
                f"zoompan={move}:d={frames_total}:s={width}x{height}:fps={STILL_FPS}",
                "-frames:v",
                str(frames_total),
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                str(path),
            ]
        )
    finally:
        still.unlink(missing_ok=True)
