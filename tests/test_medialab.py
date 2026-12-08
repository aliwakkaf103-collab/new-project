import asyncio
import subprocess
import wave

import pytest

from app.medialab import MediaLab, wants


def make_wav(seconds=3, rate=8000):
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * rate * seconds)
    return buf.getvalue()


def test_wants_specific():
    for c in ("حوله لـ mp3", "قص من 0:10 لـ 1:00", "استخرج الصوت من الفيديو", "شو بيانات الصوت؟"):
        assert wants(c), c
    assert not wants("") and not wants(None) and not wants("لخص هالملف")


def test_convert_wav_to_mp3_real_ffmpeg():
    pytest.importorskip("mutagen")
    files, note = asyncio.run(MediaLab.run(make_wav(), "a.wav", "حوله لـ mp3"))
    assert files and files[0][1] == "converted.mp3" and files[0][0][:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")
    assert "MP3" in note


def test_trim_real_ffmpeg():
    files, note = asyncio.run(MediaLab.run(make_wav(4), "a.wav", "قص من 0:01 لـ 0:02"))
    assert files and "0:01" in note and files[0][1] == "cut.mp3"
    r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", "/dev/stdin"],
                       input=files[0][0], capture_output=True)
    dur = float(r.stdout.decode().strip() or 0)
    assert 0.5 < dur < 2.5


def test_tags_and_oversize_and_guidance():
    files, note = asyncio.run(MediaLab.run(make_wav(), "a.wav", "شو بيانات الصوت؟"))
    assert files == [] and "المدة" in note
    files, note = asyncio.run(MediaLab.run(b"x" * (45 * 1024 * 1024 + 1), "a.wav", "حوله لـ mp3"))
    assert files == [] and "45 ميغا" in note
    files, note = asyncio.run(MediaLab.run(make_wav(), "a.wav", "اعمل شي"))
    assert files == [] and "بقدر" in note
