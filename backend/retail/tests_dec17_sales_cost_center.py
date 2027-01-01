"""بند ٨٧ — مركز التكلفة على فاتورة البيع: إيراد + تكلفة = هامش.

قرار أحمد: بُعد مركز التكلفة على جنبَي قائمة الدخل في فاتورة البيع
(الإيراد 4xxx وتكلفة المبيعات 5xxx) لا المصروف وحده، والتقرير التحليلي
يطلّع الهامش لكل مركز. العرض بلا أثر في القيد مرفوض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import seed_default_chart
from cost_centers.models import CostCenter
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from reports.services import analytical_expenses
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from retail.services import post_sales_invoice


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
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


class SalesInvoiceCostCenterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.center = CostCenter.objects.create(company=self.company, code="CC1", name="فرع أ", is_active=True)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="CC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="cc-1",
        )

    def _invoice(self, cost_center=True):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-CC-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            cost_center=self.center if cost_center else None,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("4"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_revenue_and_cogs_lines_carry_the_cost_center(self):
        invoice = self._invoice()
        entry = invoice.journal_entry
        revenue_lines = JournalLine.objects.filter(entry=entry, account__code__startswith="4")
        cogs_lines = JournalLine.objects.filter(entry=entry, account__code__startswith="5")
        self.assertTrue(revenue_lines.exists())
        self.assertTrue(cogs_lines.exists())
        self.assertTrue(all(line.cost_center_id == self.center.pk for line in revenue_lines))
        self.assertTrue(all(line.cost_center_id == self.center.pk for line in cogs_lines))

    def test_report_shows_margin_per_cost_center(self):
        self._invoice()
        today = datetime.date.today()
        payload = analytical_expenses(self.company, today, today)
        row = next(c for c in payload["centers"] if c["id"] == self.center.pk)
        # إيراد 400 وتكلفة 200 = هامش 200
        self.assertEqual(Decimal(row["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(row["cost"]), Decimal("200.00"))
        self.assertEqual(Decimal(row["margin"]), Decimal("200.00"))

    def test_invoice_without_center_leaves_lines_without_center(self):
        invoice = self._invoice(cost_center=False)
        self.assertFalse(JournalLine.objects.filter(entry=invoice.journal_entry, cost_center__isnull=False).exists())

    def test_cost_center_field_is_accepted_from_api(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                "cost_center": self.center.pk,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=resp.data["id"]).cost_center_id, self.center.pk)
