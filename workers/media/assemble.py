"""Final-ad assembly (M4): turn a resolved timeline into one 1080×1920 H.264/AAC MP4 with ffmpeg.

`build_command` is pure (argv in, nothing run) so the filter graph is unit-testable; `run_render`
executes it from a work directory holding every input under a plain relative name (so no path in
the filter graph ever needs escaping).

Video: each clip is trimmed to its cut (+ outgoing transition), scaled/cropped to 1080×1920@30,
then joined with xfade (transitions) or concat (hard cuts); the end card is a looped PNG. Captions
are an ASS file burned in with libass and the bundled Noto Sans Bold.
Audio: voice lines placed with adelay (+atempo when sped up) and mixed; optional music looped,
ducked under the voice with sidechaincompress and faded out; everything normalised to -14 LUFS.
The clips' own audio is dropped.
"""

import io
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from adgen_shared.timeline import Cue, Timeline
from PIL import Image, ImageDraw, ImageFont, ImageOps

from workers.media.frames import FFMPEG

WIDTH, HEIGHT, FPS = 1080, 1920, 30
FONTS_DIR = Path(__file__).parent / "fonts"
FONT_FILE = FONTS_DIR / "NotoSans-Bold.ttf"
FONT_NAME = "Noto Sans"
DEFAULT_BACKGROUND = "#111111"


@dataclass
class RenderInputs:
    """File names relative to the render's work directory."""

    clips: list[str]  # one per timeline.clips, same order
    voice: list[str] = field(default_factory=list)  # one per timeline.voice, same order
    music: str | None = None
    end_card: str | None = None  # 1080×1920 PNG
    subtitles: str | None = None  # ASS file
    logo: str | None = None  # watermark PNG


# --- captions ------------------------------------------------------------------------------------


def _ass_time(seconds: float) -> str:
    cs = round(seconds * 100)
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "").replace("}", "").replace("\n", "\\N")


def build_ass(cues: list[Cue]) -> str:
    """Captions in the lower third, titles in the upper third; white with a dark outline."""
    style = (
        "Style: {name},{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        "-1,0,0,0,100,100,0,0,1,{outline},2,{align},80,80,{margin},1"
    )
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {WIDTH}",
        f"PlayResY: {HEIGHT}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        style.format(name="Caption", font=FONT_NAME, size=72, outline=4, align=2, margin=360),
        style.format(name="Title", font=FONT_NAME, size=88, outline=5, align=8, margin=300),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        name = "Caption" if cue.style == "caption" else "Title"
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},{name},,0,0,0,,"
            f"{_ass_text(cue.text)}"
        )
    return "\n".join(lines) + "\n"


# --- end card ------------------------------------------------------------------------------------


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _luma(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def end_card_png(*, cta: str, colors: list[str], logo: bytes | None) -> bytes:
    """Logo centred on the darkest brand colour, the CTA below it, an accent bar in the
    brightest-saturated other colour."""
    palette = [_rgb(c) for c in colors] or [_rgb(DEFAULT_BACKGROUND)]
    background = min(palette, key=_luma)
    accent = next((c for c in palette if c != background), (255, 255, 255))
    card = Image.new("RGB", (WIDTH, HEIGHT), background)
    draw = ImageDraw.Draw(card)
    y = HEIGHT // 2 - 160
    if logo:
        mark = Image.open(io.BytesIO(logo)).convert("RGBA")
        mark = ImageOps.contain(mark, (WIDTH * 55 // 100, 520))
        card.paste(mark, ((WIDTH - mark.width) // 2, y - mark.height), mark)
    if cta.strip():
        font = ImageFont.truetype(str(FONT_FILE), 88)
        draw.multiline_text(
            (WIDTH // 2, y + 120),
            _wrap(cta.strip(), font, WIDTH - 160),
            font=font,
            fill=(255, 255, 255),
            anchor="ma",
            align="center",
            spacing=18,
        )
    draw.rectangle((WIDTH // 2 - 90, y + 60, WIDTH // 2 + 90, y + 72), fill=accent)
    buf = io.BytesIO()
    card.save(buf, "PNG")
    return buf.getvalue()


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> str:
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and font.getlength(candidate) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    return "\n".join([*lines, line])


def logo_png(data: bytes) -> bytes:
    buf = io.BytesIO()
    Image.open(io.BytesIO(data)).convert("RGBA").save(buf, "PNG")
    return buf.getvalue()


# --- ffmpeg --------------------------------------------------------------------------------------


def _n(x: float) -> str:
    return f"{round(x, 3):g}"


def build_command(
    timeline: Timeline, inputs: RenderInputs, output: str, *, music_volume_db: float = -18
) -> list[str]:
    if len(inputs.clips) != len(timeline.clips) or len(inputs.voice) != len(timeline.voice):
        raise ValueError("render inputs don't match the timeline")
    total = timeline.total_seconds
    args: list[str] = []
    graph: list[str] = []
    idx = 0

    def add_input(*opts: str) -> int:
        nonlocal idx
        args.extend(opts)
        idx += 1
        return idx - 1

    norm = (
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
        f"fps={FPS},setsar=1,format=yuv420p,settb=AVTB"
    )

    # Video segments: the clips, then the end card.
    segments: list[tuple[str, float, float]] = []  # (label, timeline start, length)
    for i, (cut, name) in enumerate(zip(timeline.clips, inputs.clips, strict=True)):
        n = add_input("-i", name)
        hold = f",tpad=stop_mode=clone:stop_duration={_n(cut.hold)}" if cut.hold else ""
        graph.append(
            f"[{n}:v]trim=start={_n(cut.in_point)}:end={_n(cut.out_point)},setpts=PTS-STARTPTS,"
            f"{norm}{hold}[v{i}]"
        )
        segments.append((f"v{i}", cut.start, cut.out_point - cut.in_point + cut.hold))
    if timeline.end_card:
        if not inputs.end_card:
            raise ValueError("timeline has an end card but no end card image")
        n = add_input(
            "-loop", "1", "-t", _n(timeline.end_card.seconds), "-i", inputs.end_card
        )  # fmt: skip
        graph.append(f"[{n}:v]{norm}[vend]")
        segments.append(("vend", timeline.end_card.start, timeline.end_card.seconds))

    transitions = {round(t.at, 3): t for t in timeline.transitions}
    current = segments[0][0]
    for j, (label, start, _length) in enumerate(segments[1:], start=1):
        out = f"x{j}"
        t = transitions.get(round(start, 3))
        if t:
            graph.append(
                f"[{current}][{label}]xfade=transition={t.kind}:duration={_n(t.seconds)}"
                f":offset={_n(t.at)}[{out}]"
            )
        else:
            graph.append(f"[{current}][{label}]concat=n=2:v=1:a=0,settb=AVTB[{out}]")
        current = out

    post = []
    if timeline.hold_seconds:
        post.append(f"tpad=stop_mode=clone:stop_duration={_n(timeline.hold_seconds)}")
    if inputs.subtitles:
        post.append(f"subtitles={inputs.subtitles}:fontsdir={FONTS_DIR}")
    graph.append(f"[{current}]{','.join(post) or 'null'}[vbody]")
    if inputs.logo:
        n = add_input("-i", inputs.logo)
        graph.append(f"[{n}:v]scale={WIDTH * 12 // 100}:-1[logo]")
        graph.append("[vbody][logo]overlay=W-w-48:72[vout]")
    else:
        graph.append("[vbody]null[vout]")

    # Audio.
    stereo = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    voice_labels = []
    for i, (v, name) in enumerate(zip(timeline.voice, inputs.voice, strict=True)):
        n = add_input("-i", name)
        tempo = f",atempo={v.speed:g}" if v.speed != 1 else ""
        ms = round(v.start * 1000)
        graph.append(f"[{n}:a]{stereo}{tempo},adelay={ms}|{ms}[vo{i}]")
        voice_labels.append(f"[vo{i}]")
    pad = f"apad,atrim=0:{_n(total)}"
    if len(voice_labels) > 1:
        graph.append(
            f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:normalize=0,{pad}[voice]"
        )
    elif voice_labels:
        graph.append(f"{voice_labels[0]}{pad}[voice]")

    if inputs.music:
        n = add_input("-stream_loop", "-1", "-i", inputs.music)
        fade_at = max(0.0, total - 1)
        graph.append(
            f"[{n}:a]{stereo},atrim=0:{_n(total)},volume={music_volume_db:g}dB,"
            f"afade=t=out:st={_n(fade_at)}:d=1[music]"
        )
        if voice_labels:
            graph.append("[voice]asplit=2[voicemix][voicekey]")
            graph.append(
                "[music][voicekey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350"
                "[ducked]"
            )
            graph.append("[voicemix][ducked]amix=inputs=2:normalize=0[mix]")
        else:
            graph.append("[music]anull[mix]")
    elif voice_labels:
        graph.append("[voice]anull[mix]")
    else:
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{_n(total)}[mix]")
    graph.append("[mix]loudnorm=I=-14:TP=-1:LRA=11,aresample=48000[aout]")

    return [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        *args,
        "-filter_complex", ";".join(graph),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-t", _n(total),
        output,
    ]  # fmt: skip


def run_render(
    timeline: Timeline,
    inputs: RenderInputs,
    workdir: Path,
    output: str,
    *,
    music_volume_db: float = -18,
    heartbeat: Callable[[], None] | None = None,
    timeout: float = 900,
) -> Path:
    """Run ffmpeg in `workdir`, heartbeating every few seconds; raises with ffmpeg's stderr."""
    argv = build_command(timeline, inputs, output, music_volume_db=music_volume_db)
    stderr_path = workdir / "ffmpeg.log"
    with open(stderr_path, "wb") as stderr:
        proc = subprocess.Popen(argv, cwd=workdir, stdout=subprocess.DEVNULL, stderr=stderr)
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait()
                raise RuntimeError("ffmpeg render timed out")
            if heartbeat:
                heartbeat()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    if proc.returncode != 0:
        detail = stderr_path.read_text(errors="replace")[-2000:]
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {detail}")
    return workdir / output
