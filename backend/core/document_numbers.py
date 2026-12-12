"""ترقيم المستندات عند الترحيل لا عند الإنشاء.

المستند المسودة بلا رقم: الحقل نص فارغ (لا NULL)، وقيد التفرد على
(الشركة، الرقم) جزئي يستثني الفارغ، فيمكن وجود أي عدد من المسودات
بلا رقم في الشركة نفسها. الرقم يُولَّد من العدّاد المركزي
(`core.services.next_number`) لحظة خروج المستند من المسودة أو ترحيله،
ويُعرض في كل مكان قبل ذلك باسم «مسودة #<المعرّف>» بدل فراغ.

هذه الوحدة تجمع الثلاثة في مكان واحد حتى لا تتفرّق القاعدة بين
الواجهات والخدمات والتقارير:

- `document_label` — اسم المستند للعرض قبل الترحيل.
- `assign_number` — توليد الرقم لحظة الترحيل/الخروج من المسودة.
- `assert_posting_date_order` — منع ترحيل مستند بتاريخ أقدم من آخر
  مستند مرحّل من النوع نفسه، فتبقى أرقام النوع متتابعة بتواريخها.
"""

from django.db.models import Max

from .services import next_number

DRAFT_PREFIX = "مسودة"


def document_label(document) -> str:
    """رقم المستند إن كان له رقم، وإلا «مسودة #<المعرّف>».

    تُستدعى في العناوين والإشعارات وأسماء المرفقات وملصقات التدقيق
    وطباعة المسودات، فلا يظهر رقم فارغ في أي منها.
    """
    number = (getattr(document, "number", "") or "").strip()
    if number:
        return number
    pk = getattr(document, "pk", None)
    return f"{DRAFT_PREFIX} #{pk}" if pk else DRAFT_PREFIX


def assign_number(document, company, counter_field: str, prefix: str) -> str:
    """يعطي المستند رقمًا من عدّاد نوعه إن لم يكن له رقم، ويعيد الرقم.

    تُستدعى داخل معاملة الترحيل فقط: الترحيل هو ما يستهلك رقمًا من
    المسلسل، فلا أرقام محجوزة لمستندات لن تُرحّل أبدًا.
    """
    current = (getattr(document, "number", "") or "").strip()
    if current:
        return current
    number = next_number(company, counter_field, prefix)
    document.number = number
    return number


def assert_posting_date_order(
    company,
    model,
    date_field: str,
    document_date,
    *,
    posted_q=None,
    label: str = "",
    exclude_pk=None,
) -> None:
    """يرفض ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.

    الأرقام تُستهلك لحظة الترحيل، فترحيل مستند بتاريخ قديم بعد ترحيل
    مستند أحدث يخلط ترتيب الأرقام على التواريخ ويجعل التقارير الدورية
    تُقرأ خطأ. الرسالة تذكر آخر تاريخ مسموح صراحةً ليعرف المستخدم
    التاريخ الذي يبدأ منه.

    `posted_q` يحصر المقارنة في المستندات المرحّلة فعلًا (بحسب حالة
    كل نوع)، و`exclude_pk` يستثني المستند نفسه عند إعادة الترحيل.
    """
    if document_date is None:
        return
    queryset = model.objects.filter(company=company)
    if posted_q is not None:
        queryset = queryset.filter(posted_q)
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    last_date = queryset.aggregate(last=Max(date_field))["last"]
    if last_date is None or document_date >= last_date:
        return
    raise ValueError(
        f"لا يمكن ترحيل {label or 'المستند'} بتاريخ {document_date}: "
        f"آخر مستند مرحّل من النوع نفسه بتاريخ {last_date}، "
        f"فأقدم تاريخ مسموح للترحيل هو {last_date}."
    )


class DraftNumberMixin:
    """عرض موحّد لرقم المستند: «مسودة #<المعرّف>» قبل الترحيل."""

    @property
    def display_number(self) -> str:
        return document_label(self)


def number_on_draft_exit(document, counter_field: str, prefix: str) -> bool:
    """يرقّم مستندًا بلا ترحيل (عقد/أمر) عند أول خروج له من المسودة.

    المستندات التي لا تُرحّل قيدًا لا تستهلك رقمًا عند إنشائها؛ الرقم
    يأتي حين يصبح المستند فعّالًا (ساري/معتمد/مُقدَّم)، فيبقى العدّاد
    معبّرًا عن المستندات القائمة لا عن المسودات المهجورة.
    يعيد True إن مُنح رقمًا في هذا النداء.
    """
    status = (getattr(document, "status", "") or "").upper()
    if status == "DRAFT" or (getattr(document, "number", "") or "").strip():
        return False
    assign_number(document, document.company, counter_field, prefix)
    document.save(update_fields=["number"])
    return True
