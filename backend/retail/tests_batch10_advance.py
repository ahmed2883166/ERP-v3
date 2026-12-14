"""دفعة 10 — محتمل: اعتراف بإيراد دفعة مقدمة بلا فاتورة مستند إليها.

بلا ربط، يُعترف بإيراد بلا بيع يقابله فيتضاعف الإيراد عند إصدار
الفاتورة. الاعتراف مرتبط بفاتورة: تُفحص شركتها وعميلها، ولا يزيد
المبلغ على إجماليها. وبلا فاتورة: صلاحية أعلى (allow_unlinked).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import CustomerAdvance, Product, SalesInvoice
from retail.services import recognize_customer_advance
from accounting.services import get_account
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة اعتراف الدفعة المقدمة")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class AdvanceRecognitionInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="ADV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self.today = datetime.date.today()
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-ADV-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        self.invoice.lines.create(
            product=self.product, quantity=Decimal("2"), unit_price=Decimal("150"), tax_rate=Decimal("0")
        )
        self.invoice.subtotal = Decimal("300")
        self.invoice.total = Decimal("300")
        self.invoice.save(update_fields=["subtotal", "total"])
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.advance = CustomerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            customer=self.customer,
            number="CA-ADV-1",
            advance_date=self.today,
            amount=Decimal("500"),
        )

    def test_recognition_above_invoice_total_refused(self):
        with self.assertRaises(ValueError) as ctx:
            recognize_customer_advance(
                self.advance, amount=Decimal("400"), sales_invoice=self.invoice, created_by=self.user
            )
        self.assertIn("أكبر من إجمالي الفاتورة", str(ctx.exception))

    def test_recognition_within_invoice_total_posts(self):
        recognition = recognize_customer_advance(
            self.advance, amount=Decimal("300"), sales_invoice=self.invoice, created_by=self.user
        )
        self.assertEqual(recognition.sales_invoice_id, self.invoice.pk)

    def test_unlinked_requires_higher_permission(self):
        with self.assertRaises(ValueError) as ctx:
            recognize_customer_advance(
                self.advance, amount=Decimal("100"), created_by=self.user, allow_unlinked=False
            )
        self.assertIn("فاتورة", str(ctx.exception))
        # المسار القديم شغال لما الصلاحية تسمح.
        recognition = recognize_customer_advance(
            self.advance, amount=Decimal("100"), created_by=self.user, allow_unlinked=True
        )
        self.assertIsNone(recognition.sales_invoice_id)
