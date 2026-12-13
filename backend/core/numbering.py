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

import re

from django.db import transaction

from .services import next_number
from core.dates_ar import fmt_date_ar

DRAFT_LABEL = "مسودة"


def display_number(obj) -> str:
    """رقم المستند للعرض: الرقم الفعلي، وللمسودة «مسودة #<المعرّف>»."""
    number = (getattr(obj, "number", "") or "").strip()
    if number:
        return number
    return f"{DRAFT_LABEL} #{obj.pk}"


def _seed_counter(company, counter_field: str, prefix: str, model, field: str = "number") -> None:
    """يبذر العدّاد من أعلى رقم موجود إن لم يكن له صف بعد.

    مستندات كانت تُرقَّم بـ``<البادئة>-<المعرّف>`` بلا عدّاد (أذون الاستلام،
    تقييم NRV) — بلا بذر يبدأ العدّاد من ١ ويصطدم بالرقم الموجود.
    """
    from .models import Sequence

    if Sequence.objects.filter(company_id=company.pk, doc_type=counter_field).exists():
        return
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    highest = 0
    for value in model.objects.filter(company_id=company.pk).exclude(**{field: ""}).values_list(field, flat=True):
        match = pattern.match((value or "").strip())
        if match:
            highest = max(highest, int(match.group(1)))
    Sequence.objects.get_or_create(company_id=company.pk, doc_type=counter_field, defaults={"value": highest})


@transaction.atomic
def assign_number(instance, counter_field: str, prefix: str, *, field: str = "number") -> str:
    """يمنح المستند رقمه مرة واحدة. مستند له رقم يحتفظ به (لا إعادة ترقيم)."""
    current = (getattr(instance, field, "") or "").strip()
    if current:
        return current
    _seed_counter(instance.company, counter_field, prefix, type(instance), field)
    number = next_number(instance.company, counter_field, prefix)
    setattr(instance, field, number)
    return number


def assert_not_before_last_numbered(company, model, date_field: str, value, *, label: str, exclude_pk=None) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه.

    آخر مستند مُرقَّم = مستند له رقم (خارج المسودة). الرسالة تذكر أقدم
    تاريخ مسموح صراحةً، فلا يخمّن المستخدم.
    """
    if value is None:
        return
    qs = (
        model.objects.filter(company=company)
        .exclude(**{f"{date_field}__isnull": True})
        .exclude(**{f"{date_field}": None})
    )
    qs = qs.exclude(number="")
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    last = qs.order_by(f"-{date_field}").values_list(date_field, flat=True).first()
    if last is not None and value < last:
        raise ValueError(
            f"لا يمكن ترحيل {label} بتاريخ {fmt_date_ar(value)} — آخر مستند مرحّل من النوع نفسه بتاريخ {fmt_date_ar(last)}. "
            f"أقدم تاريخ مسموح: {fmt_date_ar(last)}."
        )


# --- أسماء متوافقة مع استدعاءات الموديولات التي سبقت التوحيد -------------
document_label = display_number


def assert_posting_date_order(
    company, model, date_field: str, document_date, *, posted_q=None, label="", exclude_pk=None
):
    """منع ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.

    ``posted_q`` يحصر المقارنة في المستندات المرحّلة فعلًا (حسب حالة كل
    نوع)؛ وبدونه تُقارن المستندات المُرقَّمة كلها.
    """
    if document_date is None:
        return
    qs = model.objects.filter(company=company)
    if posted_q is not None:
        qs = qs.filter(posted_q)
    else:
        qs = qs.exclude(number="")
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    last = qs.order_by(f"-{date_field}").values_list(date_field, flat=True).first()
    if last is None or document_date >= last:
        return
    raise ValueError(
        f"لا يمكن ترحيل {label or 'المستند'} بتاريخ {fmt_date_ar(document_date)}: "
        f"آخر مستند مرحّل من النوع نفسه بتاريخ {fmt_date_ar(last)}، "
        f"فأقدم تاريخ مسموح للترحيل هو {fmt_date_ar(last)}."
    )


def number_on_draft_exit(document, counter_field: str, prefix: str) -> bool:
    """يرقّم مستندًا بلا ترحيل عند أول خروجه من المسودة (يعيد True إن مُنح رقمًا)."""
    status = (getattr(document, "status", "") or "").upper()
    if status == "DRAFT" or (getattr(document, "number", "") or "").strip():
        return False
    number = next_number(document.company, counter_field, prefix)
    document.number = number
    document.save(update_fields=["number"])
    return True
