"""تسجيل الدخول بحسابات قوقل والرفع التلقائي عن طريق YouTube Data API."""
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

import requests
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from lang import t

DATA = Path(os.environ.get("APPDATA", Path.home())) / "YouTubeChapters"
CLIENT_FILE = DATA / "client_secret.json"
ACCOUNTS = DATA / "accounts"

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly"]
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
CHUNK = 16 * 1024 * 1024        # لازم يكون من مضاعفات 256 كيلوبايت
MAX_RETRIES = 8


class YouTubeError(Exception):
    """خطأ برسالة مفهومة تنعرض للمستخدم."""


class Cancelled(Exception):
    pass


REASONS = {
    "quotaExceeded": "خلصت الحصة اليومية للرفع التلقائي. جرب بكرة أو ارفع عن طريق موقع يوتيوب.",
    "rateLimitExceeded": "طلبات كثيرة في وقت قصير. انتظر شوي وجرب مرة ثانية.",
    "uploadLimitExceeded": "وصلت حد الرفع اليومي لقناتك على يوتيوب.",
    "youtubeSignupRequired": "هذا الحساب ما عنده قناة يوتيوب. أنشئ قناة أول.",
    "accessNotConfigured": "خدمة YouTube Data API v3 غير مفعلة في مشروع قوقل حقك.",
    "invalidTitle": "عنوان الفيديو غير مقبول في يوتيوب.",
    "invalidDescription": "وصف الفيديو غير مقبول في يوتيوب.",
}


def explain(response):
    try:
        error = response.json()["error"]
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        return t(REASONS[reason]) if reason in REASONS else t("يوتيوب رفض الطلب: {why}", why=error.get("message") or reason)
    except (ValueError, KeyError, TypeError, AttributeError):
        return t("يوتيوب رفض الطلب: {why}", why=response.status_code)


# ---------------------------------------------------------------- الحسابات

def has_client():
    return CLIENT_FILE.is_file()


def import_client(path):
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        ok = "client_id" in data["installed"]
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise YouTubeError(t("هذا مو الملف الصحيح. لازم يكون ملف JSON من نوع Desktop app من Google Cloud."))
    DATA.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, CLIENT_FILE)


def _account_file(account_id):
    if not re.fullmatch(r"[\w-]+", account_id or ""):
        raise YouTubeError(t("اختر حساب أول."))
    return ACCOUNTS / f"{account_id}.json"


def list_accounts():
    found = []
    for f in sorted(ACCOUNTS.glob("*.json")) if ACCOUNTS.is_dir() else []:
        try:
            found.append({"id": f.stem, "name": json.loads(f.read_text("utf-8"))["name"]})
        except (OSError, ValueError, KeyError):
            continue
    return found


def forget_account(account_id):
    _account_file(account_id).unlink(missing_ok=True)


def login():
    """يفتح المتصفح على صفحة اختيار الحساب، ويحفظ القناة المختارة."""
    if not has_client():
        raise YouTubeError(t("أضف ملف الربط من Google Cloud أول."))
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    try:
        creds = flow.run_local_server(
            port=0, prompt="select_account consent", timeout_seconds=300,
            authorization_prompt_message="",
            success_message=t("تم تسجيل الدخول. ارجع للبرنامج."))
    except Warning:
        raise YouTubeError(t("لازم توافق على كل الصلاحيات المطلوبة عشان يشتغل الرفع."))
    except Exception as e:
        raise YouTubeError(t("ما اكتمل تسجيل الدخول. جرب مرة ثانية.")) from e

    r = AuthorizedSession(creds).get(CHANNELS_URL, params={"part": "snippet", "mine": "true"}, timeout=30)
    if not r.ok:
        raise YouTubeError(explain(r))
    items = r.json().get("items")
    if not items:
        raise YouTubeError(t(REASONS["youtubeSignupRequired"]))
    account = {"id": items[0]["id"], "name": items[0]["snippet"]["title"]}
    ACCOUNTS.mkdir(parents=True, exist_ok=True)
    _account_file(account["id"]).write_text(json.dumps(
        {"name": account["name"], "token": json.loads(creds.to_json())}, ensure_ascii=False), "utf-8")
    return account


def session_for(account_id):
    try:
        saved = json.loads(_account_file(account_id).read_text("utf-8"))
        return AuthorizedSession(Credentials.from_authorized_user_info(saved["token"], SCOPES))
    except (OSError, ValueError, KeyError) as e:
        raise YouTubeError(t("الحساب غير محفوظ. سجل الدخول مرة ثانية.")) from e


# ---------------------------------------------------------------- الرفع

class Uploader:
    def __init__(self, session, on_progress=lambda fraction, message: None):
        self.session = session
        self.on_progress = on_progress
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _request(self, method, url, **kw):
        try:
            return self.session.request(method, url, timeout=(30, 300), allow_redirects=False, **kw)
        except RefreshError as e:
            raise YouTubeError(t("انتهى تسجيل الدخول لهذا الحساب. سجل الدخول مرة ثانية.")) from e

    def upload(self, path, title, description, privacy, made_for_kids):
        """يرفع الفيديو ويكمل من مكانه إذا انقطع النت. يرجع (رقم الفيديو، الخصوصية الفعلية)."""
        size = os.path.getsize(path)
        body = {
            "snippet": {"title": title, "description": description, "categoryId": "22"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": made_for_kids},
        }
        self.on_progress(0, t("أبدأ الرفع"))
        try:
            r = self._request("POST", UPLOAD_URL,
                              params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                              headers={"X-Upload-Content-Length": str(size),
                                       "X-Upload-Content-Type": "video/mp4"})
        except (requests.RequestException, TransportError) as e:
            raise YouTubeError(t("ما قدرت أتصل بيوتيوب. تأكد من النت.")) from e
        if not r.ok or "Location" not in r.headers:
            raise YouTubeError(explain(r))
        url = r.headers["Location"]

        sent, failures, ask = 0, 0, False
        with open(path, "rb") as f:
            while True:
                if self._cancel.is_set():
                    raise Cancelled
                try:
                    if ask:     # بعد انقطاع: نسأل يوتيوب كم وصله
                        r = self._request("PUT", url, headers={"Content-Range": f"bytes */{size}"})
                    else:
                        f.seek(sent)
                        data = f.read(CHUNK)
                        r = self._request("PUT", url, data=data, headers={
                            "Content-Range": f"bytes {sent}-{sent + len(data) - 1}/{size}"})
                except (requests.RequestException, TransportError):
                    r = None

                if r is not None and r.status_code in (200, 201):
                    video = r.json()
                    self.on_progress(1, t("تم الرفع"))
                    return video["id"], video.get("status", {}).get("privacyStatus", privacy)
                if r is not None and r.status_code == 308:
                    m = re.fullmatch(r"bytes=0-(\d+)", r.headers.get("Range", ""))
                    received = int(m[1]) + 1 if m else 0
                    if received > sent:
                        failures = 0
                    sent, ask = received, False
                    self.on_progress(sent / size, t("أرفع الفيديو"))
                    continue
                if r is not None and r.status_code < 500 and r.status_code != 429:
                    raise YouTubeError(explain(r))

                failures += 1
                if failures > MAX_RETRIES:
                    raise YouTubeError(t("انقطع الاتصال أكثر من مرة. تأكد من النت وجرب مرة ثانية."))
                self.on_progress(sent / size, t("انقطع الاتصال، أحاول أكمل من نفس المكان"))
                ask = True
                self._cancel.wait(min(60, 2 ** failures))
