"""ترقيم المستندات وقت الترحيل — قاعدة موحّدة لكل مستندات النظام المرقّمة.

المسودة بلا رقم: ``number=""`` (الحقل ``blank=True``، بلا ``null``)، والرقم
يُولَّد من عدّاد الشركة (``core.services.next_number``) عند أول خروج من
حالة المسودة — الترحيل/الاعتماد/التأكيد — لا عند الإنشاء. الفهرس الفريد
على (company, number) جزئي (``condition=~Q(number="")``) فتتشارك كل
المسودات الرقم الفارغ بلا تصادم، ويبقى الرقم فريدًا بين المستندات
المرقّمة وحدها.

المسودات القديمة التي لها أرقام تبقى كما هي: لا إعادة ترقيم ولا تحويل
بيانات، ولا يعيد هذا الملف توزيع رقم على مستند له رقم أصلًا.

المستندات التي لا ترحيل لها (عرض سعر، أمر بيع، عقد، مستخلص، بوليصة،
زيارة، مطالبة تأمين) تُرقَّم عند أول خروج من المسودة (إرسال/اعتماد/تأكيد)
بالدالة نفسها.
"""

from django.db.models import Max, Q

DRAFT_NUMBER_LABEL = "مسودة #{}"


def display_number(document, field: str = "number") -> str:
    """رقم المستند للعرض، أو «مسودة #<المعرّف>» قبل الترقيم.

    كل موضع يقرأ رقم مستند قد يكون مسودة (عنوان طلب اعتماد، إشعار بريد،
    ملصق سجل تدقيق، اسم مرفق، PDF مسودة) يمر من هنا بدل أن يطبع فراغًا.
    """
    value = (getattr(document, field, "") or "").strip()
    if value:
        return value
    return DRAFT_NUMBER_LABEL.format(document.pk)


def assign_number(
    document, counter_field: str | None = None, prefix: str | None = None, *, field: str = "number", generate=None
) -> str:
    """يولّد رقم المستند عند الترحيل إن كان بلا رقم، ويحفظه وحده.

    مستند له رقم (مسودة قديمة مرقّمة، أو مستند رقّمته خدمة خارجية) لا
    يُعاد ترقيمه. يُستدعى داخل معاملة الترحيل قبل حفظ الحالة، فيثبت
    الرقم مع الترحيل أو يتراجع معه.

    generate: عدّاد بديل للموديولات التي تحتفظ بعدّادها الداخلي
    (procurement.DocumentCounter) — يستقبل الشركة ويعيد الرقم، فلا
    يتغيّر تسلسل أرقامها القائم ولا يُعاد ترقيم مستنداتها القديمة.
    """
    current = (getattr(document, field, "") or "").strip()
    if current:
        return current
    if generate is not None:
        number = generate(document.company)
    else:
        from .services import next_number

        number = next_number(document.company, counter_field, prefix)
    setattr(document, field, number)
    document.save(update_fields=[field])
    return number


def _posted_query(model, *, status_field: str, posted_statuses):
    return Q(**{f"{status_field}__in": tuple(posted_statuses)})


def last_posted_date(*, model, company, date_field: str, status_field: str = "status", posted_statuses=()):
    """آخر تاريخ ترحيل مسجَّل لنوع المستند نفسه في الشركة."""
    return (
        model.objects.filter(_posted_query(model, status_field=status_field, posted_statuses=posted_statuses))
        .filter(company=company)
        .exclude(**{f"{date_field}__isnull": True})
        .aggregate(last=Max(date_field))["last"]
    )


def assert_posting_date_not_before_last(
    *,
    model,
    company,
    date_field: str,
    posting_date,
    label: str,
    posted_statuses,
    status_field: str = "status",
    exclude_pk=None,
) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.

    الترحيل بأثر رجعي داخل تسلسل النوع مرفوض لأن ترتيب الأرقام يجب أن
    يطابق ترتيب التواريخ — وإلا صار تقرير الفترة يقرأ مستندًا رقمه أصغر
    بعد مستند رقمه أكبر. الرسالة تسمّي آخر تاريخ مسموح صراحةً.
    """
    if posting_date is None:
        return
    query = model.objects.filter(_posted_query(model, status_field=status_field, posted_statuses=posted_statuses))
    query = query.filter(company=company)
    if exclude_pk is not None:
        query = query.exclude(pk=exclude_pk)
    last = query.exclude(**{f"{date_field}__isnull": True}).aggregate(last=Max(date_field))["last"]
    if last is not None and posting_date < last:
        raise ValueError(
            f"لا يمكن ترحيل {label} بتاريخ {posting_date} — آخر {label} مرحّل بتاريخ {last}. "
            f"آخر تاريخ مسموح للترحيل هو {last} أو ما بعده."
        )
