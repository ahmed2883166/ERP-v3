"""التحقق من ملف ترخيص العميل في حزمة Admrail ERP v3 المترجمة.

لماذا وحدة بلا Django؟ لأن الترخيص يُفحص قبل الخادم وقبل أي اتصال بقاعدة
بيانات (`manage.py license_check`)، ولأن الفحص نفسه يُختبر بلا قاعدة ولا
إعدادات. لا تستورد هذه الوحدة شيئًا من Django.

شكل ملف الترخيص — حقلان فقط:

    {
      "payload": "{\"customer\":\"...\",\"edition\":\"client\",\"issued\":\"2026-12-13\",\"expires\":\"2027-12-13\",\"machine\":\"\"}",
      "signature": "MEUCIQ..."
    }

`payload` نص JSON مضغوط، و`signature` توقيع ECDSA P-256 / SHA-256 على بايتات
`payload` نفسها (DER، base64). التوقيع يُنتَج بالمفتاح الخاص الذي يحتفظ به
البائع خارج المستودع (`build/package/make_license.py`)، والتحقق هنا بالمفتاح
العام في `core/license_key.py`.

الأثر: أي تعديل حرف واحد في payload — تاريخ انتهاء، اسم جهاز، اسم عميل —
يُبطل التوقيع، فلا يستطيع العميل تمديد ترخيصه بتحرير الملف.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from core.license_key import PUBLIC_KEY_PEM


class LicenseError(Exception):
    """خطأ ترخيص برسالة عربية جاهزة للعرض في نافذة تشغيل العميل."""


@dataclass(frozen=True)
class License:
    """بيانات ترخيص سليم بعد التحقق من التوقيع."""

    customer: str
    edition: str
    issued: date | None
    expires: date | None
    machine: str
    claims: dict[str, Any]

    def summary_ar(self) -> str:
        """سطر عربي واحد يصلح للطباعة عند نجاح الفحص."""
        parts = [f"العميل: {self.customer}"]
        if self.edition:
            parts.append(f"الإصدار: {self.edition}")
        parts.append(f"ينتهي: {self.expires.isoformat()}" if self.expires else "بلا تاريخ انتهاء")
        if self.machine:
            parts.append("مرتبط بجهاز محدد")
        return " — ".join(parts)

    def days_left(self, today: date) -> int | None:
        """الأيام المتبقية قبل الانتهاء، أو None لترخيص بلا تاريخ."""
        if self.expires is None:
            return None
        return (self.expires - today).days


@dataclass(frozen=True)
class LicenseStatus:
    """حالة الترخيص كما تُعرض للعميل: سليم، أو سبب العمل بوضع القراءة فقط.

    القاعدة التي بُني عليها (قرار أحمد، ١٧ ديسمبر): **بيانات العميل لا تُحبس
    مقابل فلوس**. ترخيص منتهٍ أو ناقص أو تالف لا يمنع القراءة ولا النسخ ولا
    الاسترجاع؛ يمنع الكتابة الجديدة وحدها حتى يُجدَّد الترخيص. لذلك لا يوجد
    في هذه الوحدة مسار «ارفض كل شيء»: كل خلل يُعبَّر عنه بـ`ok=False` مع سبب.
    """

    ok: bool
    reason: str
    message: str
    license: License | None = None

    @property
    def read_only(self) -> bool:
        """البرنامج يعمل لكن بلا كتابة (كل حالة غير سليمة)."""
        return not self.ok


def _load_public_key(public_key_pem: str) -> ec.EllipticCurvePublicKey:
    """مفتاح التحقق العام، أو خطأ عربي إن كان الملف نائبًا أو تالفًا."""
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise LicenseError("مفتاح التحقق من الترخيص غير صالح داخل البرنامج — أعد بناء الحزمة بمفتاح عام صحيح.") from exc
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise LicenseError("مفتاح التحقق من الترخيص ليس مفتاح ECDSA — أعد بناء الحزمة بمفتاح صحيح.")
    return key


def _decode_signature(raw_signature: Any) -> bytes:
    if not isinstance(raw_signature, str) or not raw_signature.strip():
        raise LicenseError("ملف الترخيص لا يحمل توقيعًا — الملف ناقص أو ليس ترخيصًا صادرًا من Admrail.")
    try:
        return base64.b64decode(raw_signature.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LicenseError("توقيع الترخيص ليس base64 صالحًا — الملف تالف أو معدّل.") from exc


def _parse_claims(payload: str) -> dict[str, Any]:
    try:
        claims = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LicenseError("بيانات الترخيص غير مقروءة (JSON غير صالح) — الملف تالف أو معدّل.") from exc
    if not isinstance(claims, dict):
        raise LicenseError("بيانات الترخيص ليست كائن JSON — الملف تالف أو معدّل.")
    customer = claims.get("customer")
    if not isinstance(customer, str) or not customer.strip():
        raise LicenseError("الترخيص بلا اسم عميل — راجع المورّد.")
    return claims


def _parse_date(value: Any, field: str) -> date | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise LicenseError(f"حقل «{field}» في الترخيص ليس تاريخًا بصيغة YYYY-MM-DD.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise LicenseError(f"حقل «{field}» في الترخيص ليس تاريخًا بصيغة YYYY-MM-DD.") from exc


def parse_license(raw: bytes, *, public_key_pem: str = PUBLIC_KEY_PEM) -> License:
    """يتحقق من التوقيع ويُرجع البيانات — بلا فحص تاريخ أو جهاز.

    التوقيع يُفحص على بايتات `payload` كما وردت في الملف نصًّا (UTF-8) قبل أي
    إعادة تنسيق، فأي تغيير في النص يُبطل التوقيع.
    """
    try:
        document = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LicenseError("ملف الترخيص غير مقروء (ليس JSON بترميز UTF-8) — الملف تالف.") from exc
    if not isinstance(document, dict):
        raise LicenseError("ملف الترخيص ليس كائن JSON — الملف تالف.")

    payload = document.get("payload")
    if not isinstance(payload, str) or not payload.strip():
        raise LicenseError("ملف الترخيص لا يحمل بيانات (payload) — الملف ناقص أو ليس ترخيصًا صادرًا من Admrail.")
    signature = _decode_signature(document.get("signature"))

    public_key = _load_public_key(public_key_pem)
    try:
        public_key.verify(signature, payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise LicenseError("توقيع الترخيص غير صحيح — الملف معدّل أو ليس ترخيصًا صادرًا من Admrail.") from exc

    claims = _parse_claims(payload)
    machine = claims.get("machine")
    edition = claims.get("edition")
    return License(
        customer=str(claims["customer"]).strip(),
        edition=str(edition).strip() if isinstance(edition, str) else "",
        issued=_parse_date(claims.get("issued"), "issued"),
        expires=_parse_date(claims.get("expires"), "expires"),
        machine=str(machine).strip() if isinstance(machine, str) else "",
        claims=claims,
    )


def local_today() -> date:
    """تاريخ اليوم بالتوقيت المحلي للجهاز.

    تاريخ ساعة الخادم بتوقيت UTC ممنوع في كود المشروع (فحص
    core.tests_fixes25g7): تواريخ المستندات بتوقيت المستخدم لا بساعة الخادم.
    وهذه الوحدة بلا Django عمدًا (تُفحص قبل الإعدادات)، فلا تستخدم
    timezone.localdate.
    """
    return datetime.now().astimezone().date()


def evaluate_bytes(
    raw: bytes,
    *,
    public_key_pem: str = PUBLIC_KEY_PEM,
    today: date | None = None,
    machine_id: str = "",
) -> LicenseStatus:
    """التوقيع + تاريخ الانتهاء + ارتباط الجهاز، **بلا رفع استثناء**.

    هذه هي نقطة الحقيقة الواحدة لكل قارئ للترخيص (البوابة، الحدود، فحص
    التشغيل). كل خلل يرجع حالة `ok=False` بسبب واضح، فلا يُترجم خلل ترخيص
    في أي مسار إلى منع العميل من قراءة بياناته.
    """
    try:
        license_ = parse_license(raw, public_key_pem=public_key_pem)
    except LicenseError as exc:
        return LicenseStatus(False, "invalid", str(exc))
    day = today or local_today()
    expires = license_.expires
    if expires is not None and day > expires:
        return LicenseStatus(
            False,
            "expired",
            (
                f"انتهى الترخيص في {expires.isoformat()} — راجع المورّد لتجديده. "
                "البرنامج يعمل الآن بوضع القراءة فقط: كل بياناتك مقروءة، والنسخ الاحتياطي والاسترجاع مسموحان دائمًا."
            ),
            license_,
        )
    if license_.machine:
        given = (machine_id or "").strip()
        if not given:
            return LicenseStatus(
                False,
                "machine",
                "الترخيص مرتبط بجهاز محدد، ولم يصل معرّف الجهاز — شغّل البرنامج من ملف التشغيل الرسمي. "
                "البرنامج يعمل الآن بوضع القراءة فقط.",
                license_,
            )
        if given.lower() != license_.machine.lower():
            return LicenseStatus(
                False,
                "machine",
                "الترخيص صادر لجهاز آخر — راجع المورّد لترخيص هذا الجهاز. البرنامج يعمل الآن بوضع القراءة فقط.",
                license_,
            )
    return LicenseStatus(True, "ok", f"الترخيص سارٍ — {license_.summary_ar()}", license_)


def evaluate_file(
    path: str | Path,
    *,
    public_key_pem: str = PUBLIC_KEY_PEM,
    today: date | None = None,
    machine_id: str = "",
) -> LicenseStatus:
    """حالة الترخيص من ملفه: الغياب وعدم القراءة حالتان لا استثناءان."""
    file_path = Path(path)
    try:
        raw = file_path.read_bytes()
    except FileNotFoundError:
        return LicenseStatus(
            False,
            "missing",
            "ملف الترخيص غير موجود — البرنامج يعمل بوضع القراءة فقط حتى يُركَّب الترخيص.",
        )
    except OSError:
        return LicenseStatus(
            False,
            "unreadable",
            f"تعذّر قراءة ملف الترخيص: {file_path} — البرنامج يعمل بوضع القراءة فقط.",
        )
    return evaluate_bytes(raw, public_key_pem=public_key_pem, today=today, machine_id=machine_id)


def check_license(
    raw: bytes,
    *,
    public_key_pem: str = PUBLIC_KEY_PEM,
    today: date | None = None,
    machine_id: str = "",
) -> License:
    """التوقيع + تاريخ الانتهاء + ارتباط الجهاز. يرفع LicenseError عند أي خلل.

    للمسارات التي تحتاج حكمًا قاطعًا (فحص ما قبل التسليم، `show` في أداة
    المورّد). مسار التشغيل نفسه يستخدم `evaluate_bytes`/`evaluate_file`
    لأنه لا يمنع العميل من بياناته.
    """
    status = evaluate_bytes(raw, public_key_pem=public_key_pem, today=today, machine_id=machine_id)
    if not status.ok or status.license is None:
        raise LicenseError(status.message)
    return status.license


def load_license_file(
    path: str | Path,
    *,
    public_key_pem: str = PUBLIC_KEY_PEM,
    today: date | None = None,
    machine_id: str = "",
) -> License:
    """يقرأ الملف من القرص ثم يفحصه. غياب الملف خطأ ترخيص لا استثناء إدخال/إخراج."""
    file_path = Path(path)
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise LicenseError(f"تعذّر قراءة ملف الترخيص: {file_path}") from exc
    return check_license(raw, public_key_pem=public_key_pem, today=today, machine_id=machine_id)
