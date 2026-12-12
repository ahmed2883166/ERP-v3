"""ترقيم المستندات: الرقم يُمنح عند الترحيل أو أول خروج من المسودة.

قرار المالك (١٢/٢٠٢٦): المسودة بلا رقم، والرقم يُولَّد لحظة الترحيل
(أو أول انتقال من المسودة للمستندات التي لا ترحيل لها). فلا يتسرب رقم
لمستند لم يُعتمد، ولا يُحجز تسلسل لمسودة تُحذف.

قواعد ملزمة:
- المسودة تحمل رقمًا فارغًا ``""`` (لا NULL)؛ الفهرس الجزئي
  ``UniqueConstraint(condition=~Q(number=""))`` يحمي التسلسل ويسمح
  بعدة مسودات بلا رقم في نفس الشركة.
- الأرقام القديمة لا تُعاد ترقيمها؛ المسودات القديمة التي لها رقم
  تحتفظ به.
- لا ترحيل بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه — التسلسل
  يتبع التواريخ لا ترتيب الإنشاء.
- بعد الترحيل لا حذف: التصحيح بالعكس/الإلغاء.
"""

from __future__ import annotations

from django.db import transaction

from .services import next_number

DRAFT_LABEL = "مسودة"


def display_number(obj) -> str:
    """رقم المستند للعرض: الرقم الفعلي، وللمسودة «مسودة #<المعرّف>»."""
    number = (getattr(obj, "number", "") or "").strip()
    if number:
        return number
    return f"{DRAFT_LABEL} #{obj.pk}"


@transaction.atomic
def assign_number(instance, counter_field: str, prefix: str, *, field: str = "number") -> str:
    """يمنح المستند رقمه مرة واحدة. مستند له رقم يحتفظ به (لا إعادة ترقيم)."""
    current = (getattr(instance, field, "") or "").strip()
    if current:
        return current
    number = next_number(instance.company, counter_field, prefix)
    setattr(instance, field, number)
    return number


def assert_not_before_last_numbered(
    company, model, date_field: str, value, *, label: str, exclude_pk=None
) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه.

    آخر مستند مُرقَّم = مستند له رقم (خارج المسودة). الرسالة تذكر أقدم
    تاريخ مسموح صراحةً، فلا يخمّن المستخدم.
    """
    if value is None:
        return
    qs = model.objects.filter(company=company).exclude(**{f"{date_field}__isnull": True}).exclude(**{f"{date_field}": None})
    qs = qs.exclude(number="")
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    last = qs.order_by(f"-{date_field}").values_list(date_field, flat=True).first()
    if last is not None and value < last:
        raise ValueError(
            f"لا يمكن ترحيل {label} بتاريخ {value} — آخر مستند مرحّل من النوع نفسه بتاريخ {last}. "
            f"أقدم تاريخ مسموح: {last}."
        )
