"""تقارير المشتريات والعكس: العكس حركة في فترته لا محو للماضي (١ يناير).

فاتورة شراء يناير ١٠٬٠٠٠ عُكست في مارس: تقرير يناير يبقى ١٠٬٠٠٠، وتقرير مارس
يظهر فيه ‎-١٠٬٠٠٠ (مجموع الفترتين صفر) — نفس قاعدة تقارير البيع والضريبة.
وحصر الفواتير في POSTED كان يمحو الفاتورة من الشهرين معًا. وكذلك السعر
المرجعي في تباين الأسعار: فاتورة كانت سارية يوم أمر الشراء تبقى مرجعًا ولو
عُكست بعد ذلك.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from reports.services import (
    purchase_by_product,
    purchase_by_supplier,
    purchase_price_variance,
    top_suppliers,
)
from retail.models import Product

JANUARY = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
MARCH = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))
FEBRUARY = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class PurchaseReportsAsOfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2027)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد تقرير", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تقرير",
            sku="PR-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-ASOF-1",
            invoice_date=datetime.date(2027, 1, 15),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # العكس في مارس — تاريخ في الماضي بالنسبة لـTEST_TODAY.
        reverse_purchase_invoice(
            PurchaseInvoice.objects.get(pk=invoice.pk),
            user=self.user,
            entry_date=datetime.date(2027, 3, 15),
        )

    def test_supplier_report_keeps_original_period_and_flips_in_reversal_period(self):
        january = purchase_by_supplier(self.company, *JANUARY)
        march = purchase_by_supplier(self.company, *MARCH)
        self.assertEqual(Decimal(str(january["grand_total"])), Decimal("10000.00"), "يناير يبقى ١٠٬٠٠٠")
        self.assertEqual(Decimal(str(march["grand_total"])), Decimal("-10000.00"), "مارس يحمل العكس سالبًا")

    def test_top_suppliers_follows_the_same_rule(self):
        january = top_suppliers(self.company, *JANUARY)
        march = top_suppliers(self.company, *MARCH)
        self.assertEqual(Decimal(str(january["grand_total"])), Decimal("10000.00"))
        self.assertEqual(Decimal(str(march["grand_total"])), Decimal("-10000.00"))

    def test_product_report_keeps_original_period_and_flips_in_reversal_period(self):
        january = purchase_by_product(self.company, *JANUARY)
        march = purchase_by_product(self.company, *MARCH)
        self.assertEqual(Decimal(str(january["grand_total"])), Decimal("10000.00"), "يناير يبقى ١٠٬٠٠٠")
        self.assertEqual(Decimal(str(january["rows"][0]["quantity"])), Decimal("100"))
        self.assertEqual(Decimal(str(march["grand_total"])), Decimal("-10000.00"), "مارس يحمل العكس سالبًا")
        self.assertEqual(Decimal(str(march["rows"][0]["quantity"])), Decimal("-100"))

    def test_price_variance_keeps_a_reference_price_that_was_live_on_the_order_date(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-ASOF-1",
            order_date=datetime.date(2027, 2, 10),
            status=PurchaseOrder.Status.APPROVED,
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("120"),
            tax_rate=Decimal("0"),
        )
        data = purchase_price_variance(self.company, *FEBRUARY)
        self.assertEqual(data["count"], 1, f"بند الأمر يظل في التقرير — الفعلي {data['count']}")
        row = data["rows"][0]
        self.assertEqual(Decimal(str(row["old_price"])), Decimal("100.00"), "المرجع سعر يناير الساري يوم الأمر")
        self.assertEqual(row["variance_percent"], "20.00")
