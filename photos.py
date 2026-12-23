"""قراءة الصور وتجهيزها: كاملة بدون قص، بالاتجاه الصحيح والألوان الصحيحة."""
import io

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 300_000_000        # جوالات 200 ميقا بكسل

EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
SWAPPED = (5, 6, 7, 8)                      # قيم EXIF اللي تقلب الطول والعرض


def inspect(path):
    """يتأكد إن الصورة سليمة، ويرجع أبعادها مثل ما تنشاف."""
    with Image.open(path) as im:
        w, h = im.size
        if im.getexif().get(0x0112) in SWAPPED:
            w, h = h, w
        im.draft("RGB", (max(1, w // 8), max(1, h // 8)))   # يسرّع فحص JPEG
        im.load()
    return w, h


def moving(path):
    """صورة متحركة (أكثر من لقطة)؟"""
    with Image.open(path) as im:
        return getattr(im, "n_frames", 1) > 1


def _rgb(im):
    icc = im.info.get("icc_profile")
    if im.mode.startswith("I"):             # 16 بت رمادي
        im = im.convert("I").point(lambda v: v / 256).convert("L")
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        white = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(white, im).convert("RGB")
    if icc and im.mode in ("RGB", "CMYK"):  # مثل ألوان الآيفون Display P3
        try:
            return ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                             ImageCms.createProfile("sRGB"), outputMode="RGB")
        except ImageCms.PyCMSError:
            pass
    return im.convert("RGB")


def thumbnail(path, size):
    with Image.open(path) as im:
        im.draft("RGB", (size[0] * 2, size[1] * 2))
        im.thumbnail((size[0] * 2, size[1] * 2))
        im = _rgb(ImageOps.exif_transpose(im))
    im.thumbnail(size, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def fit_size(width, height, box_w, box_h):
    """أكبر مقاس يدخل كامل داخل الشاشة بنفس نسبة الصورة."""
    scale = min(box_w / width, box_h / height)
    return max(1, min(box_w, round(width * scale))), max(1, min(box_h, round(height * scale)))


def render(path, width, height, output):
    """يحط الصورة كاملة في نص شاشة بالمقاس المطلوب، والباقي أسود."""
    with Image.open(path) as im:
        im = _rgb(ImageOps.exif_transpose(im))
    size = fit_size(*im.size, width, height)
    if im.size != size:
        im = im.resize(size, Image.Resampling.LANCZOS)
    screen = Image.new("RGB", (width, height))
    screen.paste(im, ((width - size[0]) // 2, (height - size[1]) // 2))
    screen.save(output, compress_level=1)
