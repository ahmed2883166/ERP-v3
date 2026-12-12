"""ترقيم المستندات عند الترحيل — مشترك بين الموديولات.

القاعدة: المستند المسودة بلا رقم (``number=""``)، ويُولَّد رقمه من عدّاد
الشركة (``core.services.next_number``) لحظة الترحيل — أو لحظة أول خروج من
المسودة للمستندات التي لا تُرحَّل (أمر شراء، طلب شراء، طلب عروض، قبول خدمة).
فلا يستهلك رقمًا مستندٌ لم يُرحَّل، ولا تبقى فجوات في الترقيم.

ويُمنع ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه، حتى تسير
الأرقام مع التواريخ تصاعديًا.

المسودات القديمة التي لها رقم تبقى كما هي — لا إعادة ترقيم ولا تحويل بيانات.
"""

from django.db.models import Max

DRAFT_PREFIX = "مسودة"


def draft_number(pk) -> str:
    """العرض البديل لمستند بلا رقم: «مسودة #12»."""
    return f"{DRAFT_PREFIX} #{pk}"


def display_number(obj) -> str:
    """رقم المستند للعرض: الرقم إن وُجد، وإلا «مسودة #<id>»."""
    number = (getattr(obj, "number", "") or "").strip()
    if number:
        return number
    return draft_number(getattr(obj, "pk", None))


def format_date(value) -> str:
    """تاريخ المستند بصيغة الواجهة dd/mm/yyyy."""
    return value.strftime("%d/%m/%Y") if value else ""


def assert_posting_date_not_before_last(
    model,
    company,
    doc_date,
    *,
    date_field: str,
    exclude_pk=None,
    label: str = "المستند",
) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.

    المقارنة داخل الشركة نفسها (الترقيم لكل شركة) وعلى نوع المستند نفسه
    (عدّاد مستقل لكل نوع)، والمسودات لا تُحتسب لأنها بلا رقم. الرسالة
    تحمل آخر تاريخ مسموح حتى يعرف المستخدم ماذا يعدّل.
    """
    if doc_date is None:
        return
    # المستند الخارج من المسودة فقط هو ما دخل الترقيم: المسودة بلا رقم
    # (ولو حملت رقمًا قديمًا فهي مسودة)، فلا تُحتسب في الحارس.
    posted = model.objects.filter(company=company).exclude(status="DRAFT").exclude(number="")
    if exclude_pk is not None:
        posted = posted.exclude(pk=exclude_pk)
    last_date = posted.aggregate(last=Max(date_field))["last"]
    if last_date is None or doc_date >= last_date:
        return
    raise ValueError(
        f"لا يمكن ترحيل {label} بتاريخ {format_date(doc_date)} — "
        f"آخر {label} مرحّل بتاريخ {format_date(last_date)}. "
        f"آخر تاريخ مسموح للترحيل هو {format_date(last_date)}."
    )


def assign_number(obj, counter_field: str, prefix: str, *, save: bool = True) -> str:
    """يولّد رقم المستند من عدّاد الشركة إن كان بلا رقم.

    المستند الذي له رقم (مسودة قديمة أو رقم مُدخل يدويًا) لا يُعاد ترقيمه.
    """
    existing = (getattr(obj, "number", "") or "").strip()
    if existing:
        return existing
    from .services import next_number

    obj.number = next_number(obj.company, counter_field, prefix)
    if save:
        obj.save(update_fields=["number"])
    return obj.number
