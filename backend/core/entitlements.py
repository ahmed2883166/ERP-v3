"""حدود الترخيص: الأنشطة، الفروع، المستخدمون — وحفظ مفتاح الترخيص وقت الإعداد.

الفكرة: الترخيص ملف موقّع بمفتاح البائع الخاص (`core/licensing.py`)، ويحمل
داخل `payload` حدود العميل:

    {"customer": "...", "edition": "client", "issued": "...", "expires": "...",
     "machine": "", "activities": ["retail", "accounting"],
     "branches": 3, "users": 10}

* `activities` غائبة أو فارغة = كل الأنشطة مسموحة (ترخيص قديم).
* `branches` أو `users` = 0 أو غائبة = بلا حد (ترخيص قديم).

الفحص هنا مستقل عن `DEBUG`: البوابة العامة في `license_gate.py` تتخطى الفحص
في التطوير، أما إنشاء شركة أو تجاوز عدد الفروع/المستخدمين فلا يُتخطّى إلا
بمفتاح `LICENSE_ENFORCEMENT=off` الصريح.
"""

from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
from typing import Any

from django.conf import settings

from . import licensing
from .license_gate import license_file_path
from .license_key import PUBLIC_KEY_PEM


class EntitlementError(Exception):
    """رفض بسبب الترخيص، برسالة عربية جاهزة للعرض."""


def enforcement_on() -> bool:
    """هل فحص الترخيص مفعّل؟ (مفتاح صريح، لا علاقة له بـDEBUG).

    الاختبارات تتخطاه مثل بوابة الطلبات، وتفعّله صراحةً بـoverride_settings.
    داخل حزمة عميل (`ERP_CLIENT_PACKAGE=1`، يضبطه ملف التشغيل) الفحص مفعّل
    دائمًا: `.env` ملك العميل، فلا `LICENSE_ENFORCEMENT=off` فيه يفتح إنشاء
    الشركات والأنشطة بلا حدود.
    """
    if getattr(settings, "TESTING", False):
        return False
    from .license_gate import client_package

    if client_package():
        return True
    return bool(getattr(settings, "LICENSE_ENFORCEMENT", False))


def _decode_key_text(text: str) -> bytes:
    """نص المفتاح كما يصل من الواجهة: JSON مباشرة أو base64 لنفس الـJSON."""
    raw = (text or "").strip()
    if not raw:
        raise EntitlementError("مفتاح الترخيص مطلوب لإنشاء شركة. اطلبه من المورّد.")
    if raw.startswith("{"):
        return raw.encode("utf-8")
    try:
        decoded = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EntitlementError("مفتاح الترخيص غير مقروء — انسخه كاملًا كما وصلك.") from exc
    if not decoded.strip().startswith(b"{"):
        raise EntitlementError("مفتاح الترخيص غير مقروء — انسخه كاملًا كما وصلك.")
    return decoded


def parse_key(text: str, public_key_pem: str = "") -> licensing.License:
    """يتحقق من توقيع المفتاح ويرجعه، أو يرفع EntitlementError برسالة عربية."""
    raw = _decode_key_text(text)
    try:
        license_obj = licensing.parse_license(raw, public_key_pem=public_key_pem or PUBLIC_KEY_PEM)
    except licensing.LicenseError as exc:
        raise EntitlementError(str(exc)) from exc
    if license_obj.expires is not None:
        # تاريخ القاهرة لا ساعة الخادم (قاعدة fixes25 G7): قراءة تاريخ
        # الخادم تجعل صلاحية الترخيص تنتهي أو تمتد بساعة غير ساعة العميل.
        from django.utils import timezone

        if license_obj.expires < timezone.localdate():
            raise EntitlementError("الترخيص منتهي — راجع المورّد لتجديده.")
    # ارتباط الجهاز يُفحص هنا أيضًا: البوابة ترفض المفتاح الصادر لجهاز آخر،
    # فقبوله في الإعداد كان يُرجع نجاحًا ثم يرفض الوسيط كل طلب بعده.
    # ترخيص بلا machine مقصود (بلا ارتباط جهاز) ويُقبل صريحًا.
    if getattr(license_obj, "machine", ""):
        from .license_gate import machine_id

        given = (machine_id() or "").strip()
        if not given:
            raise EntitlementError(
                "الترخيص مرتبط بجهاز محدد، ولم يصل معرّف الجهاز — شغّل البرنامج من ملف التشغيل الرسمي."
            )
        if given.lower() != license_obj.machine.lower():
            raise EntitlementError("الترخيص صادر لجهاز آخر — راجع المورّد لترخيص هذا الجهاز.")
    return license_obj


def save_key(text: str, public_key_pem: str = "") -> licensing.License:
    """يتحقق من المفتاح ثم يحفظه في مسار الترخيص الذي تقرأه البوابة."""
    license_obj = parse_key(text, public_key_pem=public_key_pem)
    path = license_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_decode_key_text(text).decode("utf-8-sig"), encoding="utf-8")
    return license_obj


def load_saved(public_key_pem: str = "") -> licensing.License | None:
    """الترخيص المحفوظ على الجهاز، أو None إن لم يوجد ملف."""
    path = license_file_path()
    if not path.is_file():
        return None
    try:
        return licensing.parse_license(path.read_bytes(), public_key_pem=public_key_pem or PUBLIC_KEY_PEM)
    except licensing.LicenseError:
        return None


def _claim_int(license_obj: licensing.License, key: str) -> int:
    value: Any = license_obj.claims.get(key)
    if value in (None, ""):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise EntitlementError(f"حد «{key}» في الترخيص ليس رقمًا — راجع المورّد.") from exc
    return max(number, 0)


def activity_limit(license_obj: licensing.License | None) -> set[str] | None:
    """الأنشطة المسموحة، أو None حين لا حد (ترخيص قديم أو بلا أنشطة)."""
    if license_obj is None:
        return None
    raw = license_obj.claims.get("activities")
    if not raw:
        return None
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw]
    else:
        raise EntitlementError("حقل الأنشطة في الترخيص غير مقروء — راجع المورّد.")
    allowed = {item for item in items if item}
    return allowed or None


def assert_activity_allowed(activity_code: str, *, label: str = "") -> None:
    """يرفض تفعيل نشاط خارج ترخيص الجهاز — وقت التنفيذ لا وقت الإعداد وحده.

    نشاط يُفعّل لاحقًا من شاشة الأنشطة يفتح موديولاته وشاشاته وقواعده
    المحاسبية، ففحص الترخيص عند إنشاء الشركة وحده يترك بابًا لتفعيل نشاط
    غير مرخّص. بلا فحص حين الترخيص متوقف (LICENSE_ENFORCEMENT=off) أو
    حين لا يحدد الترخيص أنشطة.
    """
    if not enforcement_on():
        return
    code = (activity_code or "").strip()
    if not code:
        return
    license_obj = load_saved()
    if license_obj is None:
        # كان الفحص fail-open: بلا ترخيص سليم لا حد أنشطة، فيُفعّل أي نشاط.
        # الفروع والمستخدمون يرفضان بلا ترخيص في هذا الملف؛ الأنشطة كذلك.
        raise EntitlementError("لا يوجد ترخيص سليم على هذا الجهاز — أضف الترخيص أولًا.")
    allowed = activity_limit(license_obj)
    if allowed is None:
        return
    if code not in allowed:
        name = label or code
        raise EntitlementError(f"نشاط «{name}» غير مشمول في ترخيص هذا الجهاز — راجع المورّد لإضافته قبل تفعيله.")


def branch_limit(license_obj: licensing.License | None) -> int:
    return 0 if license_obj is None else _claim_int(license_obj, "branches")


def user_limit(license_obj: licensing.License | None) -> int:
    return 0 if license_obj is None else _claim_int(license_obj, "users")


def _company_license(company) -> licensing.License | None:
    """ترخيص الشركة: الملف المحفوظ إن وُجد، وإلا None."""
    return load_saved()


@contextmanager
def limit_lock(company):
    """يقفل صف الشركة حول عدّ الحد وإنشاء الصف في معاملة واحدة.

    العدّ ثم الإنشاء كانا خطوتين بلا قفل: طلبان متوازيان يعدّان العدد
    نفسه ثم ينشئان معًا، فيتجاوز العدد حد الترخيص. القفل على صف الشركة
    يُسلسل الطلبين فالثاني يعدّ بعد الأول.
    """
    from django.db import transaction

    from .models import Company

    with transaction.atomic():
        Company.objects.select_for_update().filter(pk=getattr(company, "pk", None)).first()
        yield


def assert_can_add_branch(company, user=None) -> None:
    """يرفض إضافة فرع يتجاوز حد الترخيص. بلا فحص حين الترخيص متوقف.

    المشرف العام (المالك) بلا حد أبدًا: القيد على من تحته وحده.
    """
    if user is not None and getattr(user, "is_superuser", False):
        return
    if not enforcement_on():
        return
    license_obj = _company_license(company)
    limit = branch_limit(license_obj)
    if limit <= 0:
        if license_obj is None:
            raise EntitlementError("لا يوجد ترخيص سليم على هذا الجهاز — أضف الترخيص أولًا.")
        return
    from .models import Branch

    used = Branch.objects.filter(company=company).count()
    if used >= limit:
        raise EntitlementError(f"ترخيصك يسمح بـ{limit} فرعًا، وعدد الفروع الحالي {used}. راجع المورّد لزيادة الحد.")


def assert_can_add_user(company, user=None) -> None:
    """يرفض إضافة مستخدم يتجاوز حد الترخيص. بلا فحص حين الترخيص متوقف.

    المشرف العام (المالك) بلا حد أبدًا: القيد على من تحته وحده.
    """
    if user is not None and getattr(user, "is_superuser", False):
        return
    if not enforcement_on():
        return
    license_obj = _company_license(company)
    limit = user_limit(license_obj)
    if limit <= 0:
        if license_obj is None:
            raise EntitlementError("لا يوجد ترخيص سليم على هذا الجهاز — أضف الترخيص أولًا.")
        return
    from .models import User

    used = User.objects.filter(company=company, is_active=True).count()
    if used >= limit:
        raise EntitlementError(f"ترخيصك يسمح بـ{limit} مستخدمًا، والعدد الحالي {used}. راجع المورّد لزيادة الحد.")


def summary_ar(license_obj: licensing.License) -> str:
    """سطر عربي يلخّص حدود الترخيص للعرض في الواجهة."""
    parts = [license_obj.summary_ar()]
    activities = activity_limit(license_obj)
    parts.append("الأنشطة: " + ("، ".join(sorted(activities)) if activities else "كل الأنشطة"))
    branches = branch_limit(license_obj)
    users = user_limit(license_obj)
    parts.append("الفروع: " + (str(branches) if branches else "بلا حد"))
    parts.append("المستخدمون: " + (str(users) if users else "بلا حد"))
    return " — ".join(parts)
