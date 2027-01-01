"""دفعة 10 — A5: عكس فاتورة شراء عليها مستند تكاليف إضافية مرحّل.

مستند التكاليف الإضافية يرفع تكلفة المخزون ويسجّل دائنًا للمورّد
(2000). عكس الفاتورة وحدها كان يترك التكلفة الإضافية ودائن 2000
قائمين بلا مخزون يقابلهما، ودفتر المخزون منفصلًا عن 1200.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import LandedCostDocument
from procurement.services import post_landed_cost, reverse_landed_cost
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from retail.models import Product


def make_company():
    company = create_company_with_setup(name="شركة عكس فاتورة بتكاليف إضافية")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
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


class ReverseInvoiceWithLandedCostTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.freight = create_supplier_with_opening(company=cls.company, name="شركة شحن", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A5-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.freight.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _posted_invoice(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-A5-1",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _landed_cost(self, invoice):
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.freight,
            purchase_invoice=invoice,
            document_date=self.today,
            total_amount=Decimal("200"),
        )
        doc.cost_lines.create(kind="FREIGHT", description="شحن", amount=Decimal("200"))
        return post_landed_cost(doc, user=self.user)

    def test_reversal_refused_while_landed_cost_posted(self):
        invoice = self._posted_invoice()
        self._landed_cost(invoice)
        self.assertEqual(self._gl("2000"), Decimal("-1200"))
        self.assertEqual(self._gl("1200"), Decimal("1200"))
        with self.assertRaises(ValueError) as ctx:
            reverse_purchase_invoice(invoice, user=self.user)
        self.assertIn("تكاليف إضافية", str(ctx.exception))
        # لا أثر: الفاتورة والتكلفة الإضافية ودائن الموردين كما هي.
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(self._gl("2000"), Decimal("-1200"))
        self.assertEqual(self._gl("1200"), Decimal("1200"))

    def test_reversal_after_landed_cost_reversed(self):
        invoice = self._posted_invoice()
        doc = self._landed_cost(invoice)
        reverse_landed_cost(doc, user=self.user)
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        # 2000 و1200 صفر: لا دائن شحن ولا مخزون متبقٍّ.
        self.assertEqual(self._gl("2000"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("0"))
