"""Media lab (library catalog batch 5, tree 18.3.7): real activation of the media layer. An audio or video file
with a caption: convert voice notes to MP3, trim («قص من 0:10 لـ 1:00»), extract audio from video, or read the
tags. ffmpeg does the work (already in the image); mutagen reads tags. All local, no models, no network, so it
runs on the free tier. Output comes back as Telegram documents."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import tempfile
from pathlib import Path

log = logging.getLogger("medialab")
WANTS = re.compile(r"(حول|حوّل)\w*\s*(لـ?|الى|إلى)?\s*(ام\s*بي\s*3|mp3|صوت)|قص|اقصى|اقطع|جزء\s*من|"
                   r"ا?ضغط|صغّ?ر\s*(ال)?حجم|قلّ?ل\s*(ال)?حجم|compress|(حول|حوّل)\w*\s*(لـ?|الى|إلى)\s*(wav|ogg|opus|mp4|webm)|استخرج\s*(ال)?صوت|طلع\s*(ال)?صوت\s*من|بيانات\s*(ال)?(صوت|فيديو|ملف)|معلومات\s*(ال)?(صوت|فيديو)|التاقات|الوسوم", re.I)
TRIM = re.compile(r"من\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*(ل|الى|إلى|لـ)\s*(\d{1,2}:\d{2}(?::\d{2})?)")
COMPRESS = re.compile(r"ا?ضغط|صغّ?ر\s*(ال)?حجم|قلّ?ل\s*(ال)?حجم|compress", re.I)
FMT = re.compile(r"(?:حول|حوّل)\w*\s*(?:لـ?|الى|إلى)\s*(wav|ogg|opus|mp4|webm)", re.I)
MAX_BYTES = 45 * 1024 * 1024


def wants(caption: str | None) -> bool:
    return bool(caption) and bool(WANTS.search(caption))


_encoders: str | None = None


async def _mp3_codec() -> str | None:
    """MP3 encoder this ffmpeg build actually has (libmp3lame/libshine/mp3_mf), or None. Cached."""
    global _encoders
    if _encoders is None:
        try:
            p = await asyncio.create_subprocess_exec("ffmpeg", "-hide_banner", "-encoders",
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, _ = await asyncio.wait_for(p.communicate(), timeout=30)
            _encoders = out.decode(errors="replace")
        except Exception:
            _encoders = ""
    return next((c for c in ("libmp3lame", "libshine", "mp3_mf") if c in _encoders), None)


def _mp3_args(codec: str) -> list[str]:
    return ["-codec:a", codec] + (["-q:a", "4"] if codec == "libmp3lame" else [])


async def _ff(args: list[str]) -> tuple[bool, str]:
    try:
        p = await asyncio.create_subprocess_exec("ffmpeg", "-y", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(p.communicate(), timeout=180)
        return p.returncode == 0, (err or b"").decode(errors="replace")[-400:]
    except Exception as e:
        return False, type(e).__name__


def _tags(path: str) -> str:
    try:
        import mutagen
        f = mutagen.File(path)
        if f is None:
            return "ما قدرت أقرا الوسوم."
        info = f.info
        lines = [f"المدة: {int(getattr(info, 'length', 0) // 60)}:{int(getattr(info, 'length', 0) % 60):02d}"]
        if getattr(info, "bitrate", None):
            lines.append(f"البث: {info.bitrate // 1000} كيلوبت")
        for k in ("title", "artist", "album"):
            v = f.tags.get(k) if f.tags else None
            if v:
                lines.append(f"{k}: {v[0] if isinstance(v, list) else v}")
        return "\n".join(lines)
    except Exception:
        return "ما قدرت أقرا الوسوم."


def _compress_or_convert(is_video: bool, fmt: str | None) -> tuple[list[str] | None, str, str]:
    """-> (ffmpeg output args, output filename, success note); args None = unsupported pairing."""
    if is_video and fmt in (None, "mp4"):
        return (["-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-crf", "28", "-preset", "veryfast",
                 "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"], "compressed.mp4", "ضغطت الفيديو (H.264، حد أقصى 720p)")
    if is_video and fmt == "webm":
        return (["-c:v", "libvpx", "-crf", "34", "-b:v", "0", "-c:a", "libopus"], "converted.webm", "حولته لـ webm")
    if not is_video and fmt in (None, "ogg", "opus"):
        return (["-vn", "-c:a", "libopus", "-b:a", "32k"], "audio.ogg", "ضغطت الصوت (Opus)" if fmt is None else "حولته لـ ogg")
    if not is_video and fmt == "wav":
        return (["-vn", "-c:a", "pcm_s16le"], "audio.wav", "حولته لـ wav")
    return None, "", ""


async def run(data: bytes, filename: str, caption: str) -> tuple[list[tuple[bytes, str]], str]:
    """-> ([(bytes, filename)], note). Empty files list means the note alone is the answer."""
    if len(data) > MAX_BYTES:
        return [], "الملف أكبر من 45 ميغا، ما قدرت أعالجه. جرب ملفا أقصر."
    is_video = filename.lower().endswith((".mp4", ".mkv", ".webm", ".mov", ".avi"))
    fm0 = FMT.search(caption)
    if fm0 and not COMPRESS.search(caption) and _compress_or_convert(is_video, fm0.group(1).lower())[0] is None:
        return [], "الصيغة هاي ما بحولها من هالنوع من الملفات (الفيديو لـ mp4/webm، والصوت لـ wav/ogg/mp3). قولي الصيغة المطلوبة."
    if shutil.which("ffmpeg") is None:
        if re.search(r"بيانات|معلومات|التاقات|الوسوم", caption):
            pass  # tags come from mutagen alone
        else:
            return [], ("أدوات الوسائط (ffmpeg) لسا مو موجودة بالنسخة المنشورة، فما قدرت نفّذ التحويل. "
                        "سجّلتها: أول ما تنضاف بترجع بتشتغل لحالها. هلق بقدر أعرضلك بيانات الملف إذا بدك.")
    with tempfile.TemporaryDirectory() as td:
        src = str(Path(td) / ("src" + Path(filename).suffix[:8]))
        Path(src).write_bytes(data)
        if re.search(r"بيانات|معلومات|التاقات|الوسوم", caption):
            return [], "معلومات الملف:\n" + _tags(src)
        m = TRIM.search(caption)
        if re.search(r"قص|اقصى|اقطع|جزء\s*من", caption) and m:
            codec = await _mp3_codec()
            if codec is None:
                return [], "القص بيشتغل، بس الترميز لـ MP3 مو متاح بالنسخة المنشورة (ffmpeg بلا مرمّز MP3). بقدر أعرضلك بيانات الملف هلق."
            out = str(Path(td) / "cut.mp3")
            ok, err = await _ff(["-i", src, "-ss", m.group(1), "-to", m.group(3), "-vn", *_mp3_args(codec), out])
            if ok and Path(out).stat().st_size > 100:
                return [(Path(out).read_bytes(), "cut.mp3")], f"قصيت الجزء من {m.group(1)} لـ {m.group(3)} وبعتته MP3."
            return [], f"ما قدرت أقص ({err.splitlines()[-1] if err else 'خطأ ffmpeg'}). تأكد من الأوقات بصيغة د:ث مثل «من 0:10 لـ 1:00»."
        fm = FMT.search(caption)
        if COMPRESS.search(caption) or fm:  # 13.3.2: compress (h264 CRF 28, 720p max) or convert formats, all local ffmpeg
            args, out_name, ok_msg = _compress_or_convert(is_video, fm.group(1).lower() if fm else None)
            if args is None:
                return [], "الصيغة هاي ما بحولها من هالنوع من الملفات (الفيديو لـ mp4/webm، والصوت لـ wav/ogg/mp3). قولي الصيغة المطلوبة."
            out = str(Path(td) / out_name)
            ok, err = await _ff(["-i", src, *args, out])
            if ok and Path(out).stat().st_size > 100:
                size = Path(out).stat().st_size
                return [(Path(out).read_bytes(), out_name)], f"{ok_msg} ({len(data) // 1024} ك.ب ← {size // 1024} ك.ب)."
            return [], f"ما قدرت أنفذ ({err.splitlines()[-1] if err else 'خطأ ffmpeg'}). جرب ملف تاني أو صيغة تانية."
        if is_video and re.search(r"استخرج|طلع", caption):
            codec = await _mp3_codec()
            if codec is None:
                return [], "استخراج الصوت بيشتغل، بس الترميز لـ MP3 مو متاح بالنسخة المنشورة (ffmpeg بلا مرمّز MP3). بقدر أعرضلك بيانات الملف هلق."
            out = str(Path(td) / "audio.mp3")
            ok, err = await _ff(["-i", src, "-vn", *_mp3_args(codec), out])
            if ok and Path(out).stat().st_size > 100:
                return [(Path(out).read_bytes(), "audio.mp3")], "استخرجت الصوت من الفيديو وبعتته MP3."
            return [], f"ما قدرت أستخرج الصوت ({err.splitlines()[-1] if err else 'خطأ ffmpeg'})."
        if re.search(r"(حول|حوّل)\w*\s*(لـ?|الى|إلى)?\s*(ام\s*بي\s*3|mp3|صوت)", caption):
            codec = await _mp3_codec()
            if codec is None:
                return [], "التحويل لـ MP3 مو متاح بالنسخة المنشورة: نسخة ffmpeg المثبتة بلا مرمّز MP3 (libmp3lame). سجّلتها، وبقدر هلق أعرضلك بيانات الملف أو أقصه بصيغته الأصلية."
            out = str(Path(td) / "converted.mp3")
            ok, err = await _ff(["-i", src, "-vn", *_mp3_args(codec), out])
            if ok and Path(out).stat().st_size > 100:
                return [(Path(out).read_bytes(), "converted.mp3")], "حولته لـ MP3."
            return [], f"ما قدرت أحوله ({err.splitlines()[-1] if err else 'خطأ ffmpeg'})."
    return [], "بقدر أحول لـ MP3، أقص جزءا («قص من 0:10 لـ 1:00»)، أستخرج الصوت من فيديو، أو أعرض البيانات. قولي شو بدك بالضبط."


class MediaLab:
    """Facade so telegram_bot can hold one object."""

    wants = staticmethod(wants)
    run = staticmethod(run)
