"""حدود الترخيص: الأنشطة المسموحة وعدد الفروع والمستخدمين.

المصدر الوحيد هو ملف الترخيص الموقّع (`features` و`max_branches` و`max_users`).
مدير الشركة لا يغيّر شيئًا منها: التفعيل والإنشاء في الباك إند يمرّان على
هذه الدوال، فالرفض هنا وليس في الواجهة فقط.

قواعد (قرار المالك):
- `features` أكواد أنشطة (نفس أكواد modules/registry.py). فارغة، أو لا تحوي
  أي كود نشاط معروف = كل الأنشطة (ترخيص قديم، للتوافق فقط).
- 0 في `max_users` / `max_branches` = بلا حد.
- المستخدمون المعدودون: النشطون غير المشرفين العموم (superuser).
- الفروع المعدودة: كل الفروع بما فيها الرئيسي.
- لا قيود عند عدم وجود ترخيص ساريٍ هنا (الوسيط يحجب الخدمة أصلًا) ولا في
  الأوامر المستثناة (اختبارات/بناء): نفس منطق بوابة الترخيص.
- تجاوز الحد وقت تجديد الترخيص لا يعطّل أحدًا؛ يمنع الإضافة فقط.
"""

from __future__ import annotations

from dataclasses import dataclass

from rest_framework.exceptions import PermissionDenied

from modules.registry import ACTIVITIES, VALID_ACTIVITIES

from . import guard


class LicenseLimitError(PermissionDenied):
    """رفض بسبب حدود الترخيص — 403 برسالة عربية بلا اسم العميل."""

    default_code = "license_limit"


@dataclass(frozen=True)
class Limits:
    restricted: bool = False
    activities: frozenset | None = None  # None = كل الأنشطة
    max_users: int = 0
    max_branches: int = 0


def current_limits() -> Limits:
    """حدود الترخيص الحالي، أو بلا قيود إن لم يوجد ترخيص ساريّ هنا."""
    if guard.skip_enforcement():
        return Limits()
    current = guard.status()
    if not current.get("ok"):
        return Limits()
    features = [str(f).strip() for f in (current.get("features") or ())]
    known = frozenset(f for f in features if f in VALID_ACTIVITIES)
    return Limits(
        restricted=True,
        activities=known or None,
        max_users=max(int(current.get("max_users") or 0), 0),
        max_branches=max(int(current.get("max_branches") or 0), 0),
    )


def allowed_activities() -> frozenset | None:
    """الأنشطة المسموحة، أو None لكل الأنشطة."""
    return current_limits().activities


def activity_allowed(code: str) -> bool:
    allowed = allowed_activities()
    return allowed is None or code in allowed


def _activity_name(code: str) -> str:
    for activity in ACTIVITIES:
        if activity["code"] == code:
            return activity.get("name_ar") or code
    return code


def assert_activity_allowed(code: str) -> None:
    if not activity_allowed(code):
        raise LicenseLimitError(f"الترخيص الحالي لا يتضمن نشاط «{_activity_name(code)}».")


def assert_can_add_user() -> None:
    limit = current_limits().max_users
    if not limit:
        return
    from core.models import User

    if User.objects.filter(is_active=True, is_superuser=False).count() >= limit:
        raise LicenseLimitError(f"وصلت للحد الأقصى للمستخدمين في الترخيص ({limit}).")


def assert_can_add_branch() -> None:
    limit = current_limits().max_branches
    if not limit:
        return
    from core.models import Branch

    if Branch.objects.count() >= limit:
        raise LicenseLimitError(f"وصلت للحد الأقصى للفروع في الترخيص ({limit}).")
