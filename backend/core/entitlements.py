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
import contextvars
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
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
    في حزمة العميل مفعّل دائمًا: `.env` ملك العميل، فلا يفتح الفحص بمفتاح فيه.
    """
    if getattr(settings, "TESTING", False):
        return False
    from core import license_gate  # noqa: PLC0415  (تفادي الاستيراد الدائري)

    if license_gate.client_package():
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
    """يتحقق من المفتاح ثم يحفظه في مسار الترخيص الذي تقرأه البوابة.

    الحفظ ذرّي: يُكتب ملف مؤقت ثم يُستبدل به الملف الحقيقي بـ`os.replace`،
    فانقطاع الكهرباء وسط الكتابة لا يترك ترخيصًا نصف مكتوب يقرأه البرنامج
    على أنه تالف.
    """
    license_obj = parse_key(text, public_key_pem=public_key_pem)
    commit_key(stage_key(text))
    return license_obj


def stage_key(text: str) -> Path:
    """يكتب مفتاحًا مُتحقَّقًا منه في ملف مؤقت بجوار الترخيص، بلا استبدال بعد.

    يُستخدم في الإعداد الأول: التحقق ثم التجهيز ثم إنشاء الشركة ثم
    `commit_key` — فمفتاح لا تكتمل به الإعداد لا يُترك على الجهاز.
    """
    raw = _decode_key_text(text)
    path = license_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle, name = tempfile.mkstemp(prefix=".license-", suffix=".tmp", dir=str(path.parent))
    except OSError as exc:
        raise EntitlementError("تعذّر تجهيز ملف الترخيص على القرص — راجع صلاحيات مجلد license.") from exc
    staged = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        staged.unlink(missing_ok=True)
        raise EntitlementError("تعذّر كتابة ملف الترخيص — راجع صلاحيات مجلد license.") from exc
    return staged


def commit_key(staged: Path) -> Path:
    """ينقل الترخيص المجهّز إلى مساره الرسمي ويُفرغ كاش البوابة."""
    from .license_gate import reset_cache

    path = license_file_path()
    try:
        os.replace(staged, path)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        raise EntitlementError("تعذّر تركيب ملف الترخيص — راجع صلاحيات مجلد license.") from exc
    reset_cache()
    return path


def discard_key(staged: Path | None) -> None:
    """يحذف ترخيصًا مجهّزًا لم يكتمل معه الإعداد."""
    if staged is None:
        return
    try:
        Path(staged).unlink(missing_ok=True)
    except OSError:
        pass


# ترخيص مُتحقَّق منه داخل الطلب الحالي قبل تثبيته على القرص.
# الإعداد الأول يحتاج فحص الأنشطة **قبل** كتابة ملف الترخيص، حتى يبقى الملف
# آخر خطوة: إعداد يفشل بعد التفعيل لا يترك ترخيصًا جديدًا فعّالًا، ولا يمسح
# ترخيصًا سليمًا كان على الجهاز.
_PENDING: contextvars.ContextVar = contextvars.ContextVar("pending_license", default=None)


@contextmanager
def pending_license(license_obj: licensing.License):
    """يُعتمد هذا الترخيص في الفحوص داخل الكتلة، بلا كتابة أي ملف."""
    token = _PENDING.set(license_obj)
    try:
        yield license_obj
    finally:
        _PENDING.reset(token)


def verified_license() -> licensing.License:
    """الترخيص المحفوظ بعد فحص كامل: التوقيع والانتهاء وربط الجهاز — أو رفض.

    كل حدّ يُفحص عنده (نشاط يُفعّل، فرع يُضاف، مستخدم يُنشأ) كان يقرأ الملف
    بالتوقيع وحده، فترخيص انته أمس يظل يمنح فروعًا ومستخدمين جددًا. الآن
    الفحص واحد في `licensing.evaluate_file` — ومنه يأتي وضع القراءة فقط.
    """
    override = _PENDING.get()
    if override is not None:
        return override
    status = licensing.evaluate_file(license_file_path(), public_key_pem=PUBLIC_KEY_PEM)
    if status.license is None:
        raise EntitlementError(status.message)
    if not status.ok:
        raise EntitlementError(status.message)
    return status.license


def _claim_int(license_obj: licensing.License, key: str) -> int:
    value: Any = license_obj.claims.get(key)
    if value in (None, ""):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise EntitlementError(f"حد «{key}» في الترخيص ليس رقمًا — راجع المورّد.") from exc
    return max(number, 0)


def _activities_text(allowed: set[str]) -> str:
    """الأنشطة المرخّصة في سطر واحد بأسمائها العربية — «المسموح» لا «ممنوع» وحده.

    الأسماء تُقرأ من جدول الأنشطة (نفس المصدر الذي تعرضه الشاشة)، فإن تعذّر
    الوصول إليه (جدول لم يُبذر بعد) بقي الكود كما هو: الرسالة تبقى مفهومة.
    """
    if not allowed:
        return "لا شيء"
    labels: dict[str, str] = {}
    try:
        from modules.models import ActivityType  # noqa: PLC0415  (تفادي الاستيراد الدائري)

        labels = {row.code: (row.name_ar or row.code) for row in ActivityType.objects.filter(code__in=allowed)}
    except Exception:  # noqa: BLE001 — الرسالة تُبنى ولا يجوز أن تسقط بسبب جدول مرجعي
        labels = {}
    return "، ".join(sorted(labels.get(code, code) for code in allowed))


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


def allowed_activities_now() -> set[str] | None:
    """أنشطة ترخيص هذا الجهاز، أو None حين لا حد (بلا ترخيص مقيِّد/بلا فحص).

    تُستخدم لبوابة الكتابة: نشاط خارج الترخيص يبقى مقروءًا ومصدَّرًا
    ومطبوعًا، وتُقفل كتابته فقط. لا استعلام ولا حجب حين الفحص متوقف أو
    حين لا يحدد الترخيص أنشطة.
    """
    if not enforcement_on():
        return None
    try:
        license_obj = verified_license()
    except EntitlementError:
        # ترخيص غير ساري: البوابة المركزية تحجب الخدمة أصلًا، وليست هذه
        # بوابتها — فلا نضاعف الرفض هنا برسالة حد أنشطة مضللة.
        return None
    return activity_limit(license_obj)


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
    license_obj = verified_license()
    allowed = activity_limit(license_obj)
    if allowed is None:
        return
    if code not in allowed:
        name = label or code
        raise EntitlementError(
            f"نشاط «{name}» غير مشمول في ترخيص هذا الجهاز — الأنشطة المرخّصة: {_activities_text(allowed)}. "
            "راجع المورّد لإضافته قبل تفعيله."
        )


def branch_limit(license_obj: licensing.License | None) -> int:
    return 0 if license_obj is None else _claim_int(license_obj, "branches")


def user_limit(license_obj: licensing.License | None) -> int:
    return 0 if license_obj is None else _claim_int(license_obj, "users")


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
    license_obj = verified_license()
    limit = branch_limit(license_obj)
    if limit <= 0:
        return
    from .models import Branch

    used = Branch.objects.filter(company=company).count()
    if used >= limit:
        raise EntitlementError(
            f"لا يمكن إضافة فرع: ترخيص هذا الجهاز يسمح بـ{limit} فرعًا، والمسجَّل الآن {used} فرعًا. "
            "راجع المورّد لزيادة الحد."
        )


def assert_can_add_user(company, user=None) -> None:
    """يرفض إضافة مستخدم يتجاوز حد الترخيص. بلا فحص حين الترخيص متوقف.

    المشرف العام (المالك) بلا حد أبدًا: القيد على من تحته وحده.
    """
    if user is not None and getattr(user, "is_superuser", False):
        return
    if not enforcement_on():
        return
    license_obj = verified_license()
    limit = user_limit(license_obj)
    if limit <= 0:
        return
    from .models import User

    used = User.objects.filter(company=company, is_active=True).count()
    if used >= limit:
        raise EntitlementError(
            f"لا يمكن إضافة مستخدم: ترخيص هذا الجهاز يسمح بـ{limit} مستخدمًا نشطًا، والنشط الآن {used}. "
            "أوقف حسابًا لا تحتاجه أولًا، أو راجع المورّد لزيادة الحد."
        )


def assert_can_activate_user(company, user=None) -> None:
    """يرفض إعادة تفعيل حساب موقوف متى كان عدد النشطين قد بلغ حد الترخيص.

    المقعد في الترخيص حساب **نشط**، فإيقاف حساب ثم إنشاء آخر يمرّ (مقعد
    واحد اشتغل ثم فُرغ)، لكن إعادة تفعيل الموقوف بعد ملء المقعد كانت تمرّ
    بلا فحص: `perform_update` كان يحرس الإيقاف وحده. النتيجة: مسار بديل
    لإنشاء «مستخدم زيادة» — أوقف واحدًا، أضف جديدًا، ثم أعِد تفعيل الأول.
    الفحص هنا يقفل المسار بنفس رسالة حد الإنشاء.
    """
    if user is not None and getattr(user, "is_superuser", False):
        return
    if not enforcement_on():
        return
    license_obj = verified_license()
    limit = user_limit(license_obj)
    if limit <= 0:
        return
    from .models import User

    used = User.objects.filter(company=company, is_active=True).count()
    if used >= limit:
        raise EntitlementError(
            f"لا يمكن إعادة تفعيل هذا الحساب: ترخيص هذا الجهاز يسمح بـ{limit} مستخدمًا نشطًا، "
            f"والنشط الآن {used}. أوقف حسابًا آخر أولًا، أو راجع المورّد لزيادة الحد."
        )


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
