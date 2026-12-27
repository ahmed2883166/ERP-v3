"""خدمة الشركاء: إنشاء عميل/مورّد مع ترحيل رصيده الافتتاحي إن وُجد."""

import datetime
import hashlib
import json
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from accounting.services import get_account, post_journal
from audit.decorators import audited
from audit.services import log_action
from core.models import Company

from .audit_trail import CUSTOMER_AUDIT_FIELDS, SUPPLIER_AUDIT_FIELDS, opening_balance_created
from .models import Customer, PartnerContact, PartnerMergeLog, Supplier
from core.clock import today as clock_today

# شروط السداد الافتراضية لأي شركة جديدة: نقدي + آجل 7/15/30/60 يومًا.
DEFAULT_PAYMENT_TERMS = [
    ("نقدي", 0, True),
    ("آجل 7 أيام", 7, False),
    ("آجل 15 يومًا", 15, False),
    ("آجل 30 يومًا", 30, False),
    ("آجل 60 يومًا", 60, False),
]


def ensure_default_payment_terms(company: Company):
    """إنشاء شروط السداد الافتراضية للشركة إن لم توجد (آمن عند التكرار).

    القفل على صف الشركة داخل معاملة يجعل الإنشاء مرة واحدة: طلبان
    متزامنان كانا يرميان IntegrityError على قيد الافتراضي الفريد (500)،
    وفشل جزئي كان يترك الشركة بلا شرط افتراضي إطلاقًا.
    """
    from .models import PaymentTerm

    with transaction.atomic():
        Company.objects.select_for_update().filter(pk=company.pk).first()
        existing = PaymentTerm.objects.filter(company=company)
        if existing.exists():
            return list(existing)
        created = []
        for name, days, is_default in DEFAULT_PAYMENT_TERMS:
            created.append(PaymentTerm.objects.create(company=company, name=name, days=days, is_default=is_default))
        return created


def default_payment_term(company: Company):
    """شرط السداد الافتراضي للشركة (ينشئ الافتراضيات عند الحاجة)."""
    from .models import PaymentTerm

    term = PaymentTerm.objects.filter(company=company, is_default=True).first()
    if term is None:
        ensure_default_payment_terms(company)
        term = PaymentTerm.objects.filter(company=company, is_default=True).first()
    return term


DEFAULT_TERMS_DAYS = 30


def company_default_terms_days(company):
    """مهلة السداد الافتراضية للشركة بالأيام — 30 يومًا إن لم تُضبط."""
    if company is None:
        return DEFAULT_TERMS_DAYS
    from accounting.models import AccountingSettings

    days = (
        AccountingSettings.objects.filter(company=company).values_list("default_payment_terms_days", flat=True).first()
    )
    return DEFAULT_TERMS_DAYS if days is None else int(days)


def due_date_for(partner, invoice_date):
    """تاريخ استحقاق فاتورة: تاريخها + أيام شرط سداد الشريك.

    الشريك بلا شرط محفوظ يأخذ الافتراضي؛ وإن لم يوجد افتراضي فاليوم نفسه.
    """
    if invoice_date is None:
        invoice_date = clock_today()
    if partner is None:
        # بلا شريك لا مهلة: تاريخ الاستحقاق هو تاريخ الفاتورة.
        return invoice_date
    # مهلة صريحة على العميل/المورّد تسبق شرط السداد والافتراضي العام.
    own_days = getattr(partner, "payment_terms_days", None)
    if own_days is not None:
        return invoice_date + datetime.timedelta(days=int(own_days))
    term = getattr(partner, "payment_term", None)
    if term is not None and partner is not None and term.company_id != partner.company_id:
        # شرط تابع لشركة أخرى (بيانات قديمة/خاطئة) لا يُستخدم.
        term = None
    if term is not None:
        return invoice_date + datetime.timedelta(days=term.days)
    # لا شرط محفوظ على الشريك: مهلة الشركة الافتراضية بالأيام (30 ما لم تُغيَّر).
    return invoice_date + datetime.timedelta(days=company_default_terms_days(getattr(partner, "company", None)))


def customer_discount_amount(customer, subtotal: Decimal) -> Decimal:
    """خصم العميل التلقائي من إجمالي قبل الضريبة: النسبة أولًا، وإلا الثابت.

    يُقاس بالمبلغ الثابت عند الإجمالي (لا يتجاوزه أبدًا).
    """
    subtotal = Decimal(str(subtotal or "0"))
    if subtotal <= 0 or customer is None:
        return Decimal("0")
    percent = customer.discount_percent or Decimal("0")
    if percent > 0:
        return (subtotal * percent / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    fixed = customer.discount_fixed or Decimal("0")
    return min(fixed, subtotal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _validate_payment_term_company(company, fields):
    term = fields.get("payment_term")
    if term is not None and term.company_id != company.pk:
        raise ValueError("شرط السداد تابع لشركة أخرى.")


def _opening_entry_date(company, opening_date):
    """تاريخ قيد الرصيد الافتتاحي: يُمرَّر صراحةً وإلا اليوم.

    الرصيد الافتتاحي كان يُرحَّل دائمًا بتاريخ اليوم (M-001)، فعميل قديم له
    رصيد منذ بداية السنة يظهر في الدفاتر بتاريخ فتح الملف: تقارير الأعمار
    والحركة تحمّل الرصيد على شهر خاطئ. الآن يُقبل تاريخ صريح (لا مستقبلي،
    وداخل فترة محاسبية مفتوحة) ويُستخدم تاريخًا لقيد الافتتاحي.
    """
    if opening_date in (None, ""):
        # سيارات ٦: رصيد افتتاحي غير صفري بلا تاريخ كان يقع بتاريخ اليوم
        # فيظهر رصيد منذ بداية السنة بتاريخ فتح الملف. الافتراضي أول
        # السنة المالية الحالية، وبلا سنة مالية يُطلب التاريخ صراحة.
        from core.models import FiscalYear

        fy = (
            FiscalYear.objects.filter(company=company, start_date__lte=clock_today(), end_date__gte=clock_today())
            .order_by("-start_date")
            .first()
        )
        if fy is None:
            raise ValueError("تاريخ الرصيد الافتتاحي إلزامي عند رصيد غير صفري — أدخل تاريخ نشأة الرصيد.")
        opening_date = fy.start_date
    if isinstance(opening_date, datetime.datetime):
        day = opening_date.date()
    elif isinstance(opening_date, datetime.date):
        day = opening_date
    elif isinstance(opening_date, str) and opening_date.strip():
        try:
            day = datetime.date.fromisoformat(opening_date.strip()[:10])
        except ValueError as exc:
            raise ValueError("تاريخ الرصيد الافتتاحي غير صحيح.") from exc
    else:
        raise ValueError("تاريخ الرصيد الافتتاحي غير صحيح.")
    if day > clock_today():
        raise ValueError("تاريخ الرصيد الافتتاحي لا يمكن أن يكون في المستقبل.")
    from accounting.services import period_open_for

    if not period_open_for(company, day):
        raise ValueError(f"تاريخ الرصيد الافتتاحي ({day}) خارج فترة محاسبية مفتوحة — اختر تاريخًا داخل فترة مفتوحة.")
    return day


def _explicit_opening_date(company, opening_date):
    """(التاريخ، صريح؟) — بند ٢٣: التمييز يُحفظ على الشريك.

    تاريخ القيد وحده لا يكفي: الافتراضي هو أول السنة المالية، فافتتاحي
    صريح بتاريخ ١ يناير كان يُقرأ افتراضيًا في تقرير الأعمار ويُستبدل
    بتاريخ إنشاء الملف فيسقط الرصيد من كل السنوات السابقة لإنشاء الملف.
    """
    explicit = opening_date not in (None, "")
    return _opening_entry_date(company, opening_date), explicit


@transaction.atomic
@audited(
    action="create",
    resource_type="customer",
    document=Customer,
    fields=CUSTOMER_AUDIT_FIELDS,
    log_document="result",
    label_field="name",
    details=opening_balance_created,
)
def create_customer_with_opening(*, company: Company, name, opening_balance=Decimal("0"), opening_date=None, **fields):
    """عميل + قيد افتتاحي: مدين العملاء (1100) / دائن رصيد افتتاحي (3100)."""
    from .models import Customer

    _validate_payment_term_company(company, fields)
    opening = Decimal(str(opening_balance or "0"))
    opening_day = explicit = None
    if opening != 0:
        opening_day, explicit = _explicit_opening_date(company, opening_date)
    customer = Customer.objects.create(
        company=company,
        name=name,
        opening_balance=opening_balance,
        opening_date=opening_day if explicit else None,
        **fields,
    )
    if opening != 0:
        # رصيد دائن (سالب: دفعة مقدمة/مستحق رد للعميل) يقلب الجانبين
        # بدل مبلغ سالب يرفضه post_journal.
        magnitude = abs(opening)
        lines = (
            [
                {"account": get_account(company, "1100"), "debit": magnitude, "credit": Decimal("0")},
                {"account": get_account(company, "3100"), "debit": Decimal("0"), "credit": magnitude},
            ]
            if opening > 0
            else [
                {"account": get_account(company, "3100"), "debit": magnitude, "credit": Decimal("0")},
                {"account": get_account(company, "1100"), "debit": Decimal("0"), "credit": magnitude},
            ]
        )
        post_journal(
            company=company,
            entry_date=opening_day,
            description=f"رصيد افتتاحي — عميل {name}",
            lines=lines,
            source_type="customer_opening",
            source_id=str(customer.pk),
        )
    return customer


@transaction.atomic
@audited(
    action="create",
    resource_type="supplier",
    document=Supplier,
    fields=SUPPLIER_AUDIT_FIELDS,
    log_document="result",
    label_field="name",
    details=opening_balance_created,
)
def create_supplier_with_opening(*, company: Company, name, opening_balance=Decimal("0"), opening_date=None, **fields):
    """مورّد + قيد افتتاحي: مدين رصيد افتتاحي (3100) / دائن الموردون (2000)."""
    from .models import Supplier

    _validate_payment_term_company(company, fields)
    opening = Decimal(str(opening_balance or "0"))
    opening_day = explicit = None
    if opening != 0:
        opening_day, explicit = _explicit_opening_date(company, opening_date)
    supplier = Supplier.objects.create(
        company=company,
        name=name,
        opening_balance=opening_balance,
        opening_date=opening_day if explicit else None,
        **fields,
    )
    if opening != 0:
        # رصيد مدين (سالب: دفعة مقدمة للمورّد) يقلب الجانبين.
        magnitude = abs(opening)
        lines = (
            [
                {"account": get_account(company, "3100"), "debit": magnitude, "credit": Decimal("0")},
                {"account": get_account(company, "2000"), "debit": Decimal("0"), "credit": magnitude},
            ]
            if opening > 0
            else [
                {"account": get_account(company, "2000"), "debit": magnitude, "credit": Decimal("0")},
                {"account": get_account(company, "3100"), "debit": Decimal("0"), "credit": magnitude},
            ]
        )
        post_journal(
            company=company,
            entry_date=opening_day,
            description=f"رصيد افتتاحي — مورّد {name}",
            lines=lines,
            source_type="supplier_opening",
            source_id=str(supplier.pk),
        )
    return supplier


# ------------------------------------------------- تعديل الرصيد الافتتاحي
# الرصيد الافتتاحي للقراءة فقط بعد الإنشاء (انظر serializers.py) — أي
# تعديل لاحق يمرّ من هنا فقط، بقيد فرق (دائن/مدين 1100 أو 2000 مقابل
# 3100) وسبب محفوظ في سجل التدقيق، فلا ينفصل دفتر الشريك عن الأستاذ
# العام أبدًا.
def _parse_new_opening_balance(value) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("الرصيد الافتتاحي الجديد مطلوب.")
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise ValueError("قيمة الرصيد الافتتاحي الجديد غير صحيحة.") from exc
    # Decimal يقبل NaN وInfinity — وكلاهما يفجّر الحساب لاحقًا بـ500.
    if not parsed.is_finite():
        raise ValueError("قيمة الرصيد الافتتاحي الجديد غير صحيحة.")
    return parsed


@transaction.atomic
def _adjust_opening_balance(*, partner, kind: str, new_opening_balance, reason, actor=None, entry_date=None):
    """قلب تعديل الرصيد الافتتاحي — مشترك بين العميل والمورّد.

    kind: "customer" (حساب 1100) أو "supplier" (حساب 2000).
    """
    from .models import Customer, Supplier

    model = Customer if kind == "customer" else Supplier
    resource_type = "customer" if kind == "customer" else "supplier"
    partner_label = "عميل" if kind == "customer" else "مورّد"
    gl_code = "1100" if kind == "customer" else "2000"
    locked = model.objects.select_for_update().get(pk=partner.pk)
    new_balance = _parse_new_opening_balance(new_opening_balance)
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب تعديل الرصيد الافتتاحي مطلوب — يُحفظ في سجل التدقيق.")
    old_balance = Decimal(str(locked.opening_balance or "0"))
    diff = (new_balance - old_balance).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if diff == 0:
        raise ValueError("الرصيد الافتتاحي الجديد يساوي الحالي — لا يوجد فرق لتعديله.")
    # نفس مسار الإنشاء: الحساب يُقرأ من الدليل (get_account) ولا يُنشأ
    # هنا بمسار مختلف — وإلا اختلف تصنيف الحساب بين المسارين.
    gl_account = get_account(locked.company, gl_code)
    opening_account = get_account(locked.company, "3100")
    magnitude = abs(diff)
    if kind == "customer":
        # زيادة الرصيد: مدين 1100 / دائن 3100 — نقصه: العكس.
        lines = (
            [
                {"account": gl_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_account, "debit": Decimal("0"), "credit": magnitude},
            ]
            if diff > 0
            else [
                {"account": opening_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": gl_account, "debit": Decimal("0"), "credit": magnitude},
            ]
        )
    else:
        # زيادة الرصيد: مدين 3100 / دائن 2000 — نقصه: العكس.
        lines = (
            [
                {"account": opening_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": gl_account, "debit": Decimal("0"), "credit": magnitude},
            ]
            if diff > 0
            else [
                {"account": gl_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_account, "debit": Decimal("0"), "credit": magnitude},
            ]
        )
    journal = post_journal(
        company=locked.company,
        entry_date=entry_date or clock_today(),
        description=f"تعديل رصيد افتتاحي — {partner_label} {locked.name}: {old_balance} ← {new_balance} — {reason}",
        lines=lines,
        source_type=f"{resource_type}_opening_adjustment",
        source_id=str(locked.pk),
        created_by=actor,
    )
    locked.opening_balance = new_balance
    locked.save(update_fields=["opening_balance"])
    log_action(
        user=actor,
        company=locked.company,
        action="update",
        resource_type=resource_type,
        object_id=locked.pk,
        label=locked.name,
        details={
            "old_opening_balance": str(old_balance),
            "new_opening_balance": str(new_balance),
            "difference": str(diff),
            "reason": reason,
            "journal": journal.number,
        },
    )
    return locked


@transaction.atomic
def adjust_customer_opening_balance(*, customer, new_opening_balance, reason, actor=None):
    """تعديل الرصيد الافتتاحي لعميل بقيد فرق على 1100 مقابل 3100."""
    return _adjust_opening_balance(
        partner=customer,
        kind="customer",
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
    )


@transaction.atomic
def adjust_supplier_opening_balance(*, supplier, new_opening_balance, reason, actor=None):
    """تعديل الرصيد الافتتاحي لمورّد بقيد فرق على 2000 مقابل 3100."""
    return _adjust_opening_balance(
        partner=supplier,
        kind="supplier",
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
    )


@transaction.atomic
def set_opening_balance(*, partner, kind: str, new_opening_balance, reason, entry_date=None, actor=None):
    """رصيد افتتاحي لشريك من مسار غير شاشة الشركاء (استيراد Excel) بتاريخ محدد.

    نفس مسار التعديل اليدوي بالحرف (`_adjust_opening_balance`): قيد فرق على
    1100/2000 مقابل 3100 مع سبب محفوظ في سجل التدقيق — فلا ينفصل دفتر
    الشريك عن الأستاذ العام لأن المبلغ جاء من ملف.
    """
    return _adjust_opening_balance(
        partner=partner,
        kind=kind,
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
        entry_date=entry_date,
    )


# ------------------------------------------------------------------ دمج الشركاء (ه١٤)

# حالات المستند التي تُعدّ «مفتوحة» عند الدمج: مسودة/بانتظار الاعتماد/معتمد
# ولم يُرحَّل. أي صف بها على الشريك الفرعي يمنع الدمج حتى لا تنتقل مستندات
# نصف مكتملة إلى شريك آخر بلا قرار من المحاسب.
_OPEN_STATUSES = {
    "DRAFT",
    "PENDING",
    "PENDING_APPROVAL",
    "SUBMITTED",
    "APPROVED",
    "IN_REVIEW",
    "UNDER_COLLECTION",
    "PENDING_CLEARANCE",
    "PARTIAL",
}


def partner_relations(partner_model=None) -> list:
    """جرد آلي لكل علاقة في البرنامج تشير إلى العميل/المورّد.

    لا قائمة مكتوبة بيد: تُقرأ من سجل تطبيقات Django، فأي موديل جديد يربط
    الشريك يدخل الجرد تلقائيًا — وإلا بقي الدمج ناقصًا بلا أن يلاحظ أحد.
    يعيد [(الموديل، اسم الحقل)].
    """
    from django.apps import apps as django_apps

    targets = {Customer, Supplier} if partner_model is None else {partner_model}
    relations = []
    for model in django_apps.get_models():
        if model._meta.abstract or model._meta.proxy:
            continue
        for field in model._meta.get_fields():
            if not getattr(field, "many_to_one", False) and not getattr(field, "one_to_one", False):
                continue
            if getattr(field, "remote_field", None) is None:
                continue
            if field.remote_field.model in targets:
                relations.append((model, field.name))
    return sorted(relations, key=lambda item: (item[0]._meta.label_lower, item[1]))


def partner_merge_inventory(partner) -> list:
    """عدد الصفوف على الشريك في كل علاقة، وتوزيع الحالات لو الموديل له حالة."""
    rows = []
    for model, field_name in partner_relations(type(partner)):
        queryset = model.objects.filter(**{field_name: partner})
        count = queryset.count()
        if not count:
            continue
        statuses = {}
        status_field = next(
            (f for f in model._meta.get_fields() if getattr(f, "name", "") == "status" and getattr(f, "choices", None)),
            None,
        )
        if status_field is not None:
            for row in queryset.values("status").order_by():
                key = row["status"]
                statuses[key] = statuses.get(key, 0) + 1
        rows.append(
            {
                "model": model._meta.label,
                "field": field_name,
                "count": count,
                "statuses": statuses,
                "open_count": sum(amount for status, amount in statuses.items() if status in _OPEN_STATUSES),
            }
        )
    return rows


def _partner_balance(partner) -> Decimal:
    from retail.services import customer_outstanding
    from purchasing.services import supplier_outstanding

    if isinstance(partner, Customer):
        return customer_outstanding(partner.company, partner)
    return supplier_outstanding(partner.company, partner)


def partner_merge_preview(source, target) -> dict:
    """معاينة دمج شريكين — قراءة فقط، بلا أي كتابة.

    تعيد: جرد العلاقات للطرفين، المستندات المفتوحة (عوائق)، والرصيد قبل
    وبعد. الدمج نفسه غير منفَّذ هنا؛ هذه الأرقام هي ما يُعرض على المحاسب
    قبل التنفيذ.
    """
    if type(source) is not type(target):
        raise ValueError("الدمج بين شريكين من نفس النوع فقط (عميل مع عميل أو مورّد مع مورّد).")
    if source.pk == target.pk:
        raise ValueError("لا دمج لشريك مع نفسه.")
    if source.company_id != target.company_id:
        raise ValueError("الشريكان في شركتين مختلفتين — لا دمج بينهما.")
    source_rows = partner_merge_inventory(source)
    target_rows = partner_merge_inventory(target)
    blockers = [
        {
            "model": row["model"],
            "field": row["field"],
            "open_count": row["open_count"],
            "statuses": row["statuses"],
        }
        for row in source_rows
        if row["open_count"] > 0
    ]
    # علاقة فردية (OneToOne) محجوزة على الهدف: النقل هيكسر القيد، والقرار
    # (أي الطرفين يفضل) مش قرار آلي — عائق بيتعرض على المحاسب.
    for model, field_name in partner_relations(type(source)):
        field = model._meta.get_field(field_name)
        if not field.one_to_one:
            continue
        if (
            model.objects.filter(**{field_name: source}).exists()
            and model.objects.filter(**{field_name: target}).exists()
        ):
            blockers.append(
                {
                    "model": model._meta.label,
                    "field": field_name,
                    "open_count": 0,
                    "statuses": {},
                    "reason": "one_to_one_taken",
                }
            )

    source_balance = _partner_balance(source)
    target_balance = _partner_balance(target)
    result = {
        "source": {"id": source.pk, "name": source.name, "balance": str(source_balance)},
        "target": {"id": target.pk, "name": target.name, "balance": str(target_balance)},
        "documents_to_move": sum(row["count"] for row in source_rows),
        "source_inventory": source_rows,
        "target_inventory": target_rows,
        "blockers": blockers,
        "can_merge": not blockers,
        "balance_after": str(source_balance + target_balance),
    }
    result["preview_token"] = partner_preview_token(result)
    return result


def partner_preview_token(preview: dict) -> str:
    """بصمة حالة الشريكين وقت المعاينة — التنفيذ بيرفض لو اختلفت.

    بتشمل الأعداد والحالات والرصيد والعوائق: أي مستند جديد أو مرحّل أو
    اتلغى بين المعاينة والتنفيذ بيغيّر البصمة، فالدمج بيتوقف بدل ما ينفّذ
    على صورة قديمة.
    """
    payload = {
        "source": preview["source"]["id"],
        "target": preview["target"]["id"],
        "balance_after": preview["balance_after"],
        "blockers": preview["blockers"],
        "documents": [
            [row["model"], row["field"], row["count"], sorted(row["statuses"].items())]
            for row in preview["source_inventory"]
        ],
        "target_documents": [
            [row["model"], row["field"], row["count"], sorted(row["statuses"].items())]
            for row in preview["target_inventory"]
        ],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _keep_single_primary_contact(partner) -> None:
    """جهة اتصال أساسية واحدة على الشريك الهدف بعد نقل جهات المصدر.

    النقل بيجيب جهات المصدر الأساسية معاها؛ القيد الفريد بيسمح بواحدة،
    فبنسيب أساسية الهدف ونخفّض الباقي (الجهات نفسها بتفضل موجودة).
    """
    side = {"customer": partner} if isinstance(partner, Customer) else {"supplier": partner}
    contacts = list(PartnerContact.objects.filter(**side).order_by("-is_primary", "id"))
    primaries = [contact for contact in contacts if contact.is_primary]
    if len(primaries) <= 1:
        return
    for contact in primaries[1:]:
        contact.is_primary = False
        contact.save(update_fields=["is_primary"])


def _post_merge_difference(*, company, partner, account, amount, side, created_by, entry_date):
    """قيد تصفية رصيد المصدر المتبقي بعد نقل مستنداته.

    الموجب للعميل = لسه مدين لنا (نقفل 1100 بالدائن)، وللمورّد = لسه له
    عندنا (نقفل 2000 بالمدين). الطرف الآخر على حساب فروق الدمج المربوط
    على الشركة.
    """
    from accounting.services import get_account, post_journal

    is_customer = side == PartnerMergeLog.Side.CUSTOMER
    partner_account = get_account(company, "1100" if is_customer else "2000")
    magnitude = abs(amount)
    partner_debit = Decimal("0")
    partner_credit = Decimal("0")
    if (is_customer and amount > 0) or (not is_customer and amount < 0):
        partner_credit = magnitude
    else:
        partner_debit = magnitude
    partner_line = {
        "account": partner_account,
        "debit": partner_debit,
        "credit": partner_credit,
        "description": f"تصفية رصيد {partner.name} بعد الدمج",
    }
    partner_line["customer" if is_customer else "supplier"] = partner.pk
    lines = [
        partner_line,
        {
            "account": account,
            "debit": magnitude - partner_debit,
            "credit": magnitude - partner_credit,
            "description": f"فرق رصيد دمج {partner.name}",
        },
    ]
    return post_journal(
        company=company,
        entry_date=entry_date,
        description=f"فرق رصيد دمج الشريك {partner.name}",
        lines=lines,
        source_type="partner_merge",
        source_id=str(partner.pk),
        created_by=created_by,
    )


def partner_merge_execute(*, source, target, preview_token, reason="", created_by=None, entry_date=None):
    """تنفيذ دمج شريكين بعد معاينة مطابقة (ه١٤).

    شروط صريحة: مفيش عوائق، والبصمة مطابقة لحالة الطرفين لحظة التنفيذ،
    وحساب فروق الدمج مربوط على الشركة. النقل بمستوى SQL (`update`) لكل
    علاقة، والمعرّفات بتتحفظ في السجل للعكس.
    """
    from django.db import transaction

    from audit.services import log_action
    from core.clock import today as clock_today

    if entry_date is None:
        entry_date = clock_today()
    preview = partner_merge_preview(source, target)
    if not preview["can_merge"]:
        raise ValueError("الدمج مرفوض: فيه مستندات مفتوحة أو علاقة فردية محجوزة — راجع عوائق المعاينة.")
    if not preview_token or preview_token != preview["preview_token"]:
        raise ValueError("المعاينة قديمة أو ناقصة: حالة الشريكين اتغيّرت — أعد المعاينة قبل التنفيذ.")
    company = source.company
    account = company.partner_merge_difference_account
    if account is None:
        raise ValueError(
            "حساب فروق دمج الشركاء غير مربوط في إعدادات الشركة (partner_merge_difference_account) — اربطه قبل التنفيذ."
        )
    side = PartnerMergeLog.Side.CUSTOMER if isinstance(source, Customer) else PartnerMergeLog.Side.SUPPLIER
    with transaction.atomic():
        source_locked = type(source).objects.select_for_update().get(pk=source.pk)
        target_locked = type(target).objects.select_for_update().get(pk=target.pk)
        locked_preview = partner_merge_preview(source_locked, target_locked)
        if locked_preview["preview_token"] != preview_token:
            raise ValueError("المعاينة قديمة أو ناقصة: حالة الشريكين اتغيّرت — أعد المعاينة قبل التنفيذ.")
        moved = []
        for model, field_name in partner_relations(type(source)):
            queryset = model.objects.filter(**{field_name: source_locked})
            ids = list(queryset.values_list("pk", flat=True))
            if not ids:
                continue
            queryset.update(**{field_name: target_locked})
            moved.append({"model": model._meta.label, "field": field_name, "count": len(ids), "ids": ids})
        _keep_single_primary_contact(target_locked)
        # الرصيد الافتتاحي صفة على الشريك لا مستند: بينتقل للهدف بالجمع
        # (العلاقة نفسها بتكمل عنده)، وإلا فضل رصيد المصدر معلّقًا بلا مستند
        # يحرّكه فيتحول لفرق أرباح/خسائر بالغلط.
        opening = source_locked.opening_balance or Decimal("0")
        if opening:
            target_locked.opening_balance = (target_locked.opening_balance or Decimal("0")) + opening
            target_locked.save(update_fields=["opening_balance"])
            source_locked.opening_balance = Decimal("0")
            source_locked.save(update_fields=["opening_balance"])
        balance_before = Decimal(str(preview["source"]["balance"]))
        residual = _partner_balance(source_locked)
        entry = None
        if residual != 0:
            entry = _post_merge_difference(
                company=company,
                partner=source_locked,
                account=account,
                amount=residual,
                side=side,
                created_by=created_by,
                entry_date=entry_date,
            )
        source_locked.is_active = False
        source_locked.merged_into = target_locked
        source_locked.merged_reason = (reason or "")[:255]
        source_locked.save(update_fields=["is_active", "merged_into", "merged_reason"])
        log = PartnerMergeLog.objects.create(
            company=company,
            side=side,
            source_id=source_locked.pk,
            source_name=source_locked.name,
            target_id=target_locked.pk,
            target_name=target_locked.name,
            reason=(reason or "")[:255],
            preview_token=preview_token,
            balance_before=balance_before,
            balance_after=residual,
            variance_amount=residual,
            opening_moved=opening,
            moved=moved,
            journal_entry=entry,
            created_by=created_by,
        )
        log_action(
            user=created_by,
            company=company,
            action="merge",
            resource_type="partner_merge",
            object_id=str(log.pk),
            label=f"{source_locked.name} → {target_locked.name}",
            details={
                "side": side,
                "source_id": source_locked.pk,
                "target_id": target_locked.pk,
                "documents": sum(row["count"] for row in moved),
                "variance": str(residual),
                "reason": reason or "",
            },
        )
    return log


def reverse_partner_merge(log, *, created_by=None, reason="", entry_date=None):
    """عكس دمج: يرجّع المعرّفات المنقولة، يفتح المصدر، ويعكس قيد الفرق."""
    from django.apps import apps as django_apps
    from django.db import transaction
    from django.utils import timezone

    from audit.services import log_action
    from core.clock import today as clock_today

    if log.reversed_at is not None:
        raise ValueError("الدمج ده اتعكس قبل كده.")
    if entry_date is None:
        entry_date = clock_today()
    model = Customer if log.side == PartnerMergeLog.Side.CUSTOMER else Supplier
    with transaction.atomic():
        source = model.objects.select_for_update().get(pk=log.source_id)
        target = model.objects.select_for_update().get(pk=log.target_id)
        for row in log.moved:
            related = django_apps.get_model(row["model"])
            related.objects.filter(pk__in=row["ids"]).update(**{row["field"]: source})
        if log.opening_moved:
            # الرصيد الافتتاحي اتنقل بالجمع وقت الدمج، فالعكس بيرجّعه.
            source.opening_balance = (source.opening_balance or Decimal("0")) + log.opening_moved
            source.save(update_fields=["opening_balance"])
            target.opening_balance = (target.opening_balance or Decimal("0")) - log.opening_moved
            target.save(update_fields=["opening_balance"])
        if log.journal_entry_id and log.company.partner_merge_difference_account_id:
            _post_merge_difference(
                company=log.company,
                partner=source,
                account=log.company.partner_merge_difference_account,
                amount=-Decimal(str(log.variance_amount)),
                side=log.side,
                created_by=created_by,
                entry_date=entry_date,
            )
        source.is_active = True
        source.merged_into = None
        source.merged_reason = ""
        source.save(update_fields=["is_active", "merged_into", "merged_reason"])
        log.reversed_at = timezone.now()
        log.reversed_by = created_by
        log.save(update_fields=["reversed_at", "reversed_by"])
        log_action(
            user=created_by,
            company=log.company,
            action="unmerge",
            resource_type="partner_merge",
            object_id=str(log.pk),
            label=f"عكس دمج {log.source_name} → {log.target_name}",
            details={"reason": reason or "", "documents": sum(row["count"] for row in log.moved)},
        )
    return log
