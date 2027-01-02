"""خدمات النواة: إنشاء شركة جديدة بكل بنيتها الافتراضية."""

import calendar
import logging
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone


from .dates_ar import fmt_date_ar
from .models import Branch, Company, Currency, FiscalYear, Period, Sequence

logger = logging.getLogger(__name__)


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
    # القاعدة: المنع شغال إلا إذا أوقفته الشركة صراحةً. غياب الإعداد (شركة
    # محذوفة/صف ناقص) لا يفتح الباب: الحارس يسقط بالاختيار لا بالغياب.
    if enabled is False:
        return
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


def _add_years(day: date, years: int) -> date:
    """نفس اليوم بعدد سنوات (٢٩ فبراير ← ٢٨ فبراير في سنة غير كبيسة)."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def fiscal_year_bounds(start_month: int, today: date) -> tuple[date, date]:
    """حدود السنة المالية التي تغطي «اليوم» وتبدأ في الشهر المطلوب.

    سنة تبدأ ١ يوليو وتنتهي ٣٠ يونيو: يوم ٢٣ ديسمبر ٢٠٢٦ يقع في السنة
    التي بدأت ١ يوليو ٢٠٢٦، لا في سنة تبدأ يوليو ٢٠٢٧.
    """
    month = int(start_month or 1)
    if not 1 <= month <= 12:
        raise ValueError("شهر بداية السنة المالية يجب أن يكون بين ١ و١٢.")
    start = date(today.year, month, 1) if today.month >= month else date(today.year - 1, month, 1)
    return start, _add_years(start, 1) - timedelta(days=1)


def rebuild_periods(fy: FiscalYear) -> None:
    """إعادة بناء الفترات الشهرية بعد تغيير حدود السنة.

    تقصير السنة يترك فترات خارج حدودها (فترات تقبل ترحيلًا بتاريخ لم تعد
    السنة تغطيه)، وتمديدها يترك أشهرًا بلا فترة فيرفض الترحيل فيها بلا
    سبب ظاهر. الحارس في المسار (لا قيود مرحّلة خارج الحدود الجديدة، ولا
    فترة مقفلة) هو ما يجعل الحذف وإعادة البناء آمنين.
    """
    fy.periods.all().delete()
    build_periods(fy)


def backdate_payroll_rulesets(company, start_date) -> None:
    """ب32 (بند ٤٨): سنة مالية أقدم تُنشأ بعد بذر قواعد المرتبات.

    القواعد تُبذر مرة واحدة على أقدم سنة موجودة وقت البذر. لو أُنشئت سنة
    أقدم بعدها بقيت القواعد سارية من سنة البذر، فتُرفض دورات السنوات
    الأقدم. السريان يُمدّ إلى الخلف على أقدم سنة مالية دائمًا.

    لا يمسّ قاعدة أُنشئت بتاريخ سريان أقدم بالفعل (`effective_from__gt`)،
    ولا قاعدة مغلقة (`effective_to`)، ولا قاعدة معطّلة.
    """
    from hr.models import PayrollRuleSet

    PayrollRuleSet.objects.filter(
        company=company,
        is_active=True,
        effective_to__isnull=True,
        effective_from__gt=start_date,
    ).update(effective_from=start_date)


def create_fiscal_year_for_company(company, start_month: int | None = None) -> FiscalYear:
    """أول سنة مالية للشركة: تبدأ من شهر الشركة لا من يناير افتراضيًا.

    بلا شهر محدد (أو بالشهر ١) تبقى النتيجة كما كانت: ١ يناير – ٣١ ديسمبر
    من سنة الإنشاء. ولو اختارت الشركة يوليو تُبذر سنة ١ يوليو – ٣٠ يونيو
    التي تغطي تاريخ الإنشاء، فلا تتعارض مع سنة ميلادية مزروعة سلفًا.
    """
    month = int(start_month if start_month is not None else (company.fiscal_year_start_month or 1))
    start, end = fiscal_year_bounds(month, timezone.localdate())
    # الاسم: «2026» لسنة ميلادية، و«2026/2027» لسنة تعبر سنتين ميلاديتين —
    # اسم واحد يقرأه المحاسب بلا سؤال عن أي سنة يقصد.
    name = str(start.year) if (start.month, start.day) == (1, 1) else f"{start.year}/{end.year}"
    fy, _created = FiscalYear.objects.get_or_create(
        company=company,
        name=name,
        defaults={"start_date": start, "end_date": end},
    )
    if fy.periods.count() == 0:
        build_periods(fy)
    backdate_payroll_rulesets(company, fy.start_date)
    return fy


def create_fiscal_year(company, year: int) -> FiscalYear:
    """إنشاء سنة مالية + 12 فترة شهرية."""
    fy, _created = FiscalYear.objects.get_or_create(
        company=company,
        name=str(year),
        defaults={"start_date": date(year, 1, 1), "end_date": date(year, 12, 31)},
    )
    if fy.periods.count() == 0:
        build_periods(fy)
    backdate_payroll_rulesets(company, fy.start_date)
    return fy


# سقف عدّاد التسلسل: مشتق من نوع العمود Sequence.value (core.models.Sequence)
# وهو PositiveIntegerField أي int32. لو تحوّل العمود يومًا إلى BigInteger
# (أو SmallInteger) يتحدّث هذا الرقم معه، وإلا صار الفحصان هنا وفي
# core.numbering (رقم يدوي فوق السقف، ومنع زيادة العدّاد فوقه) بلا معنى.
SEQUENCE_MAX = 2_147_483_647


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
    if sequence.value >= SEQUENCE_MAX:
        raise ValueError(
            f"عدّاد ترقيم هذا النوع وصل سقفه ({SEQUENCE_MAX}) — لا يمكن منح رقم جديد تلقائيًا. "
            "اكتب الرقم يدويًا برقم أصغر."
        )
    sequence.value += 1
    sequence.save(update_fields=["value"])
    return f"{prefix}-{sequence.value:05d}"


def _is_duplicate_company_name_error(exc) -> bool:
    """هل IntegrityError سببه قيد اسم الشركة الموحَّد (لا قيد آخر)؟"""
    parts = [str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.append(str(cause))
    text = " ".join(parts)
    return "uniq_company_name_normalized" in text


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
    fiscal_year_start_month=1,
):
    """إنشاء شركة + فرع رئيسي + سنة مالية حالية. لا ينشئ دليل الحسابات
    (مسؤولية accounting) ولا يفعّل الموديولات (مسؤولية modules).

    fiscal_year_start_month: الشهر الذي تبدأ فيه سنة الشركة (١ يناير
    افتراضيًا، ٧ ليوليو). السنة الأولى تُبنى عليه بدل يناير المفروض.
    """
    from django.db import IntegrityError
    from django.db.models.functions import Lower, Trim

    from .models import Company

    currency = get_or_create_currency(currency_code)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("اسم الشركة مطلوب.")
    # شهر البداية يُفحص قبل إنشاء أي صف: شركة تُنشأ ثم تفشل سنتها الأولى
    # تبقى بلا سنة مالية ولا فترة تقبل ترحيلًا.
    try:
        start_month = int(fiscal_year_start_month or 1)
    except (TypeError, ValueError):
        raise ValueError("شهر بداية السنة المالية يجب أن يكون بين ١ و١٢.") from None
    if not 1 <= start_month <= 12:
        raise ValueError("شهر بداية السنة المالية يجب أن يكون بين ١ و١٢.")
    # فحص مبكر برسالة واضحة، والقيد الفريد في قاعدة البيانات هو الحكم عند
    # التزامن: طلبان بنفس الاسم في اللحظة نفسها يمرّان على الفحص معًا،
    # فيلتقط أحدهما IntegrityError ويُترجم لنفس الرسالة.
    duplicate = (
        Company.objects.annotate(_normalized=Lower(Trim("name"))).filter(_normalized=clean_name.lower()).exists()
    )
    if duplicate:
        raise ValueError(f"يوجد شركة بالاسم «{clean_name}» بالفعل — اختر اسمًا آخر.")
    try:
        company = Company.objects.create(
            name=clean_name,
            tax_number=tax_number,
            phone=phone,
            email=email,
            address=address,
            currency=currency,
            country=country if _known_country(country) else "EG",
            activities=list(activities or []),
            prevent_self_approval=prevent_self_approval,
            fiscal_year_start_month=start_month,
            # بند 44: الشركة الجديدة تبدأ بالمفتاح مشغّلًا — لا تقرير قائم
            # يتغيّر عندها، بخلاف الشركات الموجودة التي يبقى مفتاحها مقفولًا.
            post_dated_cheques_enabled=True,
        )
    except IntegrityError as exc:
        # كل IntegrityError كان يُترجم لرسالة «الاسم موجود» — رسالة كاذبة
        # توجّه المستخدم لمكان غلط. الحقيقة قد تكون مرجعًا ناقصًا (عملة غير
        # مسجّلة) أو أي قيد آخر. الاسم المكرر وحده يقول «الاسم موجود»،
        # وغيرُه يقول رسالة صادقة وتفاصيله في سجل الخادم.
        if _is_duplicate_company_name_error(exc):
            raise ValueError(f"يوجد شركة بالاسم «{clean_name}» بالفعل — اختر اسمًا آخر.") from None
        logger.warning("create_company_with_setup: IntegrityError غير متوقع", exc_info=True)
        raise ValueError("تعذّر إنشاء الشركة: مرجع أو بيانات مطلوبة ناقصة (تفاصيل تقنية في سجل الخادم).") from None
    Branch.objects.create(company=company, name="الفرع الرئيسي", is_main=True)
    # السنة المالية الافتراضية عند إنشاء الشركة تتبع التاريخ الحقيقي لا ساعة
    # التشغيل (TEST_TODAY): هي "السنة التي أُنشئت فيها الشركة"، لا تاريخ مستند
    # مالي. الاختبارات اللي بتثبّت الساعة على ٢٠٢٧ بترحّل على تواريخ ٢٠٢٦،
    # فبذر سنة ٢٠٢٧ كان بيسيب كل ترحيلاتها بلا فترة مفتوحة.
    # وتبدأ من شهر بداية السنة الذي اختارته الشركة (يوليو مثلًا) لا من يناير.
    create_fiscal_year_for_company(company, start_month)
    return company


@transaction.atomic
def create_company_with_full_setup(
    *,
    name,
    currency_code="EGP",
    country="EG",
    tax_number="",
    phone="",
    email="",
    address="",
    activities=None,
    prevent_self_approval=True,
    fiscal_year_start_month=1,
    manager=None,
    manager_data=None,
    actor=None,
):
    """إنشاء شركة كاملة من داخل البرنامج — في معاملة واحدة أو لا شيء.

    مسار الإعداد الأولي يبني الشركة بكل بنيتها لكنه مسموح مرة واحدة في
    عمر التركيب. هذه الخدمة تعيد البناء نفسه لشركة إضافية: شركة + فرع
    رئيسي + سنة مالية وفتراتها + دليل حسابات + موديولات النواة والأنشطة
    + أكواد الضريبة ونسب خصم المنبع + بذرة الموارد البشرية + مدير الشركة
    (مستخدم قائم يُربط أو مستخدم جديد) + الأدوار الافتراضية وإسناد دور
    المدير.

    أي خطوة تفشل تُرجع كل ما سبقها (المعاملة): لا شركة يتيمة بلا دليل
    حسابات ولا مدير — وهو العيب نفسه الذي مُنع في CompanyViewSet.

    manager: مستخدم قائم (بلا شركة) يُربط مديرًا.
    manager_data: بيانات مستخدم جديد (username, password, …).
    أحدهما فقط، ويُتحقق من ذلك قبل أي إنشاء.
    """
    from accounting.services import seed_default_chart
    from audit.services import log_action
    from hr.services import seed_company_hr_defaults
    from modules.services import activate_activity, activate_core_modules
    from permissions.services import assign_role, seed_default_roles
    from tax.services import seed_tax_codes, seed_wht_rates

    from .models import User

    if (manager is None) == (manager_data is None):
        raise ValueError("حدد مدير الشركة: مستخدمًا قائمًا أو بيانات مستخدم جديد — لا الاثنين ولا دونهما.")

    activities = list(dict.fromkeys(activities or []))
    company = create_company_with_setup(
        name=name,
        currency_code=currency_code,
        country=country,
        tax_number=tax_number,
        phone=phone,
        email=email,
        address=address,
        activities=activities,
        prevent_self_approval=prevent_self_approval,
        fiscal_year_start_month=fiscal_year_start_month,
    )
    branch = company.branches.filter(is_main=True).first()

    # دليل الحسابات قبل الموديولات: موديولات الأنشطة تفترض وجود الدليل.
    seed_default_chart(company)
    activate_core_modules(company)
    for activity in activities:
        activate_activity(company, activity)
    # بذر الضرائب والمرتبات هنا بدل ترك الشاشات فارغة حتى أول فتح: الشركة
    # تبدأ بأكوادها القياسية ونسب خصم المنبع وقواعد المرتبات جاهزة.
    seed_tax_codes(company)
    seed_wht_rates(company)

    if manager is not None:
        user = manager
        user.company = company
        user.branch = branch
        user.role = User.Role.ADMIN
        user.is_staff = True
        user.save(update_fields=["company", "branch", "role", "is_staff"])
        manager_created = False
    else:
        data = dict(manager_data)
        user = User.objects.create_user(
            username=data["username"],
            password=data["password"],
            first_name=data.get("first_name") or "",
            last_name=data.get("last_name") or "",
            email=data.get("email") or "",
            role=User.Role.ADMIN,
            company=company,
            branch=branch,
            is_staff=True,
            is_superuser=False,
        )
        manager_created = True

    # مالك الشركة = حساب المدير الذي أُنشئت به — تفعيل الموديولات مقصور عليه.
    company.owner = user
    company.save(update_fields=["owner"])

    roles = seed_default_roles(company)
    # دور المدير يُسند على مستوى الشركة (بلا فرع): صلاحية «كل الفروع» فيه
    # غير قابلة للتقييد بفرع أصلًا، وإسنادها لفرع كان يوسّع **كل** أدوار
    # صاحبها على كل الفروع. الفرع يبقى على حساب المستخدم نفسه.
    assignment = assign_role(user, roles["admin"], company, None)
    seed_company_hr_defaults(company)

    # تدقيق: كل قطعة أُنشئت هنا لها سطرها بفاعل معروف. سطر إنشاء الشركة
    # نفسه يُسجَّل من الواجهة (company_create) كما في المسار القديم.
    actor = actor or user
    if branch is not None:
        log_action(
            user=actor,
            company=company,
            action="create",
            resource_type="branch",
            object_id=branch.pk,
            branch=branch,
            label=branch.name,
            details={"event": "company_setup_main_branch", "company_id": company.pk},
        )
    log_action(
        user=actor,
        company=company,
        action="create" if manager_created else "update",
        resource_type="user",
        object_id=user.pk,
        branch=branch,
        label=user.username,
        details={
            "event": "company_setup_manager_created" if manager_created else "company_setup_manager_linked",
            "company_id": company.pk,
            "branch_id": branch.pk if branch else None,
            "activities": activities,
        },
    )
    log_action(
        user=actor,
        company=company,
        action="create",
        resource_type="user_role",
        object_id=assignment.pk,
        branch=branch,
        label=f"{user.username} — {roles['admin'].name_ar}",
        details={
            "snapshot": {
                "user_id": user.pk,
                "username": user.username,
                "role_id": roles["admin"].pk,
                "role_code": roles["admin"].code,
                "company_id": company.pk,
                "branch_id": branch.pk if branch else None,
            }
        },
    )
    return {
        "company": company,
        "branch": branch,
        "manager": user,
        "manager_created": manager_created,
        "roles": roles,
    }


def _known_country(code):
    """هل الكود بلد معروف؟ من جدول البلدان (بيانات) لا من قائمة في الكود.

    القائمة الثابتة كانت تجعل إضافة بلد ثالث تحتاج تعديل كود قبل أن تُقبل
    الشركة؛ الجدول هو مصدر الحقيقة: بلد جديد = صف + حزمة، لا سطر كود.
    """
    from countries.services import country as country_row

    return country_row(code) is not None


def _posted_entries_in_range(company_id, start_date, end_date):
    """قيود اليومية الداخلة في الأرصدة داخل مدى تاريخي (استيراد مؤجل لتفادي الدورة).

    تتبع اتفاق EFFECTIVE_STATUSES (accounting/services.py): القيد المعكوس
    يبقى في تاريخه وقيد العكس يلغيه، فالحالة REVERSED علامة عرض لا استبعاد.
    استبعاد المعكوس هنا كان يجعل سنة مالية «بلا قيود» وهي مليئة بقيود
    معكوسة داخلها، فيُسمح بحذفها/تضييقها فتبقى تلك القيود بلا فترة.
    """
    from accounting.models import JournalEntry

    return JournalEntry.objects.filter(
        company_id=company_id,
        status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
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


def branch_documents(branch):
    """مستندات وسجلات مرتبطة بالفرع — حذفه يمحوها معه أو يفشل عليها.

    حذف الفرع كان يمر بلا فحص للمستندات: كل نموذج يشير إلى الفرع بـCASCADE
    (أصول، فواتير، حركات، موظفون...) كان يُحذف معه بصمت — أصل بـ100,000
    يختفي بمجرد حذف فرعه. ترجع dict {اسم النموذج العربي: العدد} لما على
    الفرع، وفارغة إن كان خاليًا. علاقات SET_NULL (مثل مستخدمي الفرع)
    لا تُحسب: حذف الفرع يفصلهم ولا يمحوهم.
    """
    from django.db import models

    blockers = {}
    for relation in branch._meta.related_objects:
        if not relation.one_to_many:
            continue
        if relation.on_delete not in (models.CASCADE, models.PROTECT, models.RESTRICT):
            continue
        model = relation.related_model
        if model._meta.label_lower == "core.user":
            continue
        count = model.objects.filter(**{relation.field.name: branch}).count()
        if count:
            blockers[str(model._meta.verbose_name)] = count
    return blockers


# ------------------------------------------------------------------ تغيير بلد الشركة
#
# البلد إعداد يُضبط مرة واحدة عند الإعداد، لا مفتاح يُقلب على شركة شغالة:
# كل رقم في الدفاتر (أكواد الضريبة، نسب الخصم، حدود التأمينات، شجرة
# الحسابات، أرقام التحقق) مبني على قواعد البلد الأول. تبديله بعد أي بيانات
# يخلط قواعد بلدين في دفاتر واحدة، ويجعل تقارير الفترة الواحدة تُقرأ
# بقاعدتين. لذلك: تغيير مسموح على شركة بلا أي بيانات فقط، ومع التغيير
# تُبدَّل البيانات المرجعية المبذورة (أكواد الضريبة ونسب الخصم والدليل)
# من حزمة البلد الجديد — لا تبقى بيانات البلد القديم بجوار البلد الجديد.

# (التطبيق، الموديل، ما يظهر في الرسالة) — أول ما يوجد يمنع التغيير.
COUNTRY_CHANGE_BLOCKERS = (
    ("accounting", "JournalEntry", "قيد يومية"),
    ("retail", "SalesInvoice", "فاتورة بيع"),
    ("retail", "SalesQuotation", "عرض سعر بيع"),
    ("retail", "SalesOrder", "أمر بيع"),
    ("retail", "SalesReturn", "مرتجع بيع"),
    ("retail", "CustomerReceipt", "سند قبض عميل"),
    ("purchasing", "PurchaseInvoice", "فاتورة شراء"),
    ("purchasing", "PurchaseOrder", "أمر شراء"),
    ("purchasing", "PurchaseReturn", "مرتجع شراء"),
    ("purchasing", "GoodsReceiptNote", "إذن استلام"),
    ("purchasing", "SupplierPayment", "سند صرف مورد"),
    ("hr", "Employee", "موظف"),
    ("hr", "PayrollCycle", "دورة مرتبات"),
    ("hr", "PayrollRuleSet", "مجموعة قواعد مرتبات"),
    ("partners", "Customer", "عميل"),
    ("partners", "Supplier", "مورد"),
)


def first_country_change_blocker(company):
    """أول بيانات حقيقية تمنع تغيير بلد الشركة — أو None لو الشركة بلا بيانات.

    السنة المالية التي تُفتح تلقائيًا مع إنشاء الشركة ليست «بيانات»: كل شركة
    لها واحدة قبل أن يدخل أحد شيئًا. المقصود ما يدل على عمل فعلي — إقفال
    فترة أو سنة، أو سنة مالية إضافية، أو أي مستند/قيد/طرف/موظف.
    """
    from django.apps import apps

    for app_label, model_name, label in COUNTRY_CHANGE_BLOCKERS:
        model = apps.get_model(app_label, model_name)
        if model.objects.filter(company=company).exists():
            return label
    from .models import FiscalYear, Period

    if Period.objects.filter(fiscal_year__company=company, is_closed=True).exists():
        return "فترة محاسبية مقفلة"
    if FiscalYear.objects.filter(company=company, is_closed=True).exists():
        return "سنة مالية مقفلة"
    if FiscalYear.objects.filter(company=company).count() > 1:
        return "سنة مالية إضافية"
    return None


def country_change_blocked_message(label):
    """رسالة عربية واحدة تسمّي أول بيانات موجودة."""
    return f"مينفعش تغيّر البلد بعد وجود بيانات — عندك {label} مثلًا. تغيير البلد بيتم مرة واحدة عند الإعداد."


def refresh_country_reference_data(company):
    """يبدّل البيانات المرجعية المبذورة لتتبع حزمة بلد الشركة الجديد.

    يُستدعى فقط حين يُسمح بتغيير البلد (شركة بلا بيانات):
      * أكواد الضريبة ونسب خصم المنبع: تُحذف وتُبذر من حزمة البلد الجديد.
      * دليل الحسابات: الأكواد نفسها في كل حزمة، فالاسم والنوع وتصنيف
        القوائم تُحدَّث في مكانها — لا حذف حسابات، لأن الربط المحاسبي
        وإعدادات الشركة تشير إليها.
    """
    from django.db.models.deletion import ProtectedError

    from accounting.models import ChartOfAccount
    from accounting.statement_class import derive_statement_class
    from countries.services import chart_for_seed
    from tax.models import TaxCode, WithholdingTaxRate
    from tax.services import seed_tax_codes, seed_wht_rates

    try:
        TaxCode.objects.filter(company=company).delete()
    except ProtectedError:  # مرتبطة بمستند: تُعطَّل بدل الحذف
        TaxCode.objects.filter(company=company).update(is_active=False)
    try:
        WithholdingTaxRate.objects.filter(company=company).delete()
    except ProtectedError:
        WithholdingTaxRate.objects.filter(company=company).update(is_active=False)

    # لا بذر حسابات في شجرة شركة قائمة: قاعدة ٩ ديسمبر — البرنامج لا يزرع
    # حسابات في دليل العميل، والحسابات تأتي من الربط. الأكواد الموجودة
    # تُحدَّث في مكانها فقط، وأي كود جديد في الحزمة لا يُضاف.
    accounts = {account.code: account for account in ChartOfAccount.objects.filter(company=company)}
    for code, name, kind in chart_for_seed(company.country):
        account = accounts.get(code)
        if account is None:
            continue
        statement_class = derive_statement_class(kind, [name], [code])[0]
        if (account.name_ar, account.kind, account.statement_class) != (name, str(kind), statement_class):
            account.name_ar = name
            account.kind = str(kind)
            account.statement_class = statement_class
            account.save(update_fields=["name_ar", "kind", "statement_class"])
    seed_tax_codes(company)
    seed_wht_rates(company)


SELF_APPROVAL_LOCKED_NOTICE = "بقى عندك مستخدمين — الاعتماد الذاتي اتقفل. تقدر تفتحه من إعدادات الشركة."


def enforce_self_approval_on_second_user(company, *, actor=None):
    """أول مستخدم ثانٍ نشط يُفعّل منع الاعتماد الذاتي تلقائيًا.

    التثبيت ينشئ مستخدمًا واحدًا، والمنع وقتها كان يوقف أول فاتورة بيع عند
    عميل بشخص واحد — فيبدأ التثبيت بالمنع مطفأ. أول ما تدخل شركة فيها
    مستخدم ثانٍ نشط، الحماية ترجع لوحدها: الشركة لم تعد شخصًا واحدًا، ووجود
    منشئ ومعتمِد منفصلين صار ممكنًا. الإعداد يبقى قابلًا للفتح من إعدادات
    الشركة، والتغيير يُسجَّل في التدقيق لأنه غيّر سياسة اعتماد بالنيابة عن
    المالك.

    يرجع True حين قلبه فعلًا (لتُعرض للمدير رسالة واضحة)، وFalse إن لم
    يلزم تغيير.
    """
    from .models import User  # noqa: PLC0415 — تفادي دورة استيراد مع موديولات الشركة

    if company is None or company.prevent_self_approval:
        return False
    if User.objects.filter(company=company, is_active=True).count() < 2:
        return False
    company.prevent_self_approval = True
    company.save(update_fields=["prevent_self_approval"])
    from audit.services import log_action

    log_action(
        user=actor if getattr(actor, "pk", None) else None,
        company=company,
        action="update",
        resource_type="company",
        object_id=company.pk,
        label=company.name,
        details={
            "changes": {"prevent_self_approval": {"old": False, "new": True}},
            "reason": "مستخدم ثانٍ نشط في الشركة: منع الاعتماد الذاتي فُعّل تلقائيًا.",
        },
    )
    return True
