import pytest

from app.voice import LONG_AUDIO_BYTES, MAX_SEGMENTS, Voice, split_audio


def mk(tmp_path, seen, pieces=None, split_boom=False, stt_boom_on=None):
    async def stt(data, mime, key, model, context=""):
        seen.append((len(data), context))
        if stt_boom_on is not None and len(seen) == stt_boom_on:
            raise RuntimeError("stt down")
        return f"نص{len(seen)}"

    async def split(data, mime):
        if split_boom:
            raise RuntimeError("no ffmpeg")
        return pieces if pieces is not None else [(b"a" * 10, mime), (b"b" * 10, mime), (b"c" * 10, mime)]

    return Voice(str(tmp_path), stt_fn=stt, split_fn=split)


async def test_short_audio_is_one_call_and_never_split(tmp_path):
    seen = []
    v = mk(tmp_path, seen)
    assert await v.transcribe(b"x" * 1000, "audio/ogg", context="سياق") == "نص1"
    assert len(seen) == 1 and seen[0][1] == "سياق"


async def test_long_audio_is_split_transcribed_in_order_and_joined(tmp_path):
    seen = []
    v = mk(tmp_path, seen)
    out = await v.transcribe(b"x" * (LONG_AUDIO_BYTES + 1), "audio/ogg", context="سياق")
    assert out == "نص1 نص2 نص3" and [c for _n, c in seen] == ["سياق", "", ""]


async def test_split_failure_falls_back_to_whole_file(tmp_path):
    seen = []
    v = mk(tmp_path, seen, split_boom=True)
    assert await v.transcribe(b"x" * (LONG_AUDIO_BYTES + 1), "audio/ogg") == "نص1" and len(seen) == 1


async def test_segment_cap_bounds_the_work(tmp_path):
    seen = []
    pieces = [(b"p", "audio/ogg")] * (MAX_SEGMENTS + 5)
    v = mk(tmp_path, seen, pieces=pieces)
    await v.transcribe(b"x" * (LONG_AUDIO_BYTES + 1), "audio/ogg")
    assert len(seen) == MAX_SEGMENTS


async def test_one_failing_segment_surfaces_the_error_not_a_silent_gap(tmp_path):
    seen = []
    v = mk(tmp_path, seen, stt_boom_on=2)
    with pytest.raises(RuntimeError):
        await v.transcribe(b"x" * (LONG_AUDIO_BYTES + 1), "audio/ogg")


async def test_real_ffmpeg_split_makes_ordered_pieces(tmp_path):
    import shutil
    import subprocess
    ff = shutil.which("ffmpeg")
    if not ff:
        pytest.skip("ffmpeg not installed")
    wav = tmp_path / "t.ogg"
    subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=7", "-c:a", "libopus", str(wav)], check=True)
    parts = await split_audio(wav.read_bytes(), "audio/ogg", seconds=3)
    assert len(parts) >= 2 and all(len(b) > 100 for b, _m in parts)
