"""Final-ad assembly (M4): ASS captions, ffmpeg filter graph, end card, and one real render."""

import io
import subprocess

import imageio_ffmpeg
import pytest
from adgen_shared.timeline import RenderOptions, TimelineScene, build_timeline
from PIL import Image

from workers.media import assemble, frames
from workers.media.fake import FakeImage, FakeTTS


def _timeline(**kw):
    scenes = [
        TimelineScene(scene_id="a", cut=1.5, clip_seconds=5, vo_line="Generation after generation",
                      title="90s vibes"),
        TimelineScene(scene_id="b", cut=1.0, clip_seconds=5),
        TimelineScene(scene_id="c", cut=1.5, clip_seconds=5, vo_line="Grab a Coke"),
    ]  # fmt: skip
    options = RenderOptions(**{"end_card": False, **kw})
    return build_timeline(scenes, options, {"a": 1.4, "c": 0.7})


def _filter(argv: list[str]) -> str:
    return argv[argv.index("-filter_complex") + 1]


def _inputs(timeline, **kw):
    base = {
        "clips": [f"clip{i}.mp4" for i in range(len(timeline.clips))],
        "voice": [f"vo{i}.wav" for i in range(len(timeline.voice))],
    }
    return assemble.RenderInputs(**{**base, **kw})


def test_ass_has_caption_and_title_styles_and_escapes_text():
    tl = _timeline()
    ass = assemble.build_ass(tl.cues)
    assert "Style: Caption,Noto Sans" in ass and "Style: Title,Noto Sans" in ass
    assert "Dialogue: 0,0:00:00.00,0:00:01.40,Caption,,0,0,0,,Generation after generation" in ass
    assert "Dialogue: 0,0:00:00.00,0:00:01.50,Title,,0,0,0,,90s vibes" in ass
    assert (
        "{"
        not in assemble.build_ass([tl.cues[0].model_copy(update={"text": "a {\\b1} b"})])
        .split("[Events]")[1]
        .split("Text")[1]
    )


def test_hard_cuts_concat_and_trim_each_clip_to_its_cut():
    tl = _timeline()
    argv = assemble.build_command(tl, _inputs(tl), "out.mp4")
    graph = _filter(argv)
    assert "trim=start=0:end=1.5" in graph and "trim=start=0:end=1," in graph
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in graph
    assert "concat=n=2" in graph and "xfade" not in graph
    assert argv[-1] == "out.mp4"
    assert argv[argv.index("-t") + 1] == "4"


def test_transitions_use_xfade_at_the_incoming_scene_start():
    tl = _timeline(default_transition="crossfade", transition_overrides={"b": "slide"})
    graph = _filter(assemble.build_command(tl, _inputs(tl), "out.mp4"))
    assert "trim=start=0:end=1.8" in graph
    assert "xfade=transition=fade:duration=0.3:offset=1.5" in graph
    assert "xfade=transition=slideleft:duration=0.3:offset=2.5" in graph


def test_voice_lines_are_delayed_sped_up_and_mixed_then_loudness_normalised():
    tl = _timeline()
    graph = _filter(assemble.build_command(tl, _inputs(tl), "out.mp4"))
    assert "adelay=2500|2500" in graph  # "Grab a Coke" starts with scene c at 2.5s
    assert "amix=inputs=2" in graph
    assert "loudnorm=I=-14:TP=-1" in graph
    assert "sidechaincompress" not in graph


def test_music_is_looped_ducked_under_the_voice_and_faded_out():
    tl = _timeline()
    argv = assemble.build_command(
        tl, _inputs(tl, music="music.mp3"), "out.mp4", music_volume_db=-18
    )
    graph = _filter(argv)
    i = argv.index("music.mp3")
    assert argv[i - 3 : i] == ["-stream_loop", "-1", "-i"]
    assert "volume=-18dB" in graph and "sidechaincompress" in graph
    assert "afade=t=out:st=3:d=1" in graph


def test_no_voice_and_no_music_still_gives_a_silent_track():
    tl = _timeline()
    tl = tl.model_copy(update={"voice": [], "cues": []})
    graph = _filter(assemble.build_command(tl, _inputs(tl), "out.mp4"))
    assert "anullsrc" in graph


def test_end_card_subtitles_watermark_and_hold():
    tl = _timeline(end_card=True)
    tl = tl.model_copy(update={"hold_seconds": 0.5, "total_seconds": tl.total_seconds + 0.5})
    argv = assemble.build_command(
        tl, _inputs(tl, end_card="card.png", subtitles="subs.ass", logo="logo.png"), "out.mp4"
    )
    graph = _filter(argv)
    i = argv.index("card.png")
    assert argv[i - 5 : i] == ["-loop", "1", "-t", "1.5", "-i"]
    assert "xfade=transition=fade:duration=0.3:offset=4" in graph
    assert "tpad=stop_mode=clone:stop_duration=0.5" in graph
    assert "subtitles=subs.ass:fontsdir=" in graph
    assert "overlay=W-w-48:72" in graph


def test_end_card_png_is_full_frame_on_the_darkest_brand_colour():
    logo = FakeImage().generate(prompt="logo", width=400, height=400).png
    png = assemble.end_card_png(cta="Grab a Coke", colors=["#F40009", "#1E1E1E"], logo=logo)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    assert image.size == (1080, 1920)
    assert image.getpixel((5, 5)) == (0x1E, 0x1E, 0x1E)
    plain = Image.open(io.BytesIO(assemble.end_card_png(cta="", colors=[], logo=None)))
    assert plain.size == (1080, 1920)


def test_real_render_has_the_timeline_length_size_and_audio(tmp_path):
    tl = _timeline(default_transition="crossfade", end_card=True)
    still = FakeImage().generate(prompt="scene", width=864, height=1536).png
    clips = []
    for i in range(len(tl.clips)):
        frames.make_test_video(still, seconds=5, path=tmp_path / f"clip{i}.mp4")
        clips.append(f"clip{i}.mp4")
    voice = []
    for i, v in enumerate(tl.voice):
        (tmp_path / f"vo{i}.wav").write_bytes(
            FakeTTS().synthesize(text=v.text, voice="alloy", instructions="").wav
        )
        voice.append(f"vo{i}.wav")
    (tmp_path / "card.png").write_bytes(
        assemble.end_card_png(cta="Grab a Coke", colors=[], logo=None)
    )
    (tmp_path / "subs.ass").write_text(assemble.build_ass(tl.cues))
    inputs = assemble.RenderInputs(
        clips=clips, voice=voice, end_card="card.png", subtitles="subs.ass"
    )
    beats = []
    assemble.run_render(tl, inputs, tmp_path, "out.mp4", heartbeat=lambda: beats.append(1))

    out = tmp_path / "out.mp4"
    nframes, seconds = imageio_ffmpeg.count_frames_and_secs(str(out))
    assert seconds == pytest.approx(tl.total_seconds, abs=0.1)
    assert nframes == pytest.approx(tl.total_seconds * 30, abs=3)
    probe = subprocess.run(
        [frames.FFMPEG, "-hide_banner", "-i", str(out)], capture_output=True, text=True
    ).stderr
    assert "1080x1920" in probe and "Audio: aac" in probe
