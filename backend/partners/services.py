"""خدمة الشركاء: إنشاء عميل/مورّد مع ترحيل رصيده الافتتاحي إن وُجد."""
import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounting.services import get_account, post_journal
from core.models import Company

# شروط السداد الافتراضية لأي شركة جديدة: نقدي + آجل 7/15/30/60 يومًا.
DEFAULT_PAYMENT_TERMS = [
    ("نقدي", 0, True),
    ("آجل 7 أيام", 7, False),
    ("آجل 15 يومًا", 15, False),
    ("آجل 30 يومًا", 30, False),
    ("آجل 60 يومًا", 60, False),
]


def ensure_default_payment_terms(company: Company):
    """إنشاء شروط السداد الافتراضية للشركة إن لم توجد (آمن عند التكرار)."""
    from .models import PaymentTerm

    existing = PaymentTerm.objects.filter(company=company)
    if existing.exists():
        return list(existing)
    created = []
    for name, days, is_default in DEFAULT_PAYMENT_TERMS:
        created.append(PaymentTerm.objects.create(
            company=company, name=name, days=days, is_default=is_default))
    return created


def default_payment_term(company: Company):
    """شرط السداد الافتراضي للشركة (ينشئ الافتراضيات عند الحاجة)."""
    from .models import PaymentTerm

    term = PaymentTerm.objects.filter(
        company=company, is_default=True).first()
    if term is None:
        ensure_default_payment_terms(company)
        term = PaymentTerm.objects.filter(
            company=company, is_default=True).first()
    return term


def due_date_for(partner, invoice_date):
    """تاريخ استحقاق فاتورة: تاريخها + أيام شرط سداد الشريك.

    الشريك بلا شرط محفوظ يأخذ الافتراضي؛ وإن لم يوجد افتراضي فاليوم نفسه.
    """
    if invoice_date is None:
        invoice_date = timezone.now().date()
    term = getattr(partner, "payment_term", None)
    if term is None and partner is not None:
        term = default_payment_term(partner.company)
    days = term.days if term is not None else 0
    return invoice_date + datetime.timedelta(days=days)


def customer_discount_amount(customer, subtotal: Decimal) -> Decimal:
    """خصم العميل التلقائي من إجمالي قبل الضريبة: النسبة أولًا، وإلا الثابت.

    يُقاس بالمبلغ الثابت عند الإجمالي (لا يتجاوزه أبدًا).
    """
    subtotal = Decimal(str(subtotal or "0"))
    if subtotal <= 0 or customer is None:
        return Decimal("0")
    percent = customer.discount_percent or Decimal("0")
    if percent > 0:
        return (subtotal * percent / Decimal("100")).quantize(Decimal("0.01"))
    fixed = customer.discount_fixed or Decimal("0")
    return min(fixed, subtotal).quantize(Decimal("0.01"))



@transaction.atomic
def create_customer_with_opening(*, company: Company, name, opening_balance=Decimal("0"),
                                 **fields):
    """عميل + قيد افتتاحي: مدين العملاء (1100) / دائن رصيد افتتاحي (3100)."""
    from .models import Customer

    customer = Customer.objects.create(
        company=company, name=name, opening_balance=opening_balance, **fields
    )
    if opening_balance and Decimal(str(opening_balance)) != 0:
        post_journal(
            company=company,
            entry_date=timezone.now().date(),
            description=f"رصيد افتتاحي — عميل {name}",
            lines=[
                {"account": get_account(company, "1100"), "debit": opening_balance, "credit": Decimal("0")},
                {"account": get_account(company, "3100"), "debit": Decimal("0"), "credit": opening_balance},
            ],
            source_type="customer_opening",
            source_id=str(customer.pk),
        )
    return customer


@transaction.atomic
def create_supplier_with_opening(*, company: Company, name, opening_balance=Decimal("0"),
                                 **fields):
    """مورّد + قيد افتتاحي: مدين رصيد افتتاحي (3100) / دائن الموردون (2000)."""
    from .models import Supplier

    supplier = Supplier.objects.create(
        company=company, name=name, opening_balance=opening_balance, **fields
    )
    if opening_balance and Decimal(str(opening_balance)) != 0:
        post_journal(
            company=company,
            entry_date=timezone.now().date(),
            description=f"رصيد افتتاحي — مورّد {name}",
            lines=[
                {"account": get_account(company, "3100"), "debit": opening_balance, "credit": Decimal("0")},
                {"account": get_account(company, "2000"), "debit": Decimal("0"), "credit": opening_balance},
            ],
            source_type="supplier_opening",
            source_id=str(supplier.pk),
        )
    return supplier
