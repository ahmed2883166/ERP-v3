"""اختبارات إصلاح الرصيد الافتتاحي للمورّد + تاريخ استحقاق فاتورة الشراء."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules, activate_activity
from partners.models import PaymentTerm
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.services import (
    create_supplier_payment,
    supplier_outstanding,
)
from retail.models import Product
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")  # المشتريات ضمن نشاط التجزئة
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class SupplierOpeningTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        # تمويل الصندوق حتى تقبل الدفعات.
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=datetime.date.today(),
            description="تمويل",
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def test_outstanding_includes_opening_balance(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("5000"))
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("5000"))

    def test_payment_against_opening_balance_allowed(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("5000"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal("2000"),
            user=self.user,
        )
        self.assertEqual(payment.amount, Decimal("2000"))
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("3000"))

    def test_payment_over_opening_balance_becomes_advance(self):
        """دفعة أكبر من المستحق لم تُعد مرفوضة — الفائض سلفة عند المورّد.

        تغيير قاعدة (30/12/2026): كان الحارس يرفض أي دفعة أكبر من المستحق
        («المبلغ يتجاوز المستحق للمورّد»)، وكان ذلك يرفض دفعة صحيحة على
        مورّد عليه رصيد افتتاحي + فاتورة. القاعدة الآن: التخصيص على
        الفواتير والافتتاحي، والفائض يُسجَّل سلفة (مدين 1190 / دائن 2000)
        بدل الرفض — رفضه كان يجبر المستخدم على مستند سلفة منفصل لأجل مبلغ
        صغير. حارس رصيد الخزينة السالب باقٍ كما هو.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("5000"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal("5001"),
            user=self.user,
        )
        self.assertEqual(payment.status, "POSTED")
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("0"))
        # دفعة بلا تخصيص فواتير تبقى «على حساب المورّد» كما كانت: الجنيه
        # الزائد رصيد دائن للمورّد لا مستند سلفة. السلفة تُسجَّل حين تُخصَّص
        # فواتير ويبقى فائض بعد الافتتاحي والتكاليف الإضافية.
        self.assertIsNone(supplier.supplier_advances.first())

    def test_purchase_invoice_due_date_from_supplier_term(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 60", days=60)
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", payment_term=term)
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        expected = datetime.date.today() + datetime.timedelta(days=60)
        self.assertEqual(resp.data["due_date"], str(expected))
