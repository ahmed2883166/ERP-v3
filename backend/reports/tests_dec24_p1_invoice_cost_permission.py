"""ربحية الفاتورة: التكلفة والهامش خلف صلاحية retail:view_cost.

قرار ٢٤/١٢: من لا يحمل الصلاحية يرى التقرير بالإيراد والضريبة فقط —
يعمل ولا يُرفض بـ403، ولا تُصفَّر التكلفة (الصفر يعني «بلا تكلفة»، وهو
رقم كاذب)، ويُحذف عمود التكلفة من ملف التصدير كذلك.
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import User
from partners.services import create_customer_with_opening
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from purchasing.tests import make_company
from reports.services import sales_by_invoice
from retail.models import Product, SalesInvoice, SalesInvoiceLine


class InvoiceCostPermissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()
        self.customer = create_customer_with_opening(company=self.company, name="عميل صلاحية", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف صلاحية",
            sku="P1-PERM",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="P1-PERM-1",
            invoice_date=self.today,
            status=SalesInvoice.Status.POSTED,
            currency=self.company.currency,
            exchange_rate=Decimal("1"),
            subtotal=Decimal("200"),
            tax_total=Decimal("28"),
            total=Decimal("228"),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("14"),
            cogs_amount=Decimal("100"),
        )
        self.url = reverse("sales-by-invoice")

    def _limited_client(self):
        """مستخدم بدور فيه reports:view وretail:view بلا retail:view_cost."""
        user = User.objects.create_user(
            username="p1-no-cost", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        role = Role.objects.create(company=self.company, code="p1-no-cost", name_ar="بلا تكلفة")
        for module_code in ("reports", "retail"):
            permission = Permission.objects.filter(module__code=module_code, action="view").first()
            if permission is not None:
                RolePermission.objects.create(role=role, permission=permission)
        assign_role(user, role, self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_with_cost_permission_shows_cost_and_margin(self):
        response = self.client_helper(self.user)
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        row = payload["rows"][0]
        self.assertEqual(Decimal(str(row["cogs"])), Decimal("100"))
        self.assertEqual(Decimal(str(row["gross_profit"])), Decimal("100"))
        self.assertEqual(Decimal(str(row["gross_margin_pct"])), Decimal("50"))
        self.assertEqual(Decimal(str(payload["total_gross_profit"])), Decimal("100"))
        exported = self.client_helper(self.user, export="csv")
        self.assertIn("التكلفة", exported.content.decode("utf-8-sig"))

    def test_without_cost_permission_serves_revenue_only(self):
        client = self._limited_client()
        response = client.get(self.url, {"date_from": str(self.today), "date_to": str(self.today)})
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        row = payload["rows"][0]
        self.assertIsNone(row["cogs"])
        self.assertIsNone(row["gross_profit"])
        self.assertIsNone(row["gross_margin_pct"])
        self.assertIsNone(payload["total_cogs"])
        self.assertIsNone(payload["total_gross_profit"])
        # الإيراد والضريبة يظهران — التقرير يعمل ولا يُرفض.
        self.assertEqual(Decimal(str(row["net_sales"])), Decimal("200"))
        self.assertEqual(Decimal(str(payload["total_net_sales"])), Decimal("200"))
        # وملف التصدير لا يحمل عمود تكلفة فارغًا.
        exported = client.get(self.url, {"date_from": str(self.today), "date_to": str(self.today), "export": "csv"})
        self.assertEqual(exported.status_code, 200)
        body = exported.content.decode("utf-8-sig")
        self.assertIn("صافي قبل الضريبة", body)
        self.assertNotIn("التكلفة", body)
        self.assertNotIn("هامش الربح", body)

    def test_service_flag_alone_hides_cost(self):
        report = sales_by_invoice(self.company, self.today, self.today, with_cost=False)
        self.assertFalse(report["with_cost"])
        self.assertIsNone(report["rows"][0]["cogs"])
        self.assertIsNone(report["total_gross_profit"])
        with_cost = sales_by_invoice(self.company, self.today, self.today)
        self.assertTrue(with_cost["with_cost"])
        self.assertEqual(Decimal(with_cost["total_gross_profit"]), Decimal("100"))

    def client_helper(self, user, **params):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(self.url, {"date_from": str(self.today), "date_to": str(self.today), **params})
