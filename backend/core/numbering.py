"""ترقيم المستندات: الرقم يُمنح عند الترحيل أو أول خروج من المسودة.

قرار المالك (١٢/٢٠٢٦): المسودة بلا رقم، والرقم يُولَّد لحظة الترحيل
(أو أول انتقال من المسودة للمستندات التي لا ترحيل لها). فلا يتسرب رقم
لمستند لم يُعتمد، ولا يُحجز تسلسل لمسودة تُحذف.

الرقم اليدوي (قرار المالك ١٨/١٢/٢٠٢٦ — فاتورة البيع والشراء فقط):
المستخدم يكتب رقم المستند بنفسه في المسودة، ويُثبَّت عند الترحيل بعد
فحص تكراره في الشركة لنفس نوع المستند، ويُقدَّم العدّاد عليه فلا يصطدم
الرقم التلقائي التالي برقم يدوي عالٍ.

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

from .services import SEQUENCE_MAX, next_number
from core.dates_ar import fmt_date_ar

DRAFT_LABEL = "مسودة"

# أقصى عدد أرقام متتالية محجوزة يُتجاوزها الترقيم التلقائي قبل أن يُعلن
# الفشل بدل أن يدور بلا نهاية.
NUMBER_SKIP_LIMIT = 1000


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
    model = type(instance)
    _seed_counter(instance.company, counter_field, prefix, model, field)
    # الرقم التلقائي لا يُمنح لمستندين: رقم يحمله مستند قائم (رقم يدوي في
    # مسودة، أو رقم قديم بلا عدّاد) يُتجاوز بدل أن يصطدم بقيد التفرّد عند
    # الحفظ — والعدّاد يكمل بعد الرقم اليدوي بدل أن ينكسر عنده.
    for _attempt in range(NUMBER_SKIP_LIMIT):
        number = next_number(instance.company, counter_field, prefix)
        if not number_in_use(model, instance.company_id, number, field=field, exclude_pk=instance.pk):
            break
    else:
        raise ValueError(f"تعذّر منح {prefix} رقمًا جديدًا: {NUMBER_SKIP_LIMIT} رقمًا متتاليًا كلها محجوزة لمستندات قائمة.")
    setattr(instance, field, number)
    return number


def assert_not_before_last_numbered(
    company, model, date_field: str, value, *, label: str, exclude_pk=None, extra_filter=None
) -> None:
    """يمنع ترحيل مستند بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه.

    آخر مستند مُرقَّم = مستند له رقم (خارج المسودة). الرسالة تذكر أقدم
    تاريخ مسموح صراحةً، فلا يخمّن المستخدم.

    ``extra_filter`` (Q اختياري) يحصر المقارنة في المستندات التي أُرقّمت
    فعلًا بالترحيل. المستندات التي صار لها رقم يدوي وهي ما زالت مسودة لا
    تُثقل الحارس: رقم مكتوب في مسودة لم يُرحَّل بعد لا يمنع ترحيل مستند
    أقدم، وإلا رُفضت فاتورة قديمة بسبب مسودة لم تُعتمد بعد.
    """
    if value is None:
        return
    qs = (
        model.objects.filter(company=company)
        .exclude(**{f"{date_field}__isnull": True})
        .exclude(**{f"{date_field}": None})
    )
    qs = qs.exclude(number="")
    if extra_filter is not None:
        qs = qs.filter(extra_filter)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    last = qs.order_by(f"-{date_field}").values_list(date_field, flat=True).first()
    if last is not None and value < last:
        raise ValueError(
            f"لا يمكن ترحيل {label} بتاريخ {fmt_date_ar(value)} — آخر {label} مُرقَّم بتاريخ {fmt_date_ar(last)}. "
            f"سجّل من {fmt_date_ar(last)} فصاعدًا، أو صحّح تاريخ المستند. "
            f"(أقدم تاريخ مسموح: {fmt_date_ar(last)}.)"
        )


def manual_number_error(label: str, number: str) -> str:
    """رسالة رفض الرقم اليدوي المكرر — تسمّي الرقم وتقول البديل."""
    return (
        f"رقم {label} «{number}» مستخدم بالفعل لمستند آخر من النوع نفسه في هذه الشركة — "
        "اكتب رقمًا غيره أو اترك الخانة فارغة ليأخذ الرقم التالي تلقائيًا عند الترحيل."
    )


def manual_number_problem(prefix: str, number: str, label: str = "المستند") -> str | None:
    """سبب رفض الرقم اليدوي (None إن كان مقبولًا).

    الصيغة المقبولة واحدة فقط: صيغة الترقيم التلقائي نفسها — «البادئة-أرقام»
    بالأصفار على خمس خانات (INV-00042). رقم بصيغة تانية («INV 500» أو
    «INV-500» أو «2026/7») يُرفض: «INV-500» و«INV-00500» نصان مختلفان في
    قاعدة البيانات ورقم واحد في نظر من يقرأ الفاتورة، فتمرّ فاتورتان بالرقم
    نفسه. والسقف: عدّاد التسلسل PositiveIntegerField (int32)، فرقم أكبر منه
    كان يفشل عند الحفظ بخطأ 500 بدل رسالة تقول الحد.
    """
    value = (number or "").strip()
    if not value:
        return None
    match = re.fullmatch(rf"{re.escape(prefix)}-(\d+)", value)
    if match is None or value != f"{prefix}-{int(match.group(1)):05d}":
        return (
            f"رقم {label} لازم يكون بصيغة {prefix}-أرقام بالأصفار مثل {prefix}-00042 — "
            f"«{value}» غير مطابق. اكتب مثلًا {prefix}-00042 أو اترك الخانة فارغة ليأخذ الرقم التالي عند الترحيل."
        )
    if int(match.group(1)) > SEQUENCE_MAX:
        return (
            f"رقم {label} «{value}» أكبر من سقف الترقيم ({SEQUENCE_MAX}) — "
            "اكتب رقمًا أصغر أو اترك الخانة فارغة ليأخذ الرقم التالي عند الترحيل."
        )
    return None


def number_in_use(model, company_id, number, *, field: str = "number", exclude_pk=None) -> bool:
    """هل الرقم مأخوذ في الشركة لنفس نوع المستند؟ (بلا حساسية لحالة الحروف)

    نوع المستند = الموديل نفسه: لكل نوع عدّاده وبادئته، فرقم فاتورة بيع
    لا يتعارض مع رقم فاتورة شراء. المقارنة بلا حساسية للحالة لأن
    «INV-00007» و«inv-00007» رقم واحد في نظر من يقرأ المستند.
    """
    value = (number or "").strip()
    if not value:
        return False
    qs = model.objects.filter(company_id=company_id, **{f"{field}__iexact": value})
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists()


def _lock_counter(company, counter_field: str, prefix: str, model, field: str = "number"):
    """صف العدّاد مقفولًا، مبذورًا من أعلى رقم موجود إن لم يكن له صف بعد."""
    from .models import Sequence

    _seed_counter(company, counter_field, prefix, model, field)
    return Sequence.objects.select_for_update().filter(company_id=company.pk, doc_type=counter_field).first()


@transaction.atomic
def claim_manual_number(
    instance, counter_field: str, prefix: str, *, field: str = "number", label: str = "المستند"
) -> str:
    """يثبّت الرقم المكتوب على المستند قبل الترحيل: يرفض المكرر ويقدّم العدّاد عليه.

    الصيغة تُفحص عند الكتابة (``manual_number_problem`` في المسلسل)، والفحص
    هنا هو الحكم النهائي على التكرار لأن الترحيل هو لحظة ثبوت الرقم. والعدّاد
    يُقدَّم إلى قيمة الرقم، فلا يصطدم الرقم التلقائي التالي برقم يدوي عالٍ:
    بعد INV-00500 يصير التالي INV-00501.
    """
    current = (getattr(instance, field, "") or "").strip()
    if not current:
        return ""
    setattr(instance, field, current)
    model = type(instance)
    # قفل العدّاد قبل الفحص: ترحيلان متزامنان بنفس الرقم اليدوي يتسلسلان،
    # فيرى الثاني رقم الأول بعد ثبوته ويرفضه برسالة عربية، لا بخطأ قاعدة
    # بيانات من قيد التفرّد.
    sequence = _lock_counter(instance.company, counter_field, prefix, model, field)
    if number_in_use(model, instance.company_id, current, field=field, exclude_pk=instance.pk):
        raise ValueError(manual_number_error(label, current))
    # الصيغة تُفحص عند الكتابة (مسلسل الشاشة) لا هنا: مستندات قديمة أو
    # مستوردة تحمل أرقامًا بصيغة أخرى («PI-TEST»، «S-C-1») وكانت تُرحَّل
    # قبل هذا التغيير، فلا يجوز أن يتوقف ترحيلها الآن. الفحص هنا يقف عند
    # حدود العدّاد: رقم بصيغة «البادئة-أرقام» يُقدَّم عليه، وما فوق سقف
    # int32 يُرفض برسالة بدل خطأ قاعدة بيانات.
    match = re.fullmatch(rf"{re.escape(prefix)}-(\d+)", current)
    if match is not None:
        value = int(match.group(1))
        if value > SEQUENCE_MAX:
            raise ValueError(f"رقم {label} «{current}» أكبر من سقف الترقيم ({SEQUENCE_MAX}) — اكتب رقمًا أصغر.")
        if sequence is not None and sequence.value < value:
            sequence.value = value
            sequence.save(update_fields=["value"])
    return current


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
        f"سجّل من {fmt_date_ar(last)} فصاعدًا، أو صحّح تاريخ المستند. "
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
