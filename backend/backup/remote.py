"""رفع النسخ الاحتياطية إلى وجهة خارجية (خارج الجهاز نفسه).

الوجهة الثانية القديمة (`BACKUP_SECONDARY_ROOT`) مجرد مجلد على درايف آخر:
لو ضاع الجهاز أو احترق المكتب، ضاعت النسختان معًا. هذا الملف يضيف وجهة
خارجية فعلية، كلها اختيارية ومعطّلة افتراضيًا:

  - Google Drive (OAuth بـrefresh token أو service account) — الحساب
    المجاني 15 جيجا، وهو الوجهة الطبيعية لأحمد.
  - أي تخزين متوافق مع S3 (Backblaze B2 / Cloudflare R2 / Wasabi).
  - WebDAV (Nextcloud، Box، أي خادم WebDAV).
  - SFTP (خادم أو NAS في مكان آخر) — يحتاج paramiko.

قواعد ثابتة:
  - لا يُرفع إلا ملف **مشفّر** (AES-256-GCM، crypto.py) ومعه بصمته
    `.sha256`؛ أي ملف غير مشفّر يُرفض قبل أي اتصال بالشبكة.
  - مفتاح التشفير **لا يُرفع أبدًا** مع النسخة: النسخة والمفتاح في مكان
    واحد = تشفير بلا معنى. الرفع يرفض أي ملف اسمه مفتاح أو أي مسار داخل
    مجلد المفاتيح.
  - بعد الرفع تُنزَّل النسخة من الوجهة وتُطابق بصمتها SHA-256 محليًا —
    «تم الرفع» بلا تحقق ليس نسخة.
  - فشل الرفع لا يفشل النسخة المحلية أبدًا: يُسجَّل `backup_remote_failed`
    في التنبيهات، والملف المحلي يبقى سليمًا.
  - الاحتفاظ على الوجهة البعيدة يحترم `keep_n` كما يحترمه المحلي.

كل الدوال هنا لا ترفع استثناءً إلى مسار النسخة: تعيد نتيجة صريحة
{configured, ok, uploaded, error, verified}.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from django.utils import timezone

from . import crypto
from .models import BackupSettings

logger = logging.getLogger(__name__)

BACKEND_GDRIVE = "gdrive"
BACKEND_S3 = "s3"
BACKEND_WEBDAV = "webdav"
BACKEND_SFTP = "sftp"
BACKEND_NONE = ""

BACKEND_CHOICES = (
    (BACKEND_NONE, "معطّلة"),
    (BACKEND_GDRIVE, "Google Drive"),
    (BACKEND_S3, "تخزين متوافق مع S3 (B2 / R2 / Wasabi)"),
    (BACKEND_WEBDAV, "WebDAV"),
    (BACKEND_SFTP, "SFTP"),
)

HTTP_TIMEOUT = 60
UPLOAD_TIMEOUT = 600
# أسماء لا تُرفع أبدًا: أي شيء يشبه ملف مفتاح.
_KEY_NAME_HINTS = ("encryption.key", ".key", "private.key", "credentials.json", "service_account")


class RemoteError(Exception):
    """خطأ وجهة خارجية — الرسالة بالعربية وتُعرض كما هي."""


@dataclass
class RemoteObject:
    name: str
    size: int
    modified: datetime.datetime | None


# ---------------------------------------------------------------------------
# HTTP مساعد
# ---------------------------------------------------------------------------


def _http(
    url: str,
    *,
    method: str = "GET",
    headers: dict | None = None,
    body=None,
    timeout: int = HTTP_TIMEOUT,
    expect=(200, 201, 204, 206, 207),
) -> tuple[int, bytes]:
    """طلب HTTP واحد. body: bytes أو ملف مفتوح (with Content-Length)."""
    request = urllib.request.Request(url, method=method, data=body)
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    if hasattr(body, "read") and not request.has_header("Content-length"):
        try:
            request.add_header("Content-Length", str(os.fstat(body.fileno()).st_size))
        except OSError:
            pass
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
            if response.status not in expect:
                raise RemoteError(f"استجابة غير متوقعة من الوجهة ({response.status}).")
            return response.status, data
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:400]
        except Exception:  # noqa: BLE001 — قراءة جسم الخطأ للتوضيح فقط
            detail = ""
        raise RemoteError(f"رفضت الوجهة الطلب ({exc.code}){': ' + detail if detail else ''}") from None
    except urllib.error.URLError as exc:
        raise RemoteError(f"تعذّر الاتصال بالوجهة: {exc.reason}") from None


def _require(config: dict, key: str, label: str):
    value = config.get(key)
    if value in (None, ""):
        raise RemoteError(f"إعداد الوجهة الخارجية ناقص: {label} ({key}).")
    return value


def _sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# الوجهات
# ---------------------------------------------------------------------------


class RemoteTarget:
    """واجهة وجهة خارجية: رفع/تنزيل/جرد/حذف باسم منطقي واحد."""

    name = ""

    def __init__(self, config: dict):
        self.config = config or {}

    # -- الواجهة --
    def upload(self, local_path, remote_name: str) -> None:  # pragma: no cover - واجهة
        raise NotImplementedError

    def download(self, remote_name: str, dest) -> None:  # pragma: no cover - واجهة
        raise NotImplementedError

    def list_objects(self, prefix: str = "") -> list[RemoteObject]:  # pragma: no cover - واجهة
        raise NotImplementedError

    def delete(self, remote_name: str) -> None:  # pragma: no cover - واجهة
        raise NotImplementedError

    def check(self) -> None:
        """اختبار اتصال خفيف (يُستخدم في «جرّب الاتصال»)."""
        self.list_objects(prefix="")


class GoogleDriveTarget(RemoteTarget):
    """Google Drive عبر REST مباشرة (بلا تبعيات إضافية).

    وضعان: service account (ملف JSON لمفتاح الخدمة) أو refresh token
    (client_id/client_secret/refresh_token) — الثاني هو المتاح لأحمد
    لأنه حساب Google شخصي وليس مساحة عمل.
    """

    name = BACKEND_GDRIVE
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    API = "https://www.googleapis.com/drive/v3"
    UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"

    def __init__(self, config: dict):
        super().__init__(config)
        self.folder_id = self.config.get("folder_id") or ""
        self._token = ""
        self._token_expiry = None
        self.mode = self.config.get("mode") or (
            "service_account" if self.config.get("credentials_file") else "refresh_token"
        )

    # -- المصادقة --
    def _service_account_token(self) -> str:
        credentials_file = _require(self.config, "credentials_file", "ملف مفتاح حساب الخدمة")
        try:
            data = json.loads(Path(credentials_file).read_text(encoding="utf-8"))
        except OSError as exc:
            raise RemoteError(f"تعذّرت قراءة ملف حساب خدمة Google Drive: {exc}") from None
        except json.JSONDecodeError:
            raise RemoteError("ملف حساب خدمة Google Drive ليس JSON صالحًا.") from None
        client_email = data.get("client_email")
        private_key = data.get("private_key")
        if not client_email or not private_key:
            raise RemoteError("ملف حساب الخدمة لا يحوي client_email أو private_key.")
        now = int(timezone.now().timestamp())
        header = {"alg": "RS256", "typ": "JWT"}
        claims = {
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/drive.file",
            "aud": self.TOKEN_URL,
            "iat": now,
            "exp": now + 3600,
        }
        signing_input = ".".join(_b64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims))
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        key = serialization.load_pem_private_key(private_key.encode(), password=None)
        signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
        assertion = f"{signing_input}.{_b64url(signature)}"
        body = urllib.parse.urlencode(
            {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}
        ).encode()
        _status, raw = _http(
            self.TOKEN_URL,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=body,
        )
        return json.loads(raw.decode()).get("access_token", "")

    def _refresh_token(self) -> str:
        body = urllib.parse.urlencode(
            {
                "client_id": _require(self.config, "client_id", "معرّف عميل OAuth"),
                "client_secret": _require(self.config, "client_secret", "سر عميل OAuth"),
                "refresh_token": _require(self.config, "refresh_token", "refresh token"),
                "grant_type": "refresh_token",
            }
        ).encode()
        _status, raw = _http(
            self.TOKEN_URL,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=body,
        )
        return json.loads(raw.decode()).get("access_token", "")

    def token(self) -> str:
        now = timezone.now()
        if self._token and self._token_expiry and now < self._token_expiry:
            return self._token
        token = self._service_account_token() if self.mode == "service_account" else self._refresh_token()
        if not token:
            raise RemoteError("لم تُرجع Google رمز وصول — راجع بيانات الاعتماد.")
        self._token = token
        self._token_expiry = now + datetime.timedelta(minutes=45)
        return token

    def _headers(self, extra=None) -> dict:
        headers = {"Authorization": f"Bearer {self.token()}"}
        headers.update(extra or {})
        return headers

    # -- البحث عن ملف بالاسم --
    def _find(self, remote_name: str) -> str | None:
        query = f"name = '{remote_name.replace(chr(39), chr(92) + chr(39))}' and trashed = false"
        if self.folder_id:
            query += f" and '{self.folder_id}' in parents"
        url = f"{self.API}/files?" + urllib.parse.urlencode(
            {"q": query, "fields": "files(id,name,size,modifiedTime)", "pageSize": "10"}
        )
        _status, raw = _http(url, headers=self._headers())
        files = json.loads(raw.decode() or "{}").get("files", [])
        return files[0]["id"] if files else None

    # -- الرفع --
    def upload(self, local_path, remote_name: str) -> None:
        local_path = Path(local_path)
        metadata = {"name": remote_name}
        if self.folder_id:
            metadata["parents"] = [self.folder_id]
        existing = self._find(remote_name)
        if existing:
            session_url = f"{self.UPLOAD_API}/files/{existing}?uploadType=resumable"
            method = "PATCH"
        else:
            session_url = f"{self.UPLOAD_API}/files?uploadType=resumable"
            method = "POST"
        size = local_path.stat().st_size
        request = urllib.request.Request(session_url, method=method, data=json.dumps(metadata).encode())
        for name, value in self._headers(
            {
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/octet-stream",
                "X-Upload-Content-Length": str(size),
            }
        ).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                location = response.headers.get("Location") or ""
        except urllib.error.HTTPError as exc:
            raise RemoteError(f"رفضت Google بدء جلسة الرفع ({exc.code}).") from None
        except urllib.error.URLError as exc:
            raise RemoteError(f"تعذّر الاتصال بـGoogle Drive: {exc.reason}") from None
        if not location:
            raise RemoteError("لم تُرجع Google عنوان جلسة الرفع.")
        with open(local_path, "rb") as handle:
            _http(
                location,
                method="PUT",
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)},
                body=handle,
                timeout=UPLOAD_TIMEOUT,
                expect=(200, 201, 308),
            )

    def download(self, remote_name: str, dest) -> None:
        file_id = self._find(remote_name)
        if not file_id:
            raise RemoteError(f"الملف {remote_name} غير موجود على Google Drive.")
        with open(dest, "wb") as out:
            request = urllib.request.Request(f"{self.API}/files/{file_id}?alt=media", headers=self._headers())
            with urllib.request.urlopen(request, timeout=UPLOAD_TIMEOUT) as response:
                shutil.copyfileobj(response, out, length=1024 * 1024)

    def list_objects(self, prefix: str = "") -> list[RemoteObject]:
        query = "trashed = false"
        if self.folder_id:
            query += f" and '{self.folder_id}' in parents"
        url = f"{self.API}/files?" + urllib.parse.urlencode(
            {"q": query, "fields": "files(id,name,size,modifiedTime)", "pageSize": "1000"}
        )
        _status, raw = _http(url, headers=self._headers())
        objects = []
        for item in json.loads(raw.decode() or "{}").get("files", []):
            name = item.get("name", "")
            if prefix and not name.startswith(prefix):
                continue
            modified = item.get("modifiedTime")
            objects.append(
                RemoteObject(
                    name=name,
                    size=int(item.get("size") or 0),
                    modified=datetime.datetime.fromisoformat(modified.replace("Z", "+00:00")) if modified else None,
                )
            )
        return objects

    def delete(self, remote_name: str) -> None:
        file_id = self._find(remote_name)
        if not file_id:
            return
        _http(f"{self.API}/files/{file_id}", method="DELETE", headers=self._headers())


def _b64url(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class S3Target(RemoteTarget):
    """أي تخزين متوافق مع S3 (B2 / R2 / Wasabi / MinIO) بتوقيع SigV4."""

    name = BACKEND_S3

    def __init__(self, config: dict):
        super().__init__(config)
        self.endpoint = _require(self.config, "endpoint_url", "عنوان الخدمة").rstrip("/")
        self.bucket = _require(self.config, "bucket", "اسم الحاوية (bucket)")
        self.region = self.config.get("region") or "us-east-1"
        self.access_key = _require(self.config, "access_key", "مفتاح الوصول")
        self.secret_key = _require(self.config, "secret_key", "المفتاح السري")
        self.prefix = (self.config.get("prefix") or "").strip("/")
        self.path_style = bool(self.config.get("path_style", True))

    # -- التوقيع --
    def _object_url(self, key: str, query: str = "") -> str:
        key = urllib.parse.quote(key, safe="/")
        if self.path_style:
            url = f"{self.endpoint}/{self.bucket}/{key}"
        else:
            parts = urllib.parse.urlsplit(self.endpoint)
            url = f"{parts.scheme}://{self.bucket}.{parts.netloc}/{key}"
        return f"{url}{('?' + query) if query else ''}"

    def _sign(self, method: str, url: str, payload_hash: str, extra_headers: dict | None = None) -> dict:
        parts = urllib.parse.urlsplit(url)
        amz_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        datestamp = amz_date[:8]
        canonical_uri = parts.path or "/"
        query_pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        canonical_query = "&".join(
            f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}" for k, v in sorted(query_pairs)
        )
        headers = {"host": parts.netloc, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
        for name, value in (extra_headers or {}).items():
            headers[name.lower()] = value
        signed = ";".join(sorted(headers))
        canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
        canonical_request = "\n".join([method, canonical_uri, canonical_query, canonical_headers, signed, payload_hash])
        scope = f"{datestamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode()).hexdigest(),
            ]
        )

        def _sign_key(key, message):
            return hmac.new(key, message.encode(), hashlib.sha256).digest()

        key = _sign_key(("AWS4" + self.secret_key).encode(), datestamp)
        key = _sign_key(key, self.region)
        key = _sign_key(key, "s3")
        key = _sign_key(key, "aws4_request")
        signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()
        out = {
            "Host": parts.netloc,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"
            ),
        }
        out.update(extra_headers or {})
        return out

    def _key(self, remote_name: str) -> str:
        return f"{self.prefix}/{remote_name}" if self.prefix else remote_name

    def upload(self, local_path, remote_name: str) -> None:
        local_path = Path(local_path)
        payload_hash = _sha256_file(local_path)
        url = self._object_url(self._key(remote_name))
        headers = self._sign("PUT", url, payload_hash, {"content-type": "application/octet-stream"})
        with open(local_path, "rb") as handle:
            _http(url, method="PUT", headers=headers, body=handle, timeout=UPLOAD_TIMEOUT)

    def download(self, remote_name: str, dest) -> None:
        url = self._object_url(self._key(remote_name))
        headers = self._sign("GET", url, hashlib.sha256(b"").hexdigest())
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=UPLOAD_TIMEOUT) as response, open(dest, "wb") as out:
                shutil.copyfileobj(response, out, length=1024 * 1024)
        except urllib.error.HTTPError as exc:
            raise RemoteError(f"تعذّر تنزيل {remote_name} من الوجهة ({exc.code}).") from None
        except urllib.error.URLError as exc:
            raise RemoteError(f"تعذّر الاتصال بالوجهة: {exc.reason}") from None

    def list_objects(self, prefix: str = "") -> list[RemoteObject]:
        key_prefix = self._key(prefix) if prefix else (f"{self.prefix}/" if self.prefix else "")
        query = urllib.parse.urlencode({"list-type": "2", "prefix": key_prefix, "max-keys": "1000"})
        url = (
            f"{self.endpoint}/{self.bucket}?{query}"
            if self.path_style
            else (f"{self.endpoint.replace('://', '://' + self.bucket + '.')}/?{query}")
        )
        headers = self._sign("GET", url, hashlib.sha256(b"").hexdigest())
        _status, raw = _http(url, headers=headers)
        root = ET.fromstring(raw.decode() or "<ListBucketResult/>")
        namespace = {"s3": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}
        objects = []
        for item in root.findall("s3:Contents", namespace) if namespace else root.findall("Contents"):
            key = item.findtext("s3:Key", default="", namespaces=namespace) if namespace else item.findtext("Key", "")
            size = (
                item.findtext("s3:Size", default="0", namespaces=namespace) if namespace else item.findtext("Size", "0")
            )
            modified = (
                item.findtext("s3:LastModified", default="", namespaces=namespace)
                if namespace
                else item.findtext("LastModified", "")
            )
            name = key[len(self.prefix) + 1 :] if self.prefix and key.startswith(self.prefix + "/") else key
            objects.append(
                RemoteObject(
                    name=name,
                    size=int(size or 0),
                    modified=datetime.datetime.fromisoformat(modified.replace("Z", "+00:00")) if modified else None,
                )
            )
        return objects

    def delete(self, remote_name: str) -> None:
        url = self._object_url(self._key(remote_name))
        headers = self._sign("DELETE", url, hashlib.sha256(b"").hexdigest())
        _http(url, method="DELETE", headers=headers)


class WebDavTarget(RemoteTarget):
    """WebDAV بسيط: PUT/GET/DELETE/PROPFIND."""

    name = BACKEND_WEBDAV

    def __init__(self, config: dict):
        super().__init__(config)
        self.base = _require(self.config, "url", "عنوان WebDAV").rstrip("/")
        self.username = self.config.get("username") or ""
        self.password = self.config.get("password") or ""
        self.prefix = (self.config.get("prefix") or "").strip("/")

    def _url(self, remote_name: str) -> str:
        parts = [self.base]
        if self.prefix:
            parts.append(urllib.parse.quote(self.prefix))
        if remote_name:
            parts.append(urllib.parse.quote(remote_name))
        return "/".join(parts)

    def _auth(self) -> dict:
        if not self.username:
            return {}
        import base64

        raw = f"{self.username}:{self.password}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}

    def _ensure_dir(self) -> None:
        if not self.prefix:
            return
        try:
            _http(self._url(""), method="MKCOL", headers=self._auth(), expect=(201, 405, 301, 200))
        except RemoteError:
            # موجودة أصلًا أو لا تسمح بـMKCOL — الرفع نفسه سيحكم.
            pass

    def upload(self, local_path, remote_name: str) -> None:
        self._ensure_dir()
        size = Path(local_path).stat().st_size
        headers = {**self._auth(), "Content-Type": "application/octet-stream", "Content-Length": str(size)}
        with open(local_path, "rb") as handle:
            _http(
                self._url(remote_name),
                method="PUT",
                headers=headers,
                body=handle,
                timeout=UPLOAD_TIMEOUT,
                expect=(200, 201, 204),
            )

    def download(self, remote_name: str, dest) -> None:
        request = urllib.request.Request(self._url(remote_name), headers=self._auth())
        try:
            with urllib.request.urlopen(request, timeout=UPLOAD_TIMEOUT) as response, open(dest, "wb") as out:
                shutil.copyfileobj(response, out, length=1024 * 1024)
        except urllib.error.HTTPError as exc:
            raise RemoteError(f"تعذّر تنزيل {remote_name} من WebDAV ({exc.code}).") from None
        except urllib.error.URLError as exc:
            raise RemoteError(f"تعذّر الاتصال بخادم WebDAV: {exc.reason}") from None

    def list_objects(self, prefix: str = "") -> list[RemoteObject]:
        body = (
            b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
            b"<d:getcontentlength/><d:getlastmodified/><d:resourcetype/></d:prop></d:propfind>"
        )
        headers = {**self._auth(), "Depth": "1", "Content-Type": "application/xml"}
        status, raw = _http(self._url(""), method="PROPFIND", headers=headers, body=body, expect=(207, 200))
        del status
        root = ET.fromstring(raw.decode() or "<multistatus/>")
        namespace = {"d": "DAV:"}
        objects = []
        for item in root.findall("d:response", namespace):
            href = item.findtext("d:href", default="", namespaces=namespace)
            name = urllib.parse.unquote(href.rstrip("/").rsplit("/", 1)[-1])
            if not name:
                continue
            props = item.find("d:propstat/d:prop", namespace)
            if props is None:
                continue
            if props.find("d:resourcetype/d:collection", namespace) is not None:
                continue
            if prefix and not name.startswith(prefix):
                continue
            size = props.findtext("d:getcontentlength", default="0", namespaces=namespace)
            modified = props.findtext("d:getlastmodified", default="", namespaces=namespace)
            parsed = None
            if modified:
                try:
                    from email.utils import parsedate_to_datetime

                    parsed = parsedate_to_datetime(modified)
                except (TypeError, ValueError):
                    parsed = None
            objects.append(RemoteObject(name=name, size=int(size or 0), modified=parsed))
        return objects

    def delete(self, remote_name: str) -> None:
        try:
            _http(self._url(remote_name), method="DELETE", headers=self._auth(), expect=(200, 204, 404))
        except RemoteError as exc:
            raise RemoteError(f"تعذّر حذف {remote_name} من WebDAV: {exc}") from None


class SftpTarget(RemoteTarget):
    """SFTP عبر paramiko (تبعية اختيارية — تُستورد عند الاستخدام فقط)."""

    name = BACKEND_SFTP

    def __init__(self, config: dict):
        super().__init__(config)
        try:
            import paramiko  # noqa: F401
        except ImportError:
            raise RemoteError(
                "رفع SFTP يحتاج حزمة paramiko على السيرفر: pip install paramiko. أو استخدم Google Drive / S3 / WebDAV."
            ) from None
        self.host = _require(self.config, "host", "اسم الخادم")
        self.port = int(self.config.get("port") or 22)
        self.username = _require(self.config, "username", "اسم المستخدم")
        self.password = self.config.get("password") or ""
        self.key_file = self.config.get("key_file") or ""
        self.remote_dir = (self.config.get("remote_dir") or "").strip("/")

    def _client(self):
        import paramiko

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            self.host,
            port=self.port,
            username=self.username,
            password=self.password or None,
            key_filename=self.key_file or None,
            timeout=HTTP_TIMEOUT,
        )
        return client

    def _remote_path(self, remote_name: str) -> str:
        return f"{self.remote_dir}/{remote_name}" if self.remote_dir else remote_name

    def upload(self, local_path, remote_name: str) -> None:
        client = self._client()
        try:
            sftp = client.open_sftp()
            if self.remote_dir:
                try:
                    sftp.stat(self.remote_dir)
                except OSError:
                    sftp.mkdir(self.remote_dir)
            sftp.put(str(local_path), self._remote_path(remote_name))
            sftp.close()
        finally:
            client.close()

    def download(self, remote_name: str, dest) -> None:
        client = self._client()
        try:
            sftp = client.open_sftp()
            sftp.get(self._remote_path(remote_name), str(dest))
            sftp.close()
        finally:
            client.close()

    def list_objects(self, prefix: str = "") -> list[RemoteObject]:
        client = self._client()
        try:
            sftp = client.open_sftp()
            objects = []
            for entry in sftp.listdir_attr(self.remote_dir or "."):
                if prefix and not entry.filename.startswith(prefix):
                    continue
                objects.append(
                    RemoteObject(
                        name=entry.filename,
                        size=int(entry.st_size or 0),
                        modified=datetime.datetime.fromtimestamp(entry.st_mtime, datetime.timezone.utc),
                    )
                )
            sftp.close()
            return objects
        finally:
            client.close()

    def delete(self, remote_name: str) -> None:
        client = self._client()
        try:
            sftp = client.open_sftp()
            sftp.remove(self._remote_path(remote_name))
            sftp.close()
        finally:
            client.close()


TARGETS = {
    BACKEND_GDRIVE: GoogleDriveTarget,
    BACKEND_S3: S3Target,
    BACKEND_WEBDAV: WebDavTarget,
    BACKEND_SFTP: SftpTarget,
}


def build_target(settings_obj) -> RemoteTarget | None:
    """يبني وجهة من إعدادات الشركة، أو None إن كانت معطّلة/غير مضبوطة."""
    if settings_obj is None or not getattr(settings_obj, "remote_enabled", False):
        return None
    backend = (getattr(settings_obj, "remote_backend", "") or "").strip()
    if not backend:
        return None
    factory = TARGETS.get(backend)
    if factory is None:
        raise RemoteError(f"وجهة خارجية غير معروفة: {backend}")
    config = getattr(settings_obj, "remote_config", None) or {}
    if not isinstance(config, dict):
        raise RemoteError("إعداد الوجهة الخارجية غير صالح (يجب أن يكون كائن JSON).")
    return factory(config)


# ---------------------------------------------------------------------------
# الحماية: لا مفتاح ولا ملف غير مشفّر إلى الوجهة
# ---------------------------------------------------------------------------


def assert_uploadable(path) -> None:
    """يرفض أي ملف غير مشفّر أو أي ملف يشبه مفتاح التشفير."""
    path = Path(path)
    lowered = path.name.lower()
    if any(hint in lowered for hint in _KEY_NAME_HINTS):
        raise RemoteError(
            "رُفض رفع ملف يبدو أنه مفتاح تشفير — المفتاح يبقى على جهاز المالك وحده، "
            "ولو رُفع مع النسخة صار التشفير بلا معنى."
        )
    try:
        key_dir = crypto.key_file_path().parent.resolve()
        if key_dir in path.resolve().parents:
            raise RemoteError("رُفض رفع ملف من مجلد المفاتيح — المفاتيح لا تُرفع أبدًا.")
    except OSError:
        pass
    if path.name.endswith(".sha256"):
        # ملف البصمة نص صريح بطبيعته (بصمة + ملخص الحزمة) ويُرفع مع نسخته
        # المشفّرة فقط: بلا نسخة مشفّرة بجواره لا معنى له.
        source = Path(str(path)[: -len(".sha256")])
        if not source.is_file() or not crypto.is_encrypted_file(source):
            raise RemoteError("رُفض رفع ملف بصمة بلا نسخة مشفّرة بجواره.")
        return
    if not crypto.is_encrypted_file(path):
        raise RemoteError("رُفض رفع ملف غير مشفّر إلى الوجهة الخارجية.")


# ---------------------------------------------------------------------------
# الرفع والتحقق والاحتفاظ
# ---------------------------------------------------------------------------


def _company_id(company):
    return company if isinstance(company, int) else getattr(company, "pk", None)


def _remote_names(primary_path: Path) -> list[Path]:
    """الملف وبصمته — البصمة تُرفع معه لتُتحقق بعد الرفع وفي أي استعادة."""
    names = [primary_path]
    sidecar = Path(str(primary_path) + ".sha256")
    if sidecar.is_file():
        names.append(sidecar)
    return names


def _verify_uploaded(target: RemoteTarget, local_path: Path) -> None:
    """ينزّل الملف من الوجهة ويطابق بصمته مع الأصل — «تم الرفع» بلا تحقق ليس نسخة."""
    expected = _sha256_file(local_path)
    handle, temp_name = tempfile.mkstemp(prefix=".erp-v3-remote-verify-")
    os.close(handle)
    try:
        target.download(local_path.name, temp_name)
        actual = _sha256_file(temp_name)
        if actual != expected:
            raise RemoteError(f"الملف المرفوع {local_path.name} لا يطابق بصمة الأصل — الرفع غير موثوق.")
    finally:
        try:
            os.unlink(temp_name)
        except OSError:
            pass


def prune_remote(target: RemoteTarget, *, prefix: str, keep: int, company=None) -> int:
    """يحذف الأقدم من الوجهة البعيدة ويحتفظ بآخر `keep` نسخة (لا يقل عن واحدة).

    البصمة `.sha256` تُحذف مع نسختها فقط، ونسخة محفوظة لا تفقد بصمتها.
    """
    from .services import backup_file_company_id

    keep = max(1, int(keep or 0))
    objects = [obj for obj in target.list_objects(prefix=prefix) if obj.name.endswith(".dump")]
    company_id = _company_id(company)
    if company_id is not None:
        objects = [obj for obj in objects if backup_file_company_id(obj.name) == company_id]
    objects.sort(
        key=lambda obj: obj.modified or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc), reverse=True
    )
    removed = 0
    for old in objects[keep:]:
        target.delete(old.name)
        try:
            target.delete(old.name + ".sha256")
        except RemoteError:
            logger.warning("تعذّر حذف بصمة النسخة البعيدة: %s", old.name)
        removed += 1
    return removed


def upload_backup(company, primary_path, *, prefix: str, keep: int) -> dict:
    """يرفع نسخة مشفّرة (وبصمتها) إلى الوجهة الخارجية ويتحقق منها ويقلّمها.

    لا يرفع استثناءً أبدًا ولا يمسّ الملف المحلي: فشل الوجهة الخارجية
    يُسجَّل في إعدادات الشركة ويظهر تنبيهًا مستقلًا (`backup_remote_failed`).
    """
    result = {"configured": False, "ok": False, "uploaded": [], "verified": False, "error": "", "pruned": 0}
    settings_obj = BackupSettings.objects.filter(company=company).first() if _company_id(company) else None
    if settings_obj is None or not settings_obj.remote_enabled or not settings_obj.remote_backend:
        return result
    result["configured"] = True
    primary_path = Path(primary_path)
    try:
        target = build_target(settings_obj)
        if target is None:
            raise RemoteError("الوجهة الخارجية مفعّلة بلا نوع وجهة — اختر Google Drive أو S3 أو WebDAV أو SFTP.")
        files = _remote_names(primary_path)
        for path in files:
            assert_uploadable(path)
        for path in files:
            target.upload(path, path.name)
            result["uploaded"].append(path.name)
        for path in files:
            _verify_uploaded(target, path)
        result["verified"] = True
        result["pruned"] = prune_remote(target, prefix=prefix, keep=keep, company=company)
        result["ok"] = True
    except (RemoteError, OSError, ValueError) as exc:
        result["error"] = str(exc)
        logger.warning("فشل رفع النسخة إلى الوجهة الخارجية: %s", exc)
    except Exception as exc:  # noqa: BLE001 — أي فشل غير متوقع لا يكسر النسخة المحلية
        result["error"] = f"خطأ غير متوقع في الوجهة الخارجية: {exc}"
        logger.exception("خطأ غير متوقع في الرفع إلى الوجهة الخارجية")
    settings_obj.last_remote_status = "OK" if result["ok"] else "FAILED"
    settings_obj.last_remote_error = result["error"]
    settings_obj.last_remote_at = timezone.now()
    settings_obj.save(update_fields=["last_remote_status", "last_remote_error", "last_remote_at", "updated_at"])
    return result


def remote_payload(settings_obj) -> dict:
    """ملخص حالة الوجهة الخارجية للشاشة — بلا أي سر."""
    if settings_obj is None:
        return {
            "enabled": False,
            "backend": "",
            "backend_display": "معطّلة",
            "last_status": "",
            "last_error": "",
            "last_at": None,
        }
    config = settings_obj.remote_config or {}
    safe_config = {
        key: value
        for key, value in config.items()
        if key not in {"secret_key", "password", "client_secret", "refresh_token", "private_key"}
    }
    return {
        "enabled": bool(settings_obj.remote_enabled),
        "backend": settings_obj.remote_backend,
        "backend_display": dict(BACKEND_CHOICES).get(settings_obj.remote_backend, settings_obj.remote_backend),
        "config": safe_config,
        "last_status": settings_obj.last_remote_status,
        "last_error": settings_obj.last_remote_error,
        "last_at": settings_obj.last_remote_at.isoformat() if settings_obj.last_remote_at else None,
    }


def validate_config(backend: str, config: dict) -> None:
    """يتحقق من اكتمال إعداد وجهة بلا أي اتصال شبكي.

    يُستخدم عند الحفظ: خطأ إعداد (حاوية ناقصة أو مفتاح غائب) يظهر في
    الشاشة فورًا بدل أن يُكتشف ليلًا وقت أول نسخة.
    """
    if not backend:
        raise RemoteError("اختر نوع الوجهة الخارجية (Google Drive أو S3 أو WebDAV أو SFTP).")
    factory = TARGETS.get(backend)
    if factory is None:
        raise RemoteError(f"وجهة خارجية غير معروفة: {backend}")
    if not isinstance(config, dict):
        raise RemoteError("إعداد الوجهة الخارجية غير صالح.")
    factory(config)


def generate_object_name(prefix: str, company_id: int | None) -> str:
    """اسم ملف بعيد فريد — نفس نمط أسماء النسخ المحلية."""
    stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    tag = f"-c{company_id}" if company_id else ""
    return f"{prefix}{tag}-{stamp}-{secrets.token_hex(4)}.dump"
