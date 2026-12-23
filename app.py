"""نافذة البرنامج: تربط الواجهة (ui/index.html) بالدمج والرفع."""
import base64
import ctypes
import json
import os
import subprocess
import sys
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path

import webview
from webview.dom import DOMEventHandler

import lang
import merger
import youtube
from lang import t

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
OUTPUT = Path.home() / "Videos" / "YouTube Chapters"
PRIVACY = ("public", "private", "unlisted")

# يفتح اختيار حساب قوقل، وبعده صفحة الرفع
CHOOSE_ACCOUNT_URL = ("https://accounts.google.com/AccountChooser?service=youtube&continue="
                      "https%3A%2F%2Fwww.youtube.com%2Fsignin%3Faction_handle_signin%3Dtrue%26next%3D%252Fupload")
LINKS = {
    "upload": CHOOSE_ACCOUNT_URL,
    "channels": "https://www.youtube.com/channel_switcher?next=%2Fupload",
    "verify": "https://www.youtube.com/verify",
    "cloud": "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
}
ERRORS = (merger.MergeError, youtube.YouTubeError)


class Guard:
    """يقفل ملفات القائمة عشان ما تنحذف ولا تنتقل بالغلط قبل الدمج. القراءة والتشغيل عاديين."""

    def __init__(self):
        self._open, self._lock = {}, threading.Lock()
        self._k = ctypes.WinDLL("kernel32")
        self._k.CreateFileW.restype = wintypes.HANDLE
        self._k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        self._k.CloseHandle.argtypes = (wintypes.HANDLE,)

    def keep(self, paths):
        """يقفل هذي الملفات بس، ويفك الباقي."""
        with self._lock:
            for p in set(self._open) - set(paths):
                self._k.CloseHandle(self._open.pop(p))
            for p in set(paths) - set(self._open):
                # قراءة، ونسمح لغيرنا يقرأ ويكتب بس ما يحذف
                handle = self._k.CreateFileW(p, 0x80000000, 1 | 2, None, 3, 0, None)
                if handle != ctypes.c_void_p(-1).value:
                    self._open[p] = handle


class Api:
    """كل دالة هنا تناديها الواجهة. الأسماء اللي تبدأ بـ _ ما توصل لها الواجهة."""

    def __init__(self):
        self._window = None
        self._guard = Guard()
        self._clips = {}            # المسار -> Clip
        self._lock = threading.Lock()
        self._job = {"status": "idle"}
        self._worker = None         # Merger أو Uploader الشغال
        self._merged = None         # آخر دمج: {"key", "path", "durations"}

    # ---- اللغة

    def get_language(self):
        try:
            saved = json.loads((youtube.DATA / "settings.json").read_text("utf-8"))["language"]
        except (OSError, ValueError, KeyError, TypeError):
            saved = "ar"
        self._apply_language(saved)
        return lang.current

    def set_language(self, code):
        self._apply_language(code)
        try:
            youtube.DATA.mkdir(parents=True, exist_ok=True)
            (youtube.DATA / "settings.json").write_text(json.dumps({"language": lang.current}), "utf-8")
        except OSError:
            pass        # ما انحفظت اللغة، بس البرنامج يكمل

    def _apply_language(self, code):
        lang.current = "en" if code == "en" else "ar"
        self._window.localization["global.quitConfirmation"] = t("فيه عملية شغالة. إذا قفلت البرنامج بتوقف. تقفله؟")
        self._window.set_title(t("دمج ورفع المقاطع"))

    # ---- المقاطع

    def pick_clips(self):
        exts = ";".join(f"*{e}" for e in sorted(merger.MEDIA_EXTS))
        paths = self._window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True, file_types=(f"Videos and photos ({exts})",))
        return self.add_paths(list(paths or []))

    def add_paths(self, paths):
        files = []
        for p in map(Path, paths):
            if p.is_dir():
                files += [f for f in p.iterdir() if f.suffix.lower() in merger.MEDIA_EXTS]
            else:
                files.append(p)

        def inspect(p):
            try:
                if p.suffix.lower() not in merger.MEDIA_EXTS:
                    raise merger.MergeError(t("هذا مو فيديو ولا صورة"))
                clip = merger.probe(p)
                return clip, {"path": str(p), "file": p.name, "title": merger.title_from_path(p),
                              "duration": clip.duration, "photo": clip.photo, "gif": clip.gif, "mtime": p.stat().st_mtime,
                              "size": f"{clip.width}×{clip.height}"}
            except (merger.MergeError, OSError) as e:
                return None, {"file": p.name, "error": str(e)}

        added, failed = [], []
        with ThreadPoolExecutor(4) as pool:
            for clip, info in pool.map(inspect, files):
                if clip:
                    self._clips[clip.path] = clip
                    added.append(info)
                else:
                    failed.append(info)
        return {"added": added, "failed": failed}

    def _chosen(self, items, options):
        """المقاطع بالترتيب، ومدة الصور حسب اختيار المستخدم."""
        try:
            seconds = min(60.0, max(1.0, float(options["seconds"])))
        except (KeyError, TypeError, ValueError):
            seconds = merger.PHOTO_SECONDS
        clips = [self._clips[i["path"]] for i in items]
        return [replace(c, duration=seconds) if c.photo else c for c in clips], options.get("full") is not False

    def thumbnail(self, path):
        data = merger.thumbnail(self._clips[path]) if path in self._clips else None
        return "data:image/jpeg;base64," + base64.b64encode(data).decode() if data else None

    def missing(self, paths):
        """يقفل ملفات القائمة، ويرجع اللي ما عادت في مكانها (انحذفت أو انتقلت)."""
        self._guard.keep([p for p in paths if p in self._clips])
        return [p for p in dict.fromkeys(paths) if not os.path.isfile(p)]

    def play(self, path):
        """يشغل الملف في برنامج ويندوز المعتاد. يرجع رسالة إذا ما قدر."""
        if path not in self._clips:
            return None
        name = Path(path).name
        if not os.path.isfile(path):
            return t("الملف مو في مكانه: {name}. شوف سلة المحذوفات، أو أضفه من مكانه الجديد.", name=name)
        try:
            os.startfile(path)
        except OSError:
            return t("ما فيه برنامج في ويندوز يفتح هذا الملف: {name}", name=name)
        return None

    def preview(self, items, extra, options):
        """الأجزاء والوصف والتنبيهات للترتيب الحالي."""
        clips, full = self._chosen(items, options)
        merged = self._merged if self._merged and self._merged["key"] == self._key(clips, full) else None
        durations = merged["durations"] if merged else [c.duration for c in clips]
        chapters = merger.build_chapters([i["title"] for i in items], durations,
                                         [(c.photo or c.gif) and not i.get("named") for c, i in zip(clips, items)])
        total, notes, error = sum(durations), [], None
        try:
            text, shortened = merger.build_description(chapters, extra) if clips else ("", False)
        except merger.MergeError as e:
            text, shortened, error = "", False, str(e)
        if total > merger.MAX_VIDEO_SECONDS:
            error = t("المجموع أطول من 12 ساعة، وهذا حد يوتيوب. شيل بعض المقاطع وارفعها في فيديو ثاني.")
        if clips and len(chapters) < merger.MIN_CHAPTERS:
            notes.append(t("يوتيوب ما يعرض الأجزاء إلا إذا كانت 3 أو أكثر، وكل جزء 10 ثواني أو أكثر."))
        elif any(c.photo and c.duration < merger.MIN_CHAPTER_SECONDS for c in clips):
            notes.append(t("الصور القصيرة تطلع داخل الجزء اللي جنبها، لأن يوتيوب ما يقبل جزء أقل من 10 ثواني."))
        elif len(chapters) < len(clips):
            notes.append(t("المقاطع الأقصر من 10 ثواني انضمت للجزء اللي جنبها، لأن يوتيوب ما يقبلها لحالها."))
        if shortened:
            notes.append(t("قصّرت العناوين في الوصف عشان ما يتعدى حد يوتيوب."))
        if total > 15 * 60:
            notes.append("verify")
        fast = bool(clips) and merger.can_copy(clips)
        target = None
        if clips and not fast:
            w, h, (num, den) = merger.pick_format(clips, full)
            target = {"size": f"{w}×{h}", "fps": round(num / den)}
            video_shrinks, photo_shrinks = merger.shrinks(clips, full)
            if photo_shrinks and full:
                notes.append(t("فيه صور أكبر من 4K. بتطلع كاملة بدون قص، بس بدقة 4K لأنها أعلى دقة في البرنامج."))
            if video_shrinks:
                notes.append(t("فيه مقطع أكبر من حد البرنامج (4K)، فبينصغر شوي. إذا تبيه بمقاسه الأصلي ارفعه لحاله."))
            if any(c.hdr for c in clips):
                notes.append(t("فيه مقاطع HDR مع مقاطع مختلفة عنها، فبتتحول للألوان العادية (SDR). إذا تبي تحافظ على HDR ادمجها لحالها."))
        return {"description": text, "chapters": len(chapters), "total": total, "notes": notes,
                "error": error, "fast": fast, "target": target, "ready": bool(merged)}

    @staticmethod
    def _key(clips, full):
        def stat(c):
            try:
                s = os.stat(c.path)
                return s.st_size, s.st_mtime_ns
            except OSError:
                return None
        return tuple((c.path, stat(c), c.duration) for c in clips), full or not any(c.photo or c.gif for c in clips)

    # ---- المهام الطويلة

    def _start(self, kind, work):
        with self._lock:
            if self._job["status"] == "running":
                return False
            job = self._job = {"kind": kind, "status": "running", "progress": 0, "message": ""}

        def report(fraction, message):
            job.update(progress=fraction, message=message)

        def run():
            self._window.confirm_close = True
            try:
                job["result"] = work(report)
                status = "done"
            except (merger.Cancelled, youtube.Cancelled):
                status = "cancelled"
            except ERRORS as e:
                job["error"], status = str(e), "error"
            except Exception as e:      # ما نبي النافذة تعلق بدون سبب واضح
                job["error"], status = t("صار خطأ غير متوقع: {why}", why=e), "error"
            self._worker = None
            self._window.confirm_close = False
            job["status"] = status

        threading.Thread(target=run, daemon=True).start()
        return True

    def job(self):
        return dict(self._job)

    def cancel(self):
        if self._worker:
            self._worker.cancel()

    def merge(self, items, title, options):
        clips, full = self._chosen(items, options)
        title = merger.clean_title(title)[:merger.MAX_TITLE_CHARS]

        def work(report):
            if not clips or not title:
                raise merger.MergeError(t("أضف مقاطع واكتب عنوان الفيديو أول."))
            for c in clips:
                if not os.path.isfile(c.path):
                    raise merger.MergeError(
                        t("الملف مو في مكانه: {name}. شوف سلة المحذوفات، أو أضفه من مكانه الجديد.", name=Path(c.path).name))
            key, old = self._key(clips, full), self._merged
            if old and old["key"] == key and os.path.isfile(old["path"]):
                path = Path(old["path"])        # نفس المقاطع: ما نعيد الدمج
                if not path.stem.startswith(merger.safe_filename(title)):
                    path = path.rename(merger.unique_path(OUTPUT, title))
                self._merged = {**old, "path": str(path)}
            else:
                self._worker = m = merger.Merger(report)
                path = merger.unique_path(OUTPUT, title)
                self._merged = {"key": key, "durations": m.merge(clips, path, full), "path": str(path)}
            return {"path": self._merged["path"], "title": title,
                    "size": os.path.getsize(self._merged["path"])}

        return self._start("merge", work)

    # ---- يوتيوب

    def accounts(self):
        return {"client": youtube.has_client(), "accounts": youtube.list_accounts()}

    def pick_client(self):
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("JSON (*.json)",))
        if not paths:
            return {}
        try:
            youtube.import_client(paths[0])
            return {"ok": True}
        except youtube.YouTubeError as e:
            return {"error": str(e)}

    def login(self):
        return self._start("login", lambda report: youtube.login())

    def forget(self, account_id):
        youtube.forget_account(account_id)

    def upload(self, account_id, title, description, privacy, made_for_kids):
        def work(report):
            if privacy not in PRIVACY or not isinstance(made_for_kids, bool):
                raise youtube.YouTubeError(t("اختر الخصوصية وهل الفيديو للأطفال أول."))
            if not self._merged or not os.path.isfile(self._merged["path"]):
                raise youtube.YouTubeError(t("ملف الفيديو المدموج غير موجود. ارجع وادمج مرة ثانية."))
            self._worker = u = youtube.Uploader(youtube.session_for(account_id), report)
            video_id, actual = u.upload(self._merged["path"], merger.clean_title(title), description,
                                        privacy, made_for_kids)
            return {"id": video_id, "privacy": actual, "wanted": privacy}
        return self._start("upload", work)

    # ---- أدوات

    def open_link(self, name):
        webbrowser.open(LINKS[name])

    def open_video(self, video_id):
        webbrowser.open(f"https://studio.youtube.com/video/{video_id}/edit")

    def show_file(self):
        if self._merged:
            subprocess.Popen(f'explorer /select,"{self._merged["path"]}"')

    def copy(self, text):
        """نسخ عن طريق ويندوز، لأن نسخ المتصفح ما يشتغل دايم داخل النافذة."""
        w = wintypes
        u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        k.GlobalAlloc.restype, k.GlobalAlloc.argtypes = w.HGLOBAL, (w.UINT, ctypes.c_size_t)
        k.GlobalLock.restype, k.GlobalLock.argtypes = w.LPVOID, (w.HGLOBAL,)
        k.GlobalUnlock.argtypes = (w.HGLOBAL,)
        u.SetClipboardData.argtypes = (w.UINT, w.HANDLE)
        data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
        if not u.OpenClipboard(None):
            return False
        try:
            u.EmptyClipboard()
            handle = k.GlobalAlloc(2, len(data))
            ctypes.memmove(k.GlobalLock(handle), data, len(data))
            k.GlobalUnlock(handle)
            return bool(u.SetClipboardData(13, handle))
        finally:
            u.CloseClipboard()


def create(api):
    window = webview.create_window(
        t("دمج ورفع المقاطع"), str(ROOT / "ui" / "index.html"), js_api=api,
        width=1180, height=820, min_size=(900, 620), text_select=True)
    api._window = window

    def on_drop(event):
        files = event.get("dataTransfer", {}).get("files", [])
        paths = [f["pywebviewFullPath"] for f in files if f.get("pywebviewFullPath")]
        if paths:
            window.evaluate_js(f"dropped({json.dumps(paths)})")

    def on_loaded():
        window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True, debounce=500)
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)

    window.events.loaded += on_loaded
    window.events.closed += api.cancel
    return window


if __name__ == "__main__":
    create(Api())
    webview.start()
