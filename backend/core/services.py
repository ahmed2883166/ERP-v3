"""خدمات النواة: إنشاء شركة جديدة بكل بنيتها الافتراضية."""

import calendar
from datetime import date

from django.db import transaction

from .models import Branch, Company, Currency, FiscalYear, Period, Sequence
from django.utils import timezone
from core.dates_ar import fmt_date_ar


def get_or_create_currency(code: str) -> Currency:
    """إرجاع العملة بالكود، أو إنشاؤها بأسماء افتراضية."""
    defaults = {
        "EGP": ("جنيه مصري", "Egyptian Pound", "ج.م"),
        "USD": ("دولار أمريكي", "US Dollar", "$"),
        "SAR": ("ريال سعودي", "Saudi Riyal", "ر.س"),
        "AED": ("درهم إماراتي", "UAE Dirham", "د.إ"),
        "KWD": ("دينار كويتي", "Kuwaiti Dinar", "د.ك"),
        "EUR": ("يورو", "Euro", "€"),
    }
    name_ar, name_en, symbol = defaults.get(code.upper(), (code, code, code))
    currency, _ = Currency.objects.get_or_create(
        code=code.upper(),
        defaults={"name_ar": name_ar, "name_en": name_en, "symbol": symbol},
    )
    return currency


def assert_not_self_approval(company_id, created_by_id, approver, message=None, exc=ValueError):
    """حارس فصل الأدوار حسب إعداد الشركة (prevent_self_approval، افتراضيًا مفعّل).

    يُقرأ الإعداد من قاعدة البيانات لحظة الاعتماد حتى يسري تغييره فورًا.
    بلا منشئ مسجل أو بلا معتمِد لا حارس (مسارات النظام/الترحيل الداخلي).
    """
    approver_id = getattr(approver, "pk", None)
    if not company_id or not created_by_id or not approver_id or created_by_id != approver_id:
        return
    enabled = Company.objects.filter(pk=company_id).values_list("prevent_self_approval", flat=True).first()
    if enabled:
        raise exc(message or "لا يجوز أن يعتمد منشئ المستند مستنده بنفسه؛ يعتمده مستخدم آخر.")


ARABIC_MONTHS = [
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
]


def build_periods(fy: FiscalYear) -> None:
    """بناء الفترات الشهرية للسنة المالية (12 فترة لسنة كاملة).

    تُبنى فقط إن لم توجد فترات بعد، فلا تتكرر عند إعادة النداء.
    الفترات تغطي من بداية السنة لنهايتها شهرًا شهرًا بلا فجوة/تداخل.
    """
    if fy.periods.exists():
        return
    cursor = fy.start_date
    while cursor <= fy.end_date:
        last_day = calendar.monthrange(cursor.year, cursor.month)[1]
        period_end = min(date(cursor.year, cursor.month, last_day), fy.end_date)
        Period.objects.create(
            fiscal_year=fy,
            name=f"{ARABIC_MONTHS[cursor.month - 1]} {cursor.year}",
            start_date=cursor,
            end_date=period_end,
        )
        cursor = period_end.fromordinal(period_end.toordinal() + 1)


def create_fiscal_year(company, year: int) -> FiscalYear:
    """إنشاء سنة مالية + 12 فترة شهرية."""
    fy, _created = FiscalYear.objects.get_or_create(
        company=company,
        name=str(year),
        defaults={"start_date": date(year, 1, 1), "end_date": date(year, 12, 31)},
    )
    if fy.periods.count() == 0:
        build_periods(fy)
    return fy


@transaction.atomic
def next_number(company, counter_field: str, prefix: str) -> str:
    """رقم متسلسل جديد من عدّاد (الشركة، نوع المستند).

    يُقفل صف Sequence الخاص بهذا النوع وحده — لا صف الشركة — فلا
    تتعطل أنواع المستندات الأخرى ولا عمليات الشركة عند التزامن.
    ``counter_field`` هو doc_type (أسماء عدّادات Company القديمة
    نفسها للتوافق، وتُبذر منها القيمة عند أول استخدام إن غاب الصف).
    """
    from .models import Company

    sequence = Sequence.objects.select_for_update().filter(company_id=company.pk, doc_type=counter_field).first()
    if sequence is None:
        initial = 0
        if counter_field in {field.name for field in Company._meta.fields}:
            initial = Company.objects.filter(pk=company.pk).values_list(counter_field, flat=True).first() or 0
        sequence, created = Sequence.objects.get_or_create(
            company_id=company.pk,
            doc_type=counter_field,
            defaults={"value": initial},
        )
        if not created:
            # سبقنا خيط آخر بإنشاء الصف: اقفله واقرأ قيمته الحالية.
            sequence = Sequence.objects.select_for_update().get(pk=sequence.pk)
    sequence.value += 1
    sequence.save(update_fields=["value"])
    return f"{prefix}-{sequence.value:05d}"


@transaction.atomic
def create_company_with_setup(
    *,
    name,
    currency_code="EGP",
    tax_number="",
    phone="",
    email="",
    address="",
    activities=None,
    country="EG",
    prevent_self_approval=True,
):
    """إنشاء شركة + فرع رئيسي + سنة مالية حالية. لا ينشئ دليل الحسابات
    (مسؤولية accounting) ولا يفعّل الموديولات (مسؤولية modules)."""
    from .models import Company

    currency = get_or_create_currency(currency_code)
    company = Company.objects.create(
        name=name,
        tax_number=tax_number,
        phone=phone,
        email=email,
        address=address,
        currency=currency,
        country=country if country in ("EG", "SA") else "EG",
        activities=list(activities or []),
        prevent_self_approval=prevent_self_approval,
    )
    Branch.objects.create(company=company, name="الفرع الرئيسي", is_main=True)
    create_fiscal_year(company, timezone.localdate().year)
    return company


def _posted_entries_in_range(company_id, start_date, end_date):
    """قيود اليومية المرحّلة داخل مدى تاريخي (استيراد مؤجل لتفادي الدورة)."""
    from accounting.models import JournalEntry

    return JournalEntry.objects.filter(
        company_id=company_id,
        status=JournalEntry.Status.POSTED,
        entry_date__gte=start_date,
        entry_date__lte=end_date,
    )


def fiscal_year_delete_blockers(fiscal_year) -> list[str]:
    """أسباب رفض حذف سنة مالية — قائمة عربية، فارغة تعني أن الحذف مسموح.

    حذف السنة يُسقط فتراتها (CASCADE) ولا يحذف قيودها: القيود المرحّلة
    تبقى بلا فترة تحكمها، فينكسر الإقفال الشهري للسنة كلها بلا رجعة.
    لذلك يُرفض الحذف إذا كانت بالسنة قيود مرحّلة، أو فترة مقفلة، أو
    قيد إقفال — وسنة بلا أي منها تبقى قابلة للحذف.
    """
    blockers: list[str] = []
    if fiscal_year.closing_entry_id:
        blockers.append(f"السنة المالية «{fiscal_year.name}» بها قيد إقفال مرحّل؛ أعد فتحها بدل حذفها.")
    closed_periods = list(
        fiscal_year.periods.filter(is_closed=True).order_by("start_date").values_list("name", flat=True)[:3]
    )
    if closed_periods:
        blockers.append("بها فترات مقفلة (" + "، ".join(closed_periods) + ")؛ أعد فتح الفترات أولًا.")
    posted = _posted_entries_in_range(fiscal_year.company_id, fiscal_year.start_date, fiscal_year.end_date)
    count = posted.count()
    if count:
        first = posted.order_by("entry_date", "pk").first()
        blockers.append(
            f"بها {count} من القيود المرحّلة داخل مداها (أقدمها {first.number} بتاريخ {fmt_date_ar(first.entry_date)})؛ "
            "حذف السنة يُسقط فتراتها فتترك هذه القيود بلا فترة وتنكسر المطابقة الشهرية للسنة كلها."
        )
    return blockers


def fiscal_year_date_change_blockers(fiscal_year, start_date, end_date) -> list[str]:
    """أسباب رفض تعديل حدود سنة مالية — قائمة عربية فارغة تعني السماح.

    تقصير السنة يترك قيودًا مرحّلة داخل حدودها القديمة خارج أي فترة
    تغطيها، فلا تدخل في أرصدة الإقفال ولا في تقارير السنة، ويصير
    الإقفال ناقصًا بلا أن يشتكي أحد. وكذلك حدود سنة بها فترة مقفلة:
    الفترة المقفلة أرقامها اعتُمدت، وتغيير السنة حولها يمسّها.
    سنة بلا قيود مرحّلة ولا فترات مقفلة تُقبل حدودها الجديدة.
    """
    current = (
        FiscalYear.objects.filter(pk=fiscal_year.pk).values("start_date", "end_date").first()
        if fiscal_year.pk
        else None
    )
    if current is not None and (start_date, end_date) == (current["start_date"], current["end_date"]):
        return []
    if current is not None:
        old_start, old_end = current["start_date"], current["end_date"]
    else:
        old_start, old_end = fiscal_year.start_date, fiscal_year.end_date

    blockers: list[str] = []
    closed = fiscal_year.periods.filter(is_closed=True).order_by("start_date").first()
    if closed is not None:
        blockers.append(
            f"السنة المالية «{fiscal_year.name}» بها فترة مقفلة («{closed.name}») — "
            "لا تُعدّل حدودها قبل إعادة فتح الفترات."
        )
    outside = _posted_entries_in_range(fiscal_year.company_id, old_start, old_end).exclude(
        entry_date__gte=start_date,
        entry_date__lte=end_date,
    )
    count = outside.count()
    if count:
        first = outside.order_by("entry_date", "pk").first()
        blockers.append(
            f"تعديل الحدود يترك {count} من القيود المرحّلة خارج السنة المالية الجديدة "
            f"(أقدمها {first.number} بتاريخ {fmt_date_ar(first.entry_date)}) — أبقِ الحدود أو راجع القيود أولًا."
        )
    return blockers
