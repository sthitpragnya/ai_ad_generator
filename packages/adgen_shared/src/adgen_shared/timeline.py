"""The final ad's edit list (M4): pure timing logic shared by the API (estimates) and the renderer.

Timing model:
- Scene *i* starts at the sum of the earlier cuts and plays its clip from in-point 0. Generated
  clips are longer than their cut (M3's handle), so the tail is spare footage.
- A transition into scene *i+1* starts at that scene's start; the outgoing clip is extended by the
  transition length (taken from its handle), so the ad's length is always the sum of the cuts
  (ffmpeg xfade: len(A) + len(B) - d).
- Voiceover is one track: each line starts at its scene's start, or just after the previous line,
  and may spill into the next scenes. Overruns are sped up evenly (≤1.15×); anything left over
  holds the last frame rather than cutting the voice off mid-word.
"""

import math
import textwrap
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Creator-facing name -> ffmpeg xfade transition (None = hard cut).
TRANSITIONS: dict[str, str | None] = {
    "cut": None,
    "crossfade": "fade",
    "dip_black": "fadeblack",
    "dip_white": "fadewhite",
    "slide": "slideleft",
    "wipe": "wipeleft",
    "zoom": "zoomin",
    "smooth": "smoothleft",
}
Transition = Literal[
    "cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom", "smooth"
]
VOICES = (
    "alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse",
)  # fmt: skip
Voice = Literal[
    "alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse"
]

MAX_VO_SPEEDUP = 1.15
VO_GAP_SECONDS = 0.15
EST_CHARS_PER_SECOND = 15
CAPTION_LINE_CHARS = 32
MIN_TRANSITION_SECONDS = 0.05
END_CARD_TRANSITION = "fade"


class RenderOptions(BaseModel):
    """The timing-relevant part of the render settings (validated on save and on render)."""

    model_config = ConfigDict(extra="ignore")

    default_transition: Transition = "cut"
    transition_seconds: float = Field(default=0.3, ge=0.2, le=0.5)
    transition_overrides: dict[str, Transition] = Field(
        default_factory=dict
    )  # scene_id -> into next
    captions: bool = True
    titles: bool = True
    end_card: bool = True
    end_card_seconds: float = Field(default=1.5, ge=1, le=4)


class TimelineScene(BaseModel):
    scene_id: str
    cut: float
    clip_seconds: float  # the real length of the clip that will be used
    vo_line: str = ""
    title: str = ""


class ClipCut(BaseModel):
    scene_id: str
    start: float  # on the ad's timeline
    in_point: float = 0
    out_point: float  # in the clip; cut + outgoing transition (or less for short clips)
    hold: float = 0  # seconds of frozen last frame after out_point (clip shorter than its cut)


class TransitionCut(BaseModel):
    kind: str  # ffmpeg xfade name
    at: float  # timeline position where the transition begins (= the incoming scene's start)
    seconds: float


class VoicePlacement(BaseModel):
    scene_id: str
    text: str
    start: float
    seconds: float  # after speed-up
    speed: float = 1.0


class Cue(BaseModel):
    start: float
    end: float
    text: str
    style: Literal["caption", "title"]


class EndCard(BaseModel):
    start: float
    seconds: float


class Timeline(BaseModel):
    clips: list[ClipCut]
    transitions: list[TransitionCut]
    end_card: EndCard | None
    voice: list[VoicePlacement]
    cues: list[Cue]
    hold_seconds: float  # frozen tail at the very end so the voiceover can finish
    total_seconds: float
    warnings: list[str]


def _r(x: float) -> float:
    return round(x, 3)


def wrap_caption(text: str) -> str:
    """Captions wrap at 32 characters; two-line captions are balanced around the middle."""
    text = " ".join(text.split())
    if len(text) <= CAPTION_LINE_CHARS:
        return text
    if len(text) <= 2 * CAPTION_LINE_CHARS:
        splits = [
            i
            for i, ch in enumerate(text)
            if ch == " " and i <= CAPTION_LINE_CHARS and len(text) - i - 1 <= CAPTION_LINE_CHARS
        ]
        if splits:
            i = min(splits, key=lambda i: abs(i - len(text) / 2))
            return f"{text[:i]}\n{text[i + 1 :]}"
    return "\n".join(textwrap.wrap(text, CAPTION_LINE_CHARS))


def estimate_vo_seconds(text: str) -> float:
    text = text.strip()
    return round(len(text) / EST_CHARS_PER_SECOND, 2) if text else 0.0


def _place_voice(scenes, starts, durations, speed) -> list[VoicePlacement]:
    placed: list[VoicePlacement] = []
    for s, start in zip(scenes, starts, strict=True):
        seconds = durations.get(s.scene_id)
        if not s.vo_line.strip() or not seconds:
            continue
        if placed:
            start = max(start, placed[-1].start + placed[-1].seconds + VO_GAP_SECONDS)
        placed.append(
            VoicePlacement(
                scene_id=s.scene_id,
                text=s.vo_line.strip(),
                start=_r(start),
                seconds=_r(seconds / speed),
                speed=round(speed, 3),
            )
        )
    return placed


def _voice_end(placed: list[VoicePlacement]) -> float:
    return placed[-1].start + placed[-1].seconds if placed else 0.0


def build_timeline(
    scenes: list[TimelineScene], options: RenderOptions, vo_durations: dict[str, float]
) -> Timeline:
    warnings: list[str] = []
    starts, t = [], 0.0
    for s in scenes:
        starts.append(_r(t))
        t += s.cut
    scenes_end = _r(t)

    # Transitions (the one leaving scene i), then each clip's out point.
    outgoing: list[TransitionCut | None] = []
    for i, s in enumerate(scenes):
        last = i == len(scenes) - 1
        if last:
            name = END_CARD_TRANSITION if options.end_card else None
            incoming = options.end_card_seconds
        else:
            name = TRANSITIONS[
                options.transition_overrides.get(s.scene_id, options.default_transition)
            ]
            incoming = scenes[i + 1].cut
        if name is None:
            outgoing.append(None)
            continue
        handle = max(0.0, s.clip_seconds - s.cut)
        seconds = min(options.transition_seconds, handle, incoming / 2)
        if seconds < MIN_TRANSITION_SECONDS:
            if not last:
                warnings.append(
                    f"Scene {i + 1} has no spare footage for its transition; using a hard cut."
                )
            outgoing.append(None)
            continue
        at = starts[i + 1] if not last else scenes_end
        outgoing.append(TransitionCut(kind=name, at=at, seconds=_r(seconds)))

    clips = []
    for i, s in enumerate(scenes):
        extra = outgoing[i].seconds if outgoing[i] else 0.0
        out_point = min(s.cut + extra, s.clip_seconds)
        hold = max(0.0, s.cut - s.clip_seconds)
        if hold:
            warnings.append(
                f"Scene {i + 1}'s clip is {s.clip_seconds:g}s, shorter than its {s.cut:g}s cut; "
                "its last frame is held."
            )
        clips.append(
            ClipCut(scene_id=s.scene_id, start=starts[i], out_point=_r(out_point), hold=_r(hold))
        )

    end_card = (
        EndCard(start=scenes_end, seconds=options.end_card_seconds) if options.end_card else None
    )
    ad_end = scenes_end + (options.end_card_seconds if options.end_card else 0)

    # Voiceover: as written, else the smallest even speed-up that fits, else hold the last frame.
    voice = _place_voice(scenes, starts, vo_durations, 1.0)
    if _voice_end(voice) > ad_end + 1e-6:
        fast = _place_voice(scenes, starts, vo_durations, MAX_VO_SPEEDUP)
        if _voice_end(fast) <= ad_end + 1e-6:
            lo, hi = 1.0, MAX_VO_SPEEDUP
            for _ in range(30):
                mid = (lo + hi) / 2
                if _voice_end(_place_voice(scenes, starts, vo_durations, mid)) <= ad_end:
                    hi = mid
                else:
                    lo = mid
            speed = math.ceil(hi * 1000) / 1000
            voice = _place_voice(scenes, starts, vo_durations, speed)
        else:
            voice = fast
        warnings.append(f"Voiceover sped up to {voice[0].speed:g}× to fit the ad.")
    over = _voice_end(voice) - ad_end
    hold_seconds = math.ceil(over * 10 - 1e-6) / 10 if over > 1e-6 else 0.0
    if hold_seconds:
        warnings.append(
            f"Voiceover runs {over:.1f}s past the end even at {MAX_VO_SPEEDUP:g}×; "
            "the last frame is "
            "held. Shorten a VO line in the storyboard to fix it."
        )

    cues: list[Cue] = []
    if options.titles:
        cues += [
            Cue(start=starts[i], end=_r(starts[i] + s.cut), text=s.title.strip(), style="title")
            for i, s in enumerate(scenes)
            if s.title.strip()
        ]
    if options.captions:
        cues += [
            Cue(
                start=v.start,
                end=_r(v.start + v.seconds),
                text=wrap_caption(v.text),
                style="caption",
            )
            for v in voice
        ]
    cues.sort(key=lambda c: (c.start, c.style))

    return Timeline(
        clips=clips,
        transitions=[t for t in outgoing if t],
        end_card=end_card,
        voice=voice,
        cues=cues,
        hold_seconds=hold_seconds,
        total_seconds=_r(ad_end + hold_seconds),
        warnings=warnings,
    )


def estimate_timeline(scenes: list[TimelineScene], options: RenderOptions) -> Timeline:
    """The same timeline with voice durations estimated from text (before any TTS call)."""
    return build_timeline(
        scenes, options, {s.scene_id: estimate_vo_seconds(s.vo_line) for s in scenes}
    )


def voice_key(text: str, voice: str, instructions: str, model: str, style: str = "") -> str:
    """Cache key for one synthesized voiceover line (same inputs never pay twice)."""
    import hashlib

    raw = "\x1f".join([" ".join(text.split()), voice, instructions.strip(), model, style])
    return hashlib.sha256(raw.encode()).hexdigest()
