import shutil
import subprocess

import pytest

from app import medialab
from tests.test_medialab import FFMPEG, make_wav


def _has(enc: str) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return enc in r.stdout


def test_wants_new_phrases():
    for c in ("اضغط الفيديو", "ضغط هالملف", "صغّر الحجم", "قلل حجم الصوت", "حوله لـ wav", "حول إلى mp4"):
        assert medialab.wants(c), c
    assert not medialab.wants("شكرا")


def test_pairing_rules():
    assert medialab._compress_or_convert(True, None)[1] == "compressed.mp4"
    assert medialab._compress_or_convert(False, None)[1] == "audio.ogg"
    assert medialab._compress_or_convert(False, "wav")[1] == "audio.wav"
    assert medialab._compress_or_convert(True, "webm")[1] == "converted.webm"
    assert medialab._compress_or_convert(False, "mp4")[0] is None
    assert medialab._compress_or_convert(True, "wav")[0] is None


@FFMPEG
@pytest.mark.skipif(not _has("libopus"), reason="no opus encoder")
async def test_audio_compress_real_ffmpeg():
    data = make_wav(3, 16000)
    files, note = await medialab.run(data, "a.wav", "اضغط الصوت")
    assert files and files[0][1] == "audio.ogg" and len(files[0][0]) < len(data) and "ضغطت" in note


@FFMPEG
async def test_audio_to_wav_real_ffmpeg():
    files, note = await medialab.run(make_wav(1), "a.wav", "حوله لـ wav")
    assert files and files[0][1] == "audio.wav" and files[0][0][:4] == b"RIFF"


@FFMPEG
@pytest.mark.skipif(not _has("libx264"), reason="no x264")
async def test_video_compress_real_ffmpeg(tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=15:duration=2", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-crf", "10", str(src)], capture_output=True, check=True)
    data = src.read_bytes()
    files, note = await medialab.run(data, "v.mp4", "ضغط الفيديو")
    assert files and files[0][1] == "compressed.mp4" and len(files[0][0]) < len(data) and "ضغطت" in note


async def test_wrong_pairing_is_plain_not_a_refusal():
    files, note = await medialab.run(make_wav(1), "a.wav", "حوله لـ mp4")
    assert files == [] and "الصيغة" in note and "ما بقدر" not in note
