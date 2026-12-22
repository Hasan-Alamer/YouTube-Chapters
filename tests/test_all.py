"""اختبارات بمقاطع مولدة وخادم رفع وهمي. تشغيل: python -m unittest discover tests"""
import ast
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).parent.parent))
import lang
import merger
import youtube


def make(path, color="red", d=3, size="320x180", fps=30, audio=True, args=(), pre=()):
    cmd = [merger.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s={size}:r={fps}:d={d}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=440:d={d}", "-c:a", "aac"]
    subprocess.run([*cmd, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "2", *args, str(path)], check=True)
    return path


def color_at(path, t):
    raw = subprocess.run([merger.FFMPEG, "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-vf", "crop=2:2,scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return "rgb"[max(range(3), key=lambda i: raw[i])] if max(raw[:3]) > 60 else "black"


class Language(unittest.TestCase):
    root = Path(__file__).parent.parent

    def test_every_message_is_translated(self):
        used = set(youtube.REASONS.values())
        for name in ("app.py", "merger.py", "youtube.py"):
            for node in ast.walk(ast.parse((self.root / name).read_text("utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t":
                    if isinstance(node.args[0], ast.Subscript):     # t(REASONS[...])
                        continue
                    self.assertIsInstance(node.args[0], ast.Constant, f"{name}:{node.lineno}")
                    used.add(node.args[0].value)
        self.assertEqual(used - set(lang.EN), set())
        self.assertEqual(set(lang.EN) - used, set())
        for ar, en in lang.EN.items():
            self.assertEqual(set(re.findall(r"{\w+}", ar)), set(re.findall(r"{\w+}", en)))
            self.assertIsNone(re.search("[\u0600-\u06ff]", en))

    def test_interface_strings(self):
        page = (self.root / "ui" / "index.html").read_text("utf-8")
        table = (self.root / "ui" / "strings.js").read_text("utf-8")
        keys = set(re.findall(r"^  (\w+): \[", table, re.M))
        used = set(re.findall(r'data-t="(\w+)"', page)) | set(re.findall(r'(?<!\w)t\("(\w+)"', page))
        self.assertEqual(used - keys, set())


class Chapters(unittest.TestCase):
    def test_basic(self):
        ch = merger.build_chapters(["a", "b", "c"], [65.5, 3600, 20])
        self.assertEqual([(merger.stamp(s), t) for s, t in ch], [("00:00", "a"), ("01:05", "b"), ("1:01:05", "c")])

    def test_short_clips_join(self):
        self.assertEqual(merger.build_chapters(["a", "b", "c", "d"], [4, 20, 15, 3]),
                         [(0, "a + b"), (24, "c + d")])

    def test_every_gap_is_long_enough(self):
        ch = merger.build_chapters([str(i) for i in range(50)], [9.99, 10.01, 10.5, 3.3, 27.9] * 10)
        starts = [s for s, _ in ch]
        self.assertTrue(all(b - a >= 10 for a, b in zip(starts, starts[1:])))
        self.assertEqual(starts[0], 0)

    def test_description_limit(self):
        ch = [(i * 60, "عنوان طويل جدا " * 6) for i in range(80)]
        text, short = merger.build_description(ch, "مقدمة <b>")
        self.assertTrue(short)
        self.assertLessEqual(len(text.encode()), 5000)
        self.assertEqual(text.count("\n"), 81)
        self.assertNotIn("<", text)
        with self.assertRaises(merger.MergeError):
            merger.build_description(ch * 5)

    def test_filename(self):
        self.assertEqual(merger.safe_filename('درس: 1/2 <x>?'), "درس 1 2 x")
        self.assertNotEqual(merger.safe_filename("CON").upper(), "CON")
        self.assertTrue(merger.safe_filename("???"))


class Merge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = d = Path(cls.tmp.name)
        jobs = {
            "r": lambda: make(d / "مقطع أول's.mp4", "red"),
            "g": lambda: make(d / "g.mp4", "lime"),
            "b": lambda: make(d / "b.mp4", "blue"),
            "silent": lambda: make(d / "silent.mkv", "lime", 2, "640x360", 25, audio=False),
            "tall": lambda: make(d / "tall.mov", "blue", 2, "180x320", 60),
            "hdr": lambda: make(d / "hdr.mp4", "red", 2, args=(
                "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", 
                "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc")),
            "webm": lambda: make(d / "live.webm", "red", 2, audio=False, args=("-c:v", "libvpx", "-live", "1")),
        }
        with ThreadPoolExecutor(3) as pool:
            cls.f = dict(zip(jobs, pool.map(lambda j: j(), jobs.values())))
        rot = d / "rot.mp4"
        subprocess.run([merger.FFMPEG, "-v", "error", "-display_rotation", "90", "-i", str(cls.f["r"]),
                        "-c", "copy", str(rot)], check=True)
        cls.f["rot"] = rot

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def merge(self, names, out):
        clips = [merger.probe(self.f[n]) for n in names]
        out = self.dir / out
        durations = merger.Merger().merge(clips, out)
        self.assertFalse(list(self.dir.glob(".merge-*")) and out.exists() is False)
        return clips, out, durations

    def check_joints(self, out, durations, colors):
        at = 0
        for d, c in zip(durations, colors):
            self.assertEqual(color_at(out, at + 0.2), c)
            self.assertEqual(color_at(out, at + d - 0.3), c)
            at += d
        self.assertAlmostEqual(merger.probe(out).duration, at, delta=0.2)

    def test_fast(self):
        clips = [merger.probe(self.f[n]) for n in "rgb"]
        self.assertTrue(merger.can_copy(clips))
        with mock.patch.object(merger.Merger, "_merge_encode", side_effect=AssertionError("re-encoded")):
            _, out, durations = self.merge("rgb", "fast.mp4")
        self.check_joints(out, durations, "rgb")

    def test_mixed(self):
        names = ["r", "silent", "tall", "webm", "hdr", "b"]
        clips, out, durations = self.merge(names, "mixed.mp4")
        self.assertFalse(merger.can_copy(clips))
        self.check_joints(out, durations, "rgbrrb")
        info = merger.probe(out)
        self.assertIsNotNone(info.audio_index)
        self.assertEqual((info.width, info.height), (640, 360))    # مقاس أكبر مقطع
        hashes = subprocess.run([merger.FFMPEG, "-v", "error", "-i", str(out), "-map", "0:v:0", "-c", "copy",
                                 "-f", "framehash", "-"], capture_output=True, text=True, check=True).stdout
        count = sum(not l.startswith("#") for l in hashes.splitlines())
        self.assertAlmostEqual(count, sum(c.duration * 60 for c in clips), delta=1)   # ما ضاع إطار

    def test_rotated_phone_clips_copy(self):
        with mock.patch.object(merger.Merger, "_merge_encode", side_effect=AssertionError("re-encoded")):
            clips, out, durations = self.merge(["rot", "rot"], "phone.mp4")
        made = merger.probe(out)
        self.assertEqual((made.width, made.height, made.angle), (180, 320, clips[0].angle))
        self.check_joints(out, durations, "rr")

    def test_copy_keeps_every_frame(self):
        def frames(path):
            return subprocess.run([merger.FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode",
                                   "passthrough", "-f", "framehash", "-"], capture_output=True, text=True, check=True
                                  ).stdout.splitlines()
        hashes = lambda path: [l.split(",")[-1].strip() for l in frames(path) if not l.startswith("#")]
        _, out, _ = self.merge("rgb", "exact.mp4")
        self.assertEqual(hashes(out), sum((hashes(self.f[n]) for n in "rgb"), []))

    def test_nothing_shrinks(self):
        def clip(w, h, d, fps=30):
            return merger.Clip("x", d, w, h, fps, 0, None, 0, False, False, True, ())
        cases = {
            ((1920, 1080, 100), (3840, 2160, 5)): (3840, 2160),
            ((1920, 1080, 100), (1080, 1920, 5)): (3414, 1920),
            ((1280, 720, 9), (1920, 1080, 5)): (1920, 1080),
        }
        for sizes, want in cases.items():
            clips = [clip(*s) for s in sizes]
            self.assertEqual(merger.pick_format(clips)[:2], want)
            self.assertEqual(merger.shrinks(clips), (False, False))
        self.assertEqual(merger.shrinks([clip(7680, 4320, 5)]), (True, False))
        self.assertEqual(merger.pick_format([clip(640, 360, 90, 25), clip(640, 360, 1, 59.94)])[2], (60000, 1001))

    def test_probe(self):
        rot = merger.probe(self.f["rot"])
        self.assertEqual((rot.width, rot.height, rot.angle % 180), (180, 320, 90))
        self.assertTrue(merger.probe(self.f["hdr"]).hdr)
        self.assertAlmostEqual(merger.probe(self.f["webm"]).duration, 2, delta=0.2)
        bad = self.dir / "bad.mp4"
        bad.write_text("not a video")
        with self.assertRaises(merger.MergeError):
            merger.probe(bad)

    def test_same_clip_twice(self):
        _, out, durations = self.merge("rgr", "twice.mp4")
        self.check_joints(out, durations, "rgr")

    def test_cancel(self):
        clips = [merger.probe(self.f[n]) for n in ("r", "silent")]
        m = merger.Merger(lambda f, msg: m.cancel())
        with self.assertRaises(merger.Cancelled):
            m.merge(clips, self.dir / "cancelled.mp4")
        self.assertFalse((self.dir / "cancelled.mp4").exists())


class FakeYouTube(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    log_message = lambda *a: None

    def reply(self, code, body=b"", **headers):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        s = self.server
        s.meta = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if s.reject:
            return self.reply(403, json.dumps({"error": {"message": "x", "errors": [{"reason": "quotaExceeded"}]}}).encode())
        self.reply(200, Location=f"http://127.0.0.1:{s.server_port}/session")

    def do_PUT(self):
        s = self.server
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        rng = self.headers["Content-Range"]
        if not rng.startswith("bytes */"):
            s.puts += 1
            if s.puts == 2:                     # ينقطع بعد ما وصله نص الجزء
                s.data += data[:len(data) // 2]
                return self.reply(503)
            assert int(rng.split()[1].split("-")[0]) == len(s.data), rng
            s.data += data
        if len(s.data) == int(rng.split("/")[1]):
            return self.reply(200, json.dumps({"id": "vid123", "status": {"privacyStatus": "private"}}).encode())
        self.reply(308, **({"Range": f"bytes=0-{len(s.data) - 1}"} if s.data else {}))


class Upload(unittest.TestCase):
    def setUp(self):
        self.server = s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeYouTube)
        s.data, s.puts, s.reject = b"", 0, False
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "v.mp4"
        self.file.write_bytes(bytes(range(256)) * 5000)
        for p in (mock.patch.object(youtube, "UPLOAD_URL", f"http://127.0.0.1:{s.server_port}/up"),
                  mock.patch.object(youtube, "CHUNK", 256 * 1024)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_resumes_after_drop(self):
        got = youtube.Uploader(requests.Session()).upload(self.file, "عنوان", "00:00 أ", "public", False)
        self.assertEqual(got, ("vid123", "private"))
        self.assertEqual(self.server.data, self.file.read_bytes())
        self.assertEqual(self.server.meta["status"], {"privacyStatus": "public", "selfDeclaredMadeForKids": False})
        self.assertEqual(self.server.meta["snippet"]["title"], "عنوان")

    def test_quota_message(self):
        self.server.reject = True
        with self.assertRaisesRegex(youtube.YouTubeError, "الحصة"):
            youtube.Uploader(requests.Session()).upload(self.file, "t", "d", "private", False)

    def test_client_file(self):
        with mock.patch.object(youtube, "DATA", Path(self.tmp.name)), \
             mock.patch.object(youtube, "CLIENT_FILE", Path(self.tmp.name) / "c.json"):
            bad = Path(self.tmp.name) / "web.json"
            bad.write_text('{"web": {}}')
            with self.assertRaises(youtube.YouTubeError):
                youtube.import_client(bad)
            bad.write_text('{"installed": {"client_id": "x"}}')
            youtube.import_client(bad)
            self.assertTrue(youtube.has_client())


if __name__ == "__main__":
    unittest.main()
