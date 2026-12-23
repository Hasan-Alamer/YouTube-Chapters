"""فحص المقاطع، دمجها في فيديو واحد، وحساب أجزاء يوتيوب (Chapters)."""
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg

import photos
from lang import t

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv",
              ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp", ".gif"}
MEDIA_EXTS = VIDEO_EXTS | photos.EXTS
PHOTO_SECONDS = 3

# شروط يوتيوب
MIN_CHAPTER_SECONDS = 10
MIN_CHAPTERS = 3
MAX_VIDEO_SECONDS = 12 * 3600
MAX_DESCRIPTION_BYTES = 5000
MAX_TITLE_CHARS = 100
MAX_SIDE = 3840

COMMON_FPS = [(24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1),
              (50, 1), (60000, 1001), (60, 1)]


class MergeError(Exception):
    """خطأ برسالة مفهومة تنعرض للمستخدم."""


class DiskFull(MergeError):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Clip:
    path: str
    duration: float
    width: int          # الأبعاد بعد التدوير، مثل ما تنشاف
    height: int
    fps: float
    video_index: int
    audio_index: int | None
    angle: int
    hdr: bool
    bt601: bool         # ألوان بالمعيار القديم، تحتاج تحويل إذا انخلطت مع غيرها
    copyable: bool      # الترميز ينفع ينحط في mp4 بدون تحويل
    signature: tuple    # المقاطع اللي لها نفس البصمة تندمج بدون إعادة ترميز
    photo: bool = False
    gif: bool = False   # صورة متحركة: تتكرر إذا كانت قصيرة


# ---------------------------------------------------------------- الفحص

def _seconds(h, m, s):
    return int(h) * 3600 + int(m) * 60 + float(s)


def _ffmpeg_text(args):
    r = subprocess.run([FFMPEG, "-hide_banner", *args], stdin=subprocess.DEVNULL,
                       capture_output=True, creationflags=NO_WINDOW)
    return r.returncode, r.stderr.decode("utf-8", "replace")


def probe(path):
    path = str(path)
    if not os.path.isfile(path):
        raise MergeError(t("الملف غير موجود"))
    suffix, gif, still = Path(path).suffix.lower(), None, False
    if suffix == ".gif":
        try:
            gif = photos.inspect(path)
            still = not photos.moving(path)
        except Exception:
            gif = None      # بعض المواقع تسمي الفيديو gif، فنقرأه كفيديو
    if suffix in photos.EXTS or still:
        try:
            w, h = photos.inspect(path)
        except Exception as e:
            raise MergeError(t("الصورة تالفة أو نوعها غير مدعوم")) from e
        return Clip(path=path, duration=PHOTO_SECONDS, width=w, height=h, fps=30, video_index=0, audio_index=None,
                    angle=0, hdr=False, bt601=False, copyable=False, signature=(), photo=True)
    _, text = _ffmpeg_text(["-i", path])

    video = audio = None
    for line in text.splitlines():
        m = re.match(r"\s*Stream #0:(\d+).*?: (Video|Audio): (.*)", line)
        if not m:
            continue
        index, kind, info = int(m[1]), m[2], m[3]
        if kind == "Video" and video is None and "attached pic" not in info:
            video = (index, info)
        elif kind == "Audio" and audio is None:
            audio = (index, info)
    if video is None:
        raise MergeError(t("ما فيه فيديو داخل هذا الملف"))

    index, info = video
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", info)
    if not size and not gif:
        raise MergeError(t("ما قدرت أقرأ أبعاد الفيديو"))
    w, h = gif or (int(size[1]), int(size[2]))
    fps_m = re.search(r"([\d.]+)(k?) fps", info) or re.search(r"([\d.]+)(k?) tbr", info)
    fps = float(fps_m[1]) * (1000 if fps_m[2] else 1) if fps_m else 30.0

    rot = re.search(r"rotation of (-?[\d.]+) degrees", text)
    angle = round(float(rot[1])) % 360 if rot else 0
    if angle in (90, 270):
        w, h = h, w

    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    duration = _seconds(d[1], d[2], d[3]) if d else 0.0
    if duration <= 0:
        # بعض التسجيلات ما ينكتب فيها الطول، فنقرأ الملف كامل
        _, scan = _ffmpeg_text(["-i", path, "-map", f"0:{index}", "-c", "copy", "-f", "null", "-"])
        times = re.findall(r"time=(\d+):(\d+):([\d.]+)", scan)
        duration = _seconds(*times[-1]) if times else 0.0
    if duration <= 0:
        raise MergeError(t("الملف فاضي أو تالف"))

    if gif:         # القصير يتكرر كامل عشان ينشاف
        duration *= max(1, math.ceil(PHOTO_SECONDS / duration - 0.01))

    vcodec = info.split()[0].strip(",")
    profile = re.match(r"\w+ \(([^)]*)\)", info)
    pix = re.search(r"\b((?:yuv|yuvj|gbr|rgb|bgr|nv|p0|gray)\w*(?:\([^)]*\))?)", info)
    sar = re.search(r"SAR (\d+:\d+)", info)
    tbn = re.search(r"([\d.]+k?) tbn", info)
    ainfo = audio[1] if audio else ""
    acodec = ainfo.split()[0].strip(",") if audio else None
    afmt = re.search(r"(\d+) Hz, ([^,]+)", ainfo)

    signature = (vcodec, profile and profile[1], pix and pix[1], (w, h), sar and sar[1],
                 tbn and tbn[1], angle, index, acodec, afmt and afmt.groups(), audio and audio[0])
    return Clip(
        path=path, duration=duration, width=w, height=h, fps=fps,
        video_index=index, audio_index=audio[0] if audio else None,
        angle=angle,
        bt601=bool(pix and re.search(r"smpte170m|bt470bg", pix[1])),
        hdr="arib-std-b67" in info or "smpte2084" in info,
        copyable=vcodec in ("h264", "hevc", "av1") and acodec in ("aac", "mp3", None),
        signature=signature,
        gif=bool(gif),
    )


def thumbnail(clip, size=(192, 108)):
    """صورة مصغرة كاملة بدون قص (JPEG)، أو None إذا ما قدر."""
    try:
        if clip.photo or clip.gif:
            return photos.thumbnail(clip.path, size)
        r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{min(1, clip.duration / 2):.2f}", "-i", clip.path,
                            "-map", f"0:{clip.video_index}", "-frames:v", "1", "-vf",
                            f"scale={size[0]}:{size[1]}:force_original_aspect_ratio=decrease",
                            "-f", "image2pipe", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-"],
                           stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW, timeout=20)
        return r.stdout or None
    except Exception:
        return None         # الصورة المصغرة شكلية، ما نوقف البرنامج عشانها


def can_copy(clips):
    """نقدر ندمج بسرعة وبدون فقد جودة؟"""
    return (all(c.copyable for c in clips)
            and len({c.signature for c in clips}) == 1)


# ---------------------------------------------------------------- الأجزاء والوصف

def title_from_path(path):
    return re.sub(r"[\s_]+", " ", Path(path).stem).strip() or t("مقطع")


def clean_title(text):
    """يوتيوب يرفض < و > ."""
    return re.sub(r"\s+", " ", text.replace("<", "").replace(">", "")).strip()


def stamp(seconds):
    s = int(seconds)
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def build_chapters(titles, durations, minor=None):
    """
    يرجع [(بداية بالثواني، عنوان)].
    يوتيوب يشترط 10 ثواني على الأقل لكل جزء، فالمقطع الأقصر ينضم للي بعده
    (والأخير ينضم للي قبله) بدل ما تختفي الأجزاء كلها.
    minor: صور ما سمّاها المستخدم، فاسمها ما يدخل في عنوان الجزء إلا إذا كان الجزء كله صور.
    """
    groups, start, elapsed, names = [], 0, 0.0, []
    for title, duration, small in zip(titles, durations, minor or [False] * len(titles)):
        names.append((clean_title(title) or (t("صورة") if small else t("مقطع")), small))
        elapsed += duration
        if int(elapsed) - start >= MIN_CHAPTER_SECONDS:
            groups.append((start, names))
            start, names = int(elapsed), []
    if names:
        if groups:
            groups[-1][1].extend(names)
        else:
            groups.append((start, names))

    def label(names):
        return " + ".join(n for n, small in names if not small) or names[0][0]
    return [(s, label(n)) for s, n in groups]


def build_description(chapters, extra=""):
    """يرجع (الوصف، هل انقصّت العناوين). الحد 5000 بايت والحرف العربي ياخذ 2."""
    extra = extra.replace("<", "").replace(">", "").strip()
    for limit in (None, 90, 70, 50, 40, 30, 22, 15):
        lines = []
        for start, title in chapters:
            if limit and len(title) > limit:
                title = title[:limit - 1].rstrip() + "…"
            lines.append(f"{stamp(start)} {title}")
        text = (extra + "\n\n" if extra else "") + "\n".join(lines)
        if len(text.encode("utf-8")) <= MAX_DESCRIPTION_BYTES:
            return text, limit is not None
    raise MergeError(t("الوصف أطول من حد يوتيوب (5000 بايت). قلل عدد المقاطع أو قصّر الوصف الإضافي."))


# ---------------------------------------------------------------- الدمج

def pick_format(clips, photos_full=True):
    """
    شكل الشاشة حسب أغلب المقاطع، ومقاس يكفي أكبر مقطع عشان ما ينصغر شي،
    وأعلى عدد إطارات (يوتيوب حده 60). الحد الأعلى 4K.
    photos_full: الصور تكبّر مقاس الفيديو عشان تبان بكامل دقتها.
    """
    shapes = defaultdict(float)
    videos = [c for c in clips if not c.photo and not c.gif]
    for c in videos:
        shapes[(c.width, c.height)] += c.duration
    if not videos:      # صور و GIF بس: شاشة عادية بالعرض أو بالطول حسب أغلبها
        for c in clips:
            shapes[(1080, 1920) if c.height > c.width else (1920, 1080)] += 1
    w, h = max(shapes, key=lambda s: (shapes[s], s[0] * s[1]))
    sizing = clips if photos_full else videos
    grow = max([max(c.width / w, c.height / h) for c in sizing] + ([] if videos else [1]))
    grow = min(grow, MAX_SIDE / max(w, h))
    w, h = (max(146, math.ceil(round(x * grow, 3) / 2) * 2) for x in (w, h))
    rates = [min(COMMON_FPS, key=lambda r: abs(r[0] / r[1] - c.fps)) for c in videos] or [(30, 1)] + [
        min(COMMON_FPS, key=lambda r: abs(r[0] / r[1] - c.fps)) for c in clips]
    return w, h, max(rates, key=lambda r: r[0] / r[1])


def shrinks(clips, photos_full=True):
    """يرجع (فيه مقطع بينصغر؟، فيه صورة بتنصغر؟) لأنها أكبر من مقاس الفيديو."""
    w, h, _ = pick_format(clips, photos_full)
    big = [c for c in clips if c.width > w or c.height > h]
    return any(not c.photo for c in big), any(c.photo for c in big)


_encoder = None


def video_encoder():
    """كرت NVIDIA إذا يشتغل، وإلا المعالج."""
    global _encoder
    if _encoder is None:
        nv = ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", "16",
              "-b:v", "0", "-spatial-aq", "1", "-profile:v", "high"]
        code, _ = _ffmpeg_text(["-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.2",
                                *nv, "-f", "null", "-"])
        _encoder = nv if code == 0 else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    return _encoder


def safe_filename(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:100].strip(" .")
    if not name or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name = f"video {name}".strip()
    return name


def unique_path(folder, title):
    base = safe_filename(title)
    path, n = Path(folder) / f"{base}.mp4", 2
    while path.exists():
        path, n = Path(folder) / f"{base} ({n}).mp4", n + 1
    return path


class Merger:
    def __init__(self, on_progress=lambda fraction, message: None):
        self.on_progress = on_progress
        self._cancel = threading.Event()
        self._proc = None

    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc and proc.poll() is None:
            proc.kill()

    def _run(self, args, length, start, share, message):
        """يشغل ffmpeg ويحدث التقدم من start إلى start+share."""
        if self._cancel.is_set():
            raise Cancelled
        with tempfile.TemporaryFile() as err:
            self._proc = proc = subprocess.Popen(
                [FFMPEG, "-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:1", "-y", *args],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
            if self._cancel.is_set():
                proc.kill()
            for raw in proc.stdout:
                m = re.match(rb"out_time_us=(\d+)", raw)
                if m:
                    done = min(1.0, int(m[1]) / 1e6 / max(length, 0.01))
                    self.on_progress(start + share * done, message)
            proc.wait()
            proc.stdout.close()
            err.seek(0)
            text = err.read().decode("utf-8", "replace").strip()
        if self._cancel.is_set():
            raise Cancelled
        if proc.returncode:
            if "No space left" in text:
                raise DiskFull(t("القرص امتلأ. فضّ مساحة وجرب مرة ثانية."))
            raise MergeError(t("فشل الدمج: {why}", why=text.splitlines()[-1] if text else t("خطأ غير معروف")))
        return text

    def merge(self, clips, output, photos_full=True):
        """يدمج المقاطع في output ويرجع مدة كل مقطع داخل الفيديو النهائي."""
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        copy = can_copy(clips)
        source = sum(os.path.getsize(c.path) for c in clips)
        if copy:
            need = source * 1.1
        else:       # الملفات المؤقتة + الفيديو النهائي
            w, h, (num, den) = pick_format(clips, photos_full)
            need = max(source * 2.5, sum(c.duration for c in clips) * w * h * num / den * 0.2 / 8 * 2)
        if shutil.disk_usage(output.parent).free < need:
            raise MergeError(t("المساحة ما تكفي. الدمج يحتاج تقريبا {gb} قيقا فاضية.", gb=f"{need / 1e9:.1f}"))

        work = Path(tempfile.mkdtemp(prefix=".merge-", dir=output.parent))
        try:
            result = work / "final.mp4"
            durations = None
            if copy:
                durations = self._merge_copy(clips, work, result)
            if durations is None:
                durations = self._merge_encode(clips, work, result, photos_full)
            os.replace(result, output)
            self.on_progress(1.0, t("تم الدمج"))
            return durations
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _concat(self, clips, work, result, start, share, message):
        listing = work / "list.txt"
        listing.write_text("".join(
            "file '{}'\n".format(str(c.path).replace("\\", "/").replace("'", "'\\''")) for c in clips
        ), encoding="utf-8")
        maps = ["-map", f"0:{clips[0].video_index}"]
        if clips[0].audio_index is not None:
            maps += ["-map", f"0:{clips[0].audio_index}"]
        self._run(["-f", "concat", "-safe", "0", "-i", str(listing), *maps, "-c", "copy",
                   "-map_metadata", "-1", str(result)],
                  sum(c.duration for c in clips), start, share, message)

    def _merge_copy(self, clips, work, result):
        """دمج سريع بدون إعادة ترميز. يرجع None إذا طلعت النتيجة غير سليمة."""
        total = sum(c.duration for c in clips)
        try:
            self._concat(clips, work, result, 0, 0.9, t("أدمج المقاطع (دمج سريع)"))
            made = probe(result)
            if (abs(made.duration - total) > 0.5 + 0.1 * len(clips)
                    or (made.width, made.height, made.angle) != (clips[0].width, clips[0].height, clips[0].angle)):
                return None
            at = 0.0
            for i, clip in enumerate(clips[:-1]):
                at += clip.duration
                self.on_progress(0.9 + 0.1 * i / len(clips), t("أتأكد من سلامة الفيديو"))
                if self._run(["-ss", f"{max(0, at - 1):.3f}", "-i", str(result), "-t", "3",
                              "-f", "null", "-"], 3, 0.9 + 0.1 * i / len(clips), 0, t("أتأكد من سلامة الفيديو")):
                    return None
        except MergeError as e:
            if isinstance(e, DiskFull):
                raise
            return None
        return [c.duration for c in clips]

    def _merge_encode(self, clips, work, result, photos_full):
        """يوحد المقاس والإطارات والصوت لكل مقطع، وبعدها يدمجها."""
        w, h, (num, den) = pick_format(clips, photos_full)
        total = sum(c.duration for c in clips)
        encoder, parts, done = video_encoder(), [], 0.0
        for i, c in enumerate(clips):
            tonemap = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                       "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv," if c.hdr else "")
            matrix = ":in_color_matrix=bt601:out_color_matrix=bt709" if c.bt601 else ""
            graph = (f"[0:{c.video_index}]{tonemap}"
                     f"scale=iw*sar:ih,scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
                     f":flags=lanczos+accurate_rnd+full_chroma_int:out_range=tv{matrix},"
                     f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=1,"
                     f"fps={num}/{den},format=yuv420p,"     # tpad عشان ما تضيع آخر الإطارات؛ و -t يقص الزايد
                     "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v];")
            source = ["-i", c.path]
            if c.gif:       # خلفية بيضاء مكان الشفاف، مثل الصور
                source = ["-stream_loop", "-1", "-i", c.path]
                graph = ("[0:0]format=rgba,split[g][b];[b]lutrgb=r=255:g=255:b=255:a=255[w];[w][g]overlay=format=rgb,"
                         f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
                         ":flags=lanczos+accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                         f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={num}/{den},"
                         "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v];")
            if c.photo:
                if self._cancel.is_set():
                    raise Cancelled
                image = work / "photo.png"
                try:
                    photos.render(c.path, w, h, image)
                except Exception as e:
                    raise MergeError(t("ما قدرت أقرأ الصورة: {name}", name=Path(c.path).name)) from e
                source = ["-framerate", f"{num}/{den}", "-i", str(image)]
                graph = ("[0:0]scale=flags=accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv,"
                         f"format=yuv420p,setsar=1,loop=loop=-1:size=1,fps={num}/{den},"
                         "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v];")
            if c.audio_index is None:
                source += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
                graph += "[1:a]anull[a]"
            else:
                graph += (f"[0:{c.audio_index}]aresample=48000:async=1:first_pts=0,"
                          "aformat=sample_fmts=fltp:channel_layouts=stereo,apad[a]")
            part = work / f"{i:04}.mp4"
            self._run([*source, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                       "-t", f"{c.duration:.3f}", *encoder, "-c:a", "aac", "-b:a", "320k",
                       "-map_metadata", "-1", "-map_chapters", "-1",
                       "-video_track_timescale", "90000", str(part)],
                      c.duration, 0.95 * done / total, 0.95 * c.duration / total,
                      t("أجهز الملف {i} من {n}", i=i + 1, n=len(clips)))
            done += c.duration
            parts.append(probe(part))
        self._concat(parts, work, result, 0.95, 0.05, t("أجمع المقاطع في فيديو واحد"))
        return [p.duration for p in parts]
