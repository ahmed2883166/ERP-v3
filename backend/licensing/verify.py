"""التحقق من ملف ترخيص موقّع — بلا شبكة وبلا أي خدمة خارجية.

ملف الترخيص (`.lic`) مستند JSON:

    {"format": "erp-v3-license/1", "alg": "Ed25519", "key_id": "...",
     "payload": {...}, "signature": "<base64url>"}

`signature` توقيع Ed25519 على التمثيل القانوني للـ`payload`. التحقق يحتاج
المفتاح العام فقط، وهو مضمَّن في البناء (`licensing/public_key.py`)؛ المفتاح
الخاص يبقى على جهاز المرخِّص ولا يدخل التطبيق ولا أي صورة Docker مسلَّمة.

هذا الملف لا يستورد Django: يُختبر وحده، وتستخدمه أداة الإصدار أيضًا.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import date, timedelta

FORMAT = "erp-v3-license/1"
# خوارزميتان: Ed25519 (أداة المرخِّص ببايثون) وRS256 (حزمة ويندوز المستقلة
# التي تعمل بلا بايثون ولا Docker عبر .NET). الملف يعلن خوارزميته في `alg`.
ALG = "Ed25519"
ALG_RSA = "RS256"
SUPPORTED_ALGS = (ALG, ALG_RSA)
RSA_KEY_PREFIX = "rsa2048:"
DEFAULT_THRESHOLD = 2
CLOCK_TOLERANCE_DAYS = 2


class LicenseError(Exception):
    """ملف ترخيص غير صالح — الرسالة عربية وجاهزة للعرض."""


def canonical_payload(payload: dict) -> bytes:
    """التمثيل الوحيد المعتمد للـpayload عند التوقيع والتحقق معًا."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def b64d(text: str) -> bytes:
    raw = str(text or "").strip()
    if not raw:
        raise LicenseError("قيمة base64 فارغة في ملف الترخيص.")
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, TypeError) as exc:
        raise LicenseError("قيمة base64 غير صالحة في ملف الترخيص.") from exc


def b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@dataclass(frozen=True)
class LicenseInfo:
    """بيانات الترخيص بعد فكّها والتحقق من توقيعها."""

    lic_id: str
    customer: str
    edition: str
    issued_on: date
    expires_on: date
    grace_days: int
    max_users: int
    max_branches: int
    threshold: int
    parts: dict = field(default_factory=dict)
    features: tuple = ()
    notes: str = ""

    @property
    def expires_with_grace(self) -> date:
        return self.expires_on + timedelta(days=max(0, self.grace_days))


@dataclass(frozen=True)
class Evaluation:
    """نتيجة تقييم الترخيص في لحظة معيّنة."""

    ok: bool
    reason: str
    message: str
    days_left: int
    expired: bool
    fingerprint_ok: bool
    matched: int
    required: int
    warning: str = ""
    info: LicenseInfo | None = None


def _as_date(value, name: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise LicenseError(f"تاريخ غير صالح في الترخيص ({name}).") from exc


def parse_document(document: dict) -> LicenseInfo:
    """يفكّ الحقول ويتحقق من شكلها — بلا تحقق من التوقيع."""
    if not isinstance(document, dict):
        raise LicenseError("ملف الترخيص ليس مستند JSON صالحًا.")
    if document.get("format") != FORMAT:
        raise LicenseError("صيغة ملف الترخيص غير معروفة لهذه النسخة من البرنامج.")
    payload = document.get("payload")
    if not isinstance(payload, dict):
        raise LicenseError("ملف الترخيص لا يحمل بيانات (payload).")
    fingerprint = payload.get("fingerprint") or {}
    parts = {str(k): str(v).strip() for k, v in (fingerprint.get("parts") or {}).items() if str(v or "").strip()}
    if not parts:
        raise LicenseError("الترخيص غير مربوط ببصمة جهاز.")
    return LicenseInfo(
        lic_id=str(payload.get("lic_id") or ""),
        customer=str(payload.get("customer") or ""),
        edition=str(payload.get("edition") or "standard"),
        issued_on=_as_date(payload.get("issued_on"), "issued_on"),
        expires_on=_as_date(payload.get("expires_on"), "expires_on"),
        grace_days=int(payload.get("grace_days") or 0),
        max_users=int(payload.get("max_users") or 0),
        max_branches=int(payload.get("max_branches") or 0),
        threshold=int(fingerprint.get("threshold") or DEFAULT_THRESHOLD),
        parts=parts,
        features=tuple(str(f) for f in (payload.get("features") or ())),
        notes=str(payload.get("notes") or ""),
    )


def load_public_key(public_key_b64: str):
    """يبني المفتاح العام من نصّه: Ed25519 خام، أو `rsa2048:<modulus>:<exponent>`."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    text = str(public_key_b64 or "").strip()
    if not text:
        raise LicenseError("المفتاح العام غير مضبوط في بناء البرنامج — لا يمكن التحقق من أي ترخيص.")
    if text.lower().startswith(RSA_KEY_PREFIX):
        parts = text.split(":")
        if len(parts) != 3:
            raise LicenseError("صيغة المفتاح العام غير صالحة.")
        modulus = int.from_bytes(b64d(parts[1]), "big")
        exponent = int.from_bytes(b64d(parts[2]), "big")
        try:
            return rsa.RSAPublicNumbers(exponent, modulus).public_key()
        except ValueError as exc:
            raise LicenseError("المفتاح العام في البناء غير صالح.") from exc
    try:
        return Ed25519PublicKey.from_public_bytes(b64d(text))
    except ValueError as exc:
        raise LicenseError("المفتاح العام في البناء غير صالح.") from exc


def verify_document(document: dict, public_key_b64: str) -> LicenseInfo:
    """يتحقق من التوقيع بالمفتاح العام ثم يعيد بيانات الترخيص."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    info = parse_document(document)
    algorithm = document.get("alg")
    if algorithm not in SUPPORTED_ALGS:
        raise LicenseError("خوارزمية توقيع غير مدعومة.")
    key = load_public_key(public_key_b64)
    signature = b64d(document.get("signature"))
    data = canonical_payload(document["payload"])
    try:
        if isinstance(key, Ed25519PublicKey):
            if algorithm != ALG:
                raise LicenseError("المفتاح المبني لا يطابق الخوارزمية المعلنة في الترخيص.")
            key.verify(signature, data)
        else:
            if algorithm != ALG_RSA:
                raise LicenseError("المفتاح المبني لا يطابق الخوارزمية المعلنة في الترخيص.")
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise LicenseError("توقيع الترخيص غير صحيح — الملف معدَّل أو ليس صادرًا عن المرخِّص.") from exc
    return info


def match_fingerprint(info: LicenseInfo, current_parts: dict) -> tuple[bool, int, int]:
    """يطابق بصمة الجهاز الحالية بأجزاء البصمة في الترخيص.

    العتبة تسمح بتغيير جزء واحد (قرص جديد، تحديث لوحة) دون تعطيل النسخة.
    """
    current = {str(k): str(v) for k, v in (current_parts or {}).items()}
    required = max(1, min(info.threshold, len(info.parts)))
    matched = sum(1 for k, v in info.parts.items() if current.get(k) and current.get(k) == v)
    return matched >= required, matched, required


def evaluate(info: LicenseInfo, *, today: date, current_parts: dict, last_seen: date | None = None) -> Evaluation:
    """يجمع التوقيع (تم قبلها) مع الصلاحية والبصمة وكشف رجوع ساعة الجهاز."""
    fingerprint_ok, matched, required = match_fingerprint(info, current_parts)
    days_left = (info.expires_on - today).days
    expired = today > info.expires_with_grace
    rolled_back = bool(last_seen and today < last_seen - timedelta(days=CLOCK_TOLERANCE_DAYS))

    warning = ""
    if not expired and days_left <= 30:
        warning = f"الترخيص ينتهي بعد {max(days_left, 0)} يومًا ({info.expires_on.isoformat()})."

    if not fingerprint_ok:
        reason, message = (
            "fingerprint",
            "الترخيص صادر لجهاز آخر — بصمة هذا الجهاز لا تطابق الترخيص.",
        )
    elif expired:
        reason, message = "expired", f"انتهت صلاحية الترخيص في {info.expires_on.isoformat()}."
    elif rolled_back:
        reason, message = "clock", "تاريخ جهاز السيرفر يسبق آخر تشغيل مسجَّل — راجع ضبط الساعة."
    else:
        reason, message = "ok", "الترخيص سارٍ."

    ok = reason == "ok"
    if ok and not expired and rolled_back:
        ok = False
    return Evaluation(
        ok=ok,
        reason=reason,
        message=message,
        days_left=days_left,
        expired=expired,
        fingerprint_ok=fingerprint_ok,
        matched=matched,
        required=required,
        warning=warning,
        info=info,
    )
