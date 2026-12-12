"""ترقيم المستندات وقت الترحيل لا وقت الإنشاء.

المسودة تبقى بلا رقم (number="")، والفهرس الفريد الجزئي على
(company, number) لا يقيّد إلا المرحّلة، فلا يستهلك مسارُ مسودةٍ
رقمًا ولا يقفل ترقيم المستندات على مسودة تُلغى أو تُحذف.

ثلاث حاجات مشتركة بين الوحدات تسكن هنا حتى لا تتفرق:

- document_reference: تسمية المستند قبل الترقيم («مسودة #12») بدل رقم
  فارغ في العناوين وسجل التدقيق والمطبوعات والإشعارات.
- assign_document_number: منح الرقم من العدّاد المركزي
  (core.services.next_number) لحظة الترحيل/التأكيد، مرة واحدة فقط؛
  مستند له رقم (قديم أو سبق ترحيله) لا يُعاد ترقيمه.
- assert_posting_date_not_backdated: منع ترحيل مستند بتاريخ أقدم من
  آخر مستند مرحّل من نفس النوع، فلا يُدسّ مستند قديم في سلسلة رُحّلت.
"""

from django.db.models import Max

from .services import next_number

DRAFT_LABEL = "مسودة"


def document_reference(document) -> str:
    """رقم المستند إن كان مُرقَّمًا، وإلا «مسودة #<المعرّف>»."""
    number = (getattr(document, "number", "") or "").strip()
    if number:
        return number
    pk = getattr(document, "pk", None)
    return f"{DRAFT_LABEL} #{pk}" if pk is not None else DRAFT_LABEL


def assign_document_number(document, *, counter_field: str, prefix: str, extra_fields=()):
    """منح رقم المستند عند الترحيل — لا يغيّر رقمًا موجودًا."""
    if (getattr(document, "number", "") or "").strip():
        return document.number
    document.number = next_number(document.company, counter_field, prefix)
    update_fields = list(dict.fromkeys(("number", *extra_fields)))
    document.save(update_fields=update_fields)
    return document.number


def last_posting_date(model, company, date_field, *, status_field=None, posted_values=(), exclude_pk=None):
    """أحدث تاريخ ترحيل مسجَّل لنفس نوع المستند داخل الشركة."""
    queryset = model.objects.filter(company=company)
    if status_field and posted_values:
        queryset = queryset.filter(**{f"{status_field}__in": posted_values})
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    return queryset.aggregate(last=Max(date_field))["last"]


def assert_posting_date_not_backdated(
    *,
    model,
    company,
    date_field,
    posting_date,
    document_label,
    status_field=None,
    posted_values=(),
    exclude_pk=None,
) -> None:
    """يرفض تاريخًا أقدم من آخر مستند مرحّل من نفس النوع.

    المساواة مسموحة: عدة مستندات في اليوم نفسه مشروعة، والممنوع فقط
    العودة إلى تاريخ سابق بعد أن رُحّل مستند بتاريخ أحدث — وإلا اختلط
    ترتيب السلسلة على المستخدم وضاعت إمكانية تتبع ما رُحّل أولًا.
    """
    if posting_date is None:
        return
    last = last_posting_date(
        model,
        company,
        date_field,
        status_field=status_field,
        posted_values=posted_values,
        exclude_pk=exclude_pk,
    )
    if last is None or posting_date >= last:
        return
    raise ValueError(
        f"لا يمكن ترحيل {document_label} بتاريخ {posting_date} أقدم من آخر مستند مرحّل "
        f"من نفس النوع ({last}) — آخر تاريخ مسموح للترحيل هو {last}."
    )
