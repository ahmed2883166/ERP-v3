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


def assert_not_before_last_numbered(
    company,
    model,
    date_field: str,
    value,
    *,
    label: str,
    exclude_pk=None,
) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.

    المقارنة داخل الشركة نفسها (الترقيم لكل شركة) وعلى نوع المستند نفسه
    (عدّاد مستقل لكل نوع)، والمسودات لا تُحتسب لأنها بلا رقم. الرسالة
    تحمل آخر تاريخ مسموح حتى يعرف المستخدم ماذا يعدّل.
    """
    if value is None:
        return
    # المستند الخارج من المسودة فقط هو ما دخل الترقيم: المسودة بلا رقم
    # (ولو حملت رقمًا قديمًا فهي مسودة)، فلا تُحتسب في الحارس.
    posted = model.objects.filter(company=company).exclude(status="DRAFT").exclude(number="")
    if exclude_pk is not None:
        posted = posted.exclude(pk=exclude_pk)
    last_date = posted.aggregate(last=Max(date_field))["last"]
    if last_date is None or value >= last_date:
        return
    raise ValueError(
        f"لا يمكن ترحيل {label} بتاريخ {format_date(value)} — "
        f"آخر {label} مرحّل بتاريخ {format_date(last_date)}. "
        f"آخر تاريخ مسموح للترحيل هو {format_date(last_date)}."
    )


def assign_number(instance, counter_field: str, prefix: str, *, field: str = "number") -> str:
    """يولّد رقم المستند من عدّاد الشركة إن كان بلا رقم (لا يحفظ).

    المستند الذي له رقم (مسودة قديمة أو رقم مُدخل يدويًا) لا يُعاد ترقيمه.
    على المستدعي حفظ الحقل: ``save(update_fields=[field])``.
    """
    current = (getattr(instance, field, "") or "").strip()
    if current:
        return current
    from .services import next_number

    setattr(instance, field, next_number(instance.company, counter_field, prefix))
    return getattr(instance, field)
