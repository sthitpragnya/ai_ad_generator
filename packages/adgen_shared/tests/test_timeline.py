import pytest
from adgen_shared.timeline import (
    MAX_VO_SPEEDUP,
    RenderOptions,
    TimelineScene,
    build_timeline,
    estimate_timeline,
    estimate_vo_seconds,
    wrap_caption,
)
from pydantic import ValidationError


def scene(i, cut, clip=5.0, vo="", title=""):
    return TimelineScene(scene_id=f"s{i}", cut=cut, clip_seconds=clip, vo_line=vo, title=title)


def opts(**kw):
    base = {"end_card": False, "captions": True, "titles": True}
    return RenderOptions(**{**base, **kw})


def test_hard_cuts_play_each_clip_for_its_cut_back_to_back():
    tl = build_timeline([scene(1, 1.5), scene(2, 2.0), scene(3, 1.0)], opts(), {})
    assert [(c.start, c.out_point) for c in tl.clips] == [(0, 1.5), (1.5, 2.0), (3.5, 1.0)]
    assert all(c.in_point == 0 for c in tl.clips)
    assert tl.transitions == []
    assert tl.total_seconds == 4.5


def test_transition_takes_its_length_from_the_outgoing_handle_so_total_is_unchanged():
    tl = build_timeline([scene(1, 1.5), scene(2, 2.0)], opts(default_transition="crossfade"), {})
    assert tl.clips[0].out_point == pytest.approx(1.8)  # cut + 0.3s transition
    assert tl.clips[1].out_point == 2.0
    (t,) = tl.transitions
    assert (t.kind, t.at, t.seconds) == ("fade", 1.5, 0.3)
    assert tl.total_seconds == 3.5


def test_override_per_boundary_beats_the_default():
    tl = build_timeline(
        [scene(1, 2), scene(2, 2), scene(3, 2)],
        opts(default_transition="crossfade", transition_overrides={"s2": "dip_black"}),
        {},
    )
    assert [t.kind for t in tl.transitions] == ["fade", "fadeblack"]

    tl = build_timeline([scene(1, 2), scene(2, 2)], opts(transition_overrides={"s1": "slide"}), {})
    assert [t.kind for t in tl.transitions] == ["slideleft"]


def test_short_handle_clamps_the_transition_and_no_handle_falls_back_to_a_cut():
    tl = build_timeline(
        [scene(1, 2, clip=2.1), scene(2, 2, clip=2.0), scene(3, 2)],
        opts(default_transition="crossfade"),
        {},
    )
    assert tl.transitions[0].seconds == pytest.approx(0.1)
    assert len(tl.transitions) == 1  # scene 2 has no handle: hard cut
    assert any("Scene 2" in w and "hard cut" in w for w in tl.warnings)
    assert tl.total_seconds == 6


def test_transition_never_eats_more_than_half_the_incoming_scene():
    tl = build_timeline(
        [scene(1, 2), scene(2, 1.0)],
        opts(default_transition="crossfade", transition_seconds=0.5),
        {},
    )
    assert tl.transitions[0].seconds == 0.5
    tl = build_timeline(
        [scene(1, 2), scene(2, 0.5 + 0.5)],
        opts(default_transition="crossfade", transition_seconds=0.5),
        {},
    )
    assert tl.transitions[0].seconds <= 0.5


def test_clip_shorter_than_its_cut_holds_the_last_frame():
    tl = build_timeline([scene(1, 3, clip=2.0)], opts(), {})
    assert tl.clips[0].out_point == 2.0
    assert tl.clips[0].hold == 1.0
    assert tl.total_seconds == 3
    assert tl.warnings


def test_vo_lines_start_at_their_scene_and_spill_into_silent_scenes():
    scenes = [
        scene(1, 1.5, vo="Generation after generation"),
        scene(2, 2.0),
        scene(3, 1.5, vo="Hi"),
    ]
    tl = build_timeline(scenes, opts(), {"s1": 2.4, "s3": 0.5})
    assert [(v.scene_id, v.start, v.seconds, v.speed) for v in tl.voice] == [
        ("s1", 0, 2.4, 1.0),
        ("s3", 3.5, 0.5, 1.0),
    ]
    assert tl.warnings == []


def test_overlapping_vo_pushes_the_next_line_back_with_a_gap():
    scenes = [scene(1, 1.0, vo="a long line"), scene(2, 1.0, vo="next"), scene(3, 3.0)]
    tl = build_timeline(scenes, opts(), {"s1": 1.6, "s2": 0.8})
    assert tl.voice[1].start == pytest.approx(1.75)


def test_vo_overrun_is_sped_up_up_to_the_cap():
    scenes = [scene(1, 1.0, vo="a"), scene(2, 1.0, vo="b")]
    tl = build_timeline(scenes, opts(), {"s1": 1.1, "s2": 1.0})  # needs 2.25s in 2s
    assert 1.0 < tl.voice[0].speed <= MAX_VO_SPEEDUP
    assert tl.voice[-1].start + tl.voice[-1].seconds <= 2.0 + 1e-6
    assert tl.voice[0].seconds == pytest.approx(1.1 / tl.voice[0].speed, abs=1e-3)
    assert tl.hold_seconds == 0
    assert any("sped up" in w for w in tl.warnings)


def test_vo_still_over_after_max_speedup_holds_the_last_frame_and_warns():
    tl = build_timeline([scene(1, 1.0, vo="way too long")], opts(), {"s1": 3.0})
    assert tl.voice[0].speed == MAX_VO_SPEEDUP
    over = 3.0 / MAX_VO_SPEEDUP - 1.0
    assert tl.hold_seconds == pytest.approx(over, abs=0.1)
    assert tl.hold_seconds >= over
    assert tl.total_seconds == pytest.approx(1.0 + tl.hold_seconds)
    assert any("past the end" in w for w in tl.warnings)


def test_end_card_extends_the_ad_and_gives_vo_room():
    scenes = [scene(1, 1.0, vo="a"), scene(2, 1.0)]
    tl = build_timeline(scenes, opts(end_card=True, end_card_seconds=1.5), {"s1": 2.5})
    assert tl.end_card.start == 2.0 and tl.end_card.seconds == 1.5
    assert tl.total_seconds == 3.5
    assert tl.voice[0].speed == 1.0
    (t,) = tl.transitions  # always a crossfade into the end card, even with cut default
    assert t.kind == "fade" and t.at == 2.0
    assert tl.clips[-1].out_point == pytest.approx(1.0 + t.seconds)


def test_caption_and_title_cues():
    scenes = [scene(1, 2.0, vo="Generation after generation of cool", title="90s vibes")]
    tl = build_timeline(scenes, opts(), {"s1": 1.8})
    caps = [c for c in tl.cues if c.style == "caption"]
    titles = [c for c in tl.cues if c.style == "title"]
    assert (caps[0].start, caps[0].end) == (0, 1.8)
    assert caps[0].text == "Generation after\ngeneration of cool"
    assert (titles[0].start, titles[0].end, titles[0].text) == (0, 2.0, "90s vibes")

    tl = build_timeline(scenes, opts(captions=False, titles=False), {"s1": 1.8})
    assert tl.cues == []


def test_wrap_caption():
    assert wrap_caption("short") == "short"
    assert all(len(line) <= 32 for line in wrap_caption("word " * 20).split("\n"))


def test_estimates_use_text_length():
    assert estimate_vo_seconds("") == 0
    assert estimate_vo_seconds("x" * 30) == pytest.approx(2.0)
    tl = estimate_timeline([scene(1, 1.0, vo="Chill vibes, been for ages, forever")], opts())
    assert any("past the end" in w for w in tl.warnings)


def test_options_validation():
    with pytest.raises(ValidationError):
        RenderOptions(default_transition="spin")
    with pytest.raises(ValidationError):
        RenderOptions(transition_seconds=0.9)
    assert RenderOptions().end_card and RenderOptions().captions
