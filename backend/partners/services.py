"""خدمة الشركاء: إنشاء عميل/مورّد مع ترحيل رصيده الافتتاحي إن وُجد."""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounting.services import get_account, post_journal
from core.models import Company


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
