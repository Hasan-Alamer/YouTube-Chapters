"""اختبارات الصور: ما فيه قص، والألوان والدقة والمدة صحيحة."""
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageCms, ImageDraw

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import merger
import photos
from test_all import color_at, make

EDGES = {"top": (220, 30, 30), "bottom": (30, 200, 40), "left": (40, 60, 220), "right": (230, 210, 40)}


def framed(w, h):
    """صورة لكل طرف فيها لون، عشان ينكشف أي قص أو قلب."""
    im = Image.new("RGB", (w, h), (128, 128, 128))
    d, b = ImageDraw.Draw(im), max(8, min(w, h) // 25)
    d.rectangle((0, 0, b, h), EDGES["left"])
    d.rectangle((w - b, 0, w, h), EDGES["right"])
    d.rectangle((0, 0, w, b), EDGES["top"])
    d.rectangle((0, h - b, w, h), EDGES["bottom"])
    return im


def frame(path, t):
    info = merger.probe(path)
    raw = subprocess.run([merger.FFMPEG, "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-vf",
                          "scale=in_color_matrix=bt709:flags=accurate_rnd+full_chroma_int", "-pix_fmt", "rgb24",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return Image.frombytes("RGB", (info.width, info.height), raw)


class Photos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def near(self, got, want, by=8):
        self.assertTrue(all(abs(a - b) <= by for a, b in zip(got, want)), f"{got} != {want}")

    def check_whole(self, shown, w, h, by=8):
        """كل أطراف الصورة ظاهرة، وفي مكانها، وبنفس النسبة."""
        W, H = shown.size
        iw, ih = photos.fit_size(w, h, W, H)
        self.assertTrue(iw == W or ih == H)
        self.assertAlmostEqual(iw / ih, w / h, delta=0.02 * w / h)
        x, y, m = (W - iw) // 2, (H - ih) // 2, max(2, min(iw, ih) // 60)
        self.near(shown.getpixel((W // 2, y + m)), EDGES["top"], by)
        self.near(shown.getpixel((W // 2, y + ih - 1 - m)), EDGES["bottom"], by)
        self.near(shown.getpixel((x + m, H // 2)), EDGES["left"], by)
        self.near(shown.getpixel((x + iw - 1 - m, H // 2)), EDGES["right"], by)
        if x > 8:
            self.near(shown.getpixel((x // 2, H // 2)), (0, 0, 0))
        if y > 8:
            self.near(shown.getpixel((W // 2, y // 2)), (0, 0, 0))

    def test_never_cropped(self):
        sizes = {"land.jpg": (1600, 1200), "tall.png": (900, 1600), "square.webp": (1000, 1000),
                 "pano.jpg": (3000, 600), "phone.heic": (1200, 1600), "small.bmp": (300, 200)}
        for name, size in sizes.items():
            framed(*size).save(self.dir / name, quality=95)
        exif = Image.Exif()
        exif[0x0112] = 6                    # جوال مصور بالطول والملف محفوظ بالعرض
        framed(900, 1200).rotate(90, expand=True).save(self.dir / "turned.jpg", quality=95, exif=exif)
        sizes["turned.jpg"] = (900, 1200)

        clips = [merger.probe(self.dir / n) for n in sizes]
        self.assertEqual([(c.width, c.height) for c in clips], list(sizes.values()))
        self.assertTrue(all(c.photo and c.duration == 3 for c in clips))
        out = self.dir / "out.mp4"
        durations = merger.Merger().merge(clips, out)
        for d in durations:
            self.assertAlmostEqual(d, 3, delta=0.05)
        info = merger.probe(out)
        self.assertTrue(all(c.width <= info.width and c.height <= info.height for c in clips))
        at = 0
        for size, d in zip(sizes.values(), durations):
            for t in (at + 0.1, at + d - 0.2):
                with self.subTest(size=size, t=t):
                    self.check_whole(frame(out, t), *size)
            at += d

    def test_between_videos(self):
        framed(1200, 1600).save(self.dir / "p.jpg", quality=95)
        make(self.dir / "a.mp4", "red")
        make(self.dir / "b.mp4", "blue")
        clips = [merger.probe(self.dir / n) for n in ("a.mp4", "p.jpg", "b.mp4")]
        for full, want in ((True, (2846, 1600)), (False, (320, 180))):
            out = self.dir / f"{full}.mp4"
            durations = merger.Merger().merge(clips, out, full)
            info = merger.probe(out)
            self.assertEqual((info.width, info.height), want)
            self.assertIsNotNone(info.audio_index)
            self.assertEqual(color_at(out, durations[0] - 0.3), "r")
            # في المقاس الصغير الحافة 5 بكسل، فلونها يتأثر باللي جنبها
            self.check_whole(frame(out, durations[0] + 1.5), 1200, 1600, 8 if full else 16)
            self.assertEqual(color_at(out, sum(durations[:2]) + 0.3), "b")
            self.assertAlmostEqual(info.duration, 9, delta=0.2)

    def test_colours(self):
        def shown(im, name, **kw):
            im.save(self.dir / name, **kw)
            photos.render(self.dir / name, 64, 64, self.dir / "o.png")
            return Image.open(self.dir / "o.png").getpixel((32, 32))
        self.near(shown(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), "clear.png"), (255, 255, 255), 0)
        self.near(shown(Image.new("I;16", (50, 50), 32768), "deep.png"), (128, 128, 128), 1)
        self.near(shown(Image.new("L", (50, 50), 90), "grey.jpg"), (90, 90, 90), 1)
        self.assertGreater(shown(Image.new("CMYK", (50, 50), (0, 255, 255, 0)), "print.jpg")[0], 200)
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        self.near(shown(Image.new("RGB", (50, 50), (200, 64, 32)), "icc.png", icc_profile=srgb), (200, 64, 32), 1)

    def test_thumbnails(self):
        framed(1200, 1600).save(self.dir / "p.heic", quality=95)
        make(self.dir / "v.mp4", "blue")
        for name, size in (("p.heic", (81, 108)), ("v.mp4", (192, 108))):
            im = Image.open(io.BytesIO(merger.thumbnail(merger.probe(self.dir / name))))
            self.assertEqual(im.size, size)
        self.assertGreater(im.convert("RGB").getpixel((90, 50))[2], 200)
        gone = merger.probe(self.dir / "v.mp4")
        (self.dir / "v.mp4").unlink()
        self.assertIsNone(merger.thumbnail(gone))

    def gif(self, name, colors, ms=100, size=(200, 120), **kw):
        frames = [Image.new("RGBA", size, c) for c in colors]
        frames[0].save(self.dir / name, save_all=True, append_images=frames[1:], duration=ms, disposal=2, **kw)
        return merger.probe(self.dir / name)

    def test_gif(self):
        for kw in ({"loop": 0}, {}):        # القصير يتكرر، حتى لو الملف نفسه ما يتكرر
            c = self.gif("s.gif", ["red", "lime", "blue", "white"], **kw)
            self.assertTrue(c.gif and not c.photo)
            self.assertAlmostEqual(c.duration, 3.2, delta=0.01)
        self.assertAlmostEqual(self.gif("long.gif", ["red", "blue"], 2500).duration, 5, delta=0.01)
        self.assertTrue(self.gif("one.gif", ["red"]).photo)
        tiny = self.gif("tiny.gif", ["red", "blue"], size=(8, 8))
        self.assertEqual((tiny.width, tiny.height), (8, 8))
        make(self.dir / "v.mp4", "blue")
        (self.dir / "v.mp4").rename(self.dir / "video.gif")
        self.assertFalse(merger.probe(self.dir / "video.gif").gif)
        self.assertEqual(Image.open(io.BytesIO(merger.thumbnail(c))).size, (180, 108))

    def test_gif_merge(self):
        slow = self.gif("a.gif", [(200, 64, 32), (30, 60, 200)], 500, loop=0)
        clear = self.gif("c.gif", [(0, 0, 0, 0), (0, 0, 0, 0), (200, 64, 32)], [1000, 1000, 1500], loop=0)
        make(self.dir / "v.mp4", "blue")
        clips = [slow, clear, merger.probe(self.dir / "v.mp4")]
        self.assertEqual(merger.pick_format(clips[:2])[:2], (1920, 1080))
        out = self.dir / "o.mp4"
        d = merger.Merger().merge(clips, out)
        self.assertAlmostEqual(d[0], 3, delta=0.06)
        self.assertAlmostEqual(merger.probe(out).duration, sum(c.duration for c in clips), delta=0.2)
        for at, want in ((0.25, (200, 64, 32)), (0.75, (30, 60, 200)), (2.25, (200, 64, 32)), (2.75, (30, 60, 200)),
                         (d[0] + 0.5, (255, 255, 255)), (d[0] + 3, (200, 64, 32))):
            im = frame(out, at)
            self.near(im.getpixel((im.width // 2, im.height // 2)), want, 6)

    def test_guard(self):
        """الملف في القائمة ما ينحذف ولا مجلده، وينقرأ عادي، وبعد ما ينشال ينحذف."""
        import app
        folder = self.dir / "مجلد"
        folder.mkdir()
        one, two = folder / "a.png", folder / "b.png"
        for p in (one, two):
            framed(100, 80).save(p)
        api = app.Api()
        api.add_paths([str(one), str(two)])
        self.assertEqual(api.missing([str(one), str(two)]), [])
        for act in (one.unlink, two.unlink, lambda: folder.rename(self.dir / "x")):
            self.assertRaises(PermissionError, act)
        self.assertEqual(merger.probe(one).width, 100)
        api.missing([str(two)])
        one.unlink()
        self.assertRaises(PermissionError, two.unlink)
        self.assertEqual(api.missing([str(one), str(two)]), [str(one)])
        api.missing([])
        folder.rename(self.dir / "x")

    def test_broken_photo(self):
        good = io.BytesIO()
        framed(800, 600).save(good, "JPEG")
        (self.dir / "cut.jpg").write_bytes(good.getvalue()[:len(good.getvalue()) // 2])
        (self.dir / "fake.png").write_text("x")
        for name in ("cut.jpg", "fake.png"):
            with self.assertRaises(merger.MergeError):
                merger.probe(self.dir / name)

    def test_chapter_names(self):
        ch = merger.build_chapters(["IMG_1", "درس", "IMG_2", "IMG_3"], [3, 60, 3, 3], [True, False, True, True])
        self.assertEqual(ch, [(0, "درس")])
        ch = merger.build_chapters(["غلاف", "درس"], [3, 60], [False, False])
        self.assertEqual(ch, [(0, "غلاف + درس")])
        ch = merger.build_chapters([f"ص{i}" for i in range(8)], [3] * 8, [True] * 8)
        self.assertEqual(ch, [(0, "ص0"), (12, "ص4")])


if __name__ == "__main__":
    unittest.main()
