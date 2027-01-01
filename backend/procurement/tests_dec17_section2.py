"""تقرير ١٦ ديسمبر — القسم ٢، البند ٧: بوابة استلام الخدمة تجمع بنود
الفاتورة الحالية على بند الأمر نفسه.

أمر خدمة 10×100، استلام معتمد 5، فاتورة واحدة ببندين على بند الأمر نفسه
5+5: كان كل بند يُقارن وحده بـ5 مستلمة فيمرّان وتُرحَّل فاتورة 1,000
مقابل خدمة مستلمة 500.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import PurchaseServiceAcceptance
from procurement.services import accept_service_acceptance
from purchasing.models import PurchaseInvoice, PurchaseOrder
from purchasing.services import post_purchase_invoice
from retail.models import Product


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "services")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ServiceReceiptLineAggregationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="خدمة صيانة",
            sku="S2-7",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            is_service=True,
        )
        cls.today = datetime.date.today()
        cls.order = PurchaseOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            order_date=cls.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        cls.pol = cls.order.lines.create(product=cls.product, quantity=Decimal("10"), unit_cost=Decimal("100"))
        cls.acc = PurchaseServiceAcceptance.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            purchase_order=cls.order,
            acceptance_date=cls.today,
        )
        cls.acc.lines.create(purchase_order_line=cls.pol, quantity_accepted=Decimal("5"))
        accept_service_acceptance(cls.acc, user=cls.user)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.order.refresh_from_db()
        self.pol.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def test_two_lines_on_same_order_line_over_accepted_are_refused(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            invoice_date=self.today,
        )
        for _ in range(2):
            invoice.lines.create(
                product=self.product,
                purchase_order_line=self.pol,
                quantity=Decimal("5"),
                unit_cost=Decimal("100"),
                tax_rate=Decimal("0"),
            )
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(invoice, user=self.user)
        self.assertIn("المفوتر كاملًا", str(ctx.exception))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)

    def test_two_lines_within_accepted_are_posted(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            invoice_date=self.today,
        )
        for quantity in ("3", "2"):
            invoice.lines.create(
                product=self.product,
                purchase_order_line=self.pol,
                quantity=Decimal(quantity),
                unit_cost=Decimal("100"),
                tax_rate=Decimal("0"),
            )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
