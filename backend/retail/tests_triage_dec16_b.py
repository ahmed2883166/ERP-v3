"""فرز ١٦ ديسمبر — دفعة ب: خصم المستند الكبير وتدقيق تصدير الموظفين.

اختبارات إثبات: تفشل قبل الإصلاح وتنجح بعده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product
from retail.tests import make_company


class Base(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()


class DocumentDiscountApprovalTests(Base):
    """بند ٢/١٠ — خصم المستند الكبير يتجاوز صلاحية الاعتماد التي تحرس خصم البند."""

    def setUp(self):
        super().setUp()
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from partners.services import create_customer_with_opening
        from retail.models import Stock
        from rest_framework.test import APIClient

        roles = seed_default_roles(self.company)
        self.sales_user = User.objects.create_user(
            username="sales_triage",
            password="pass1234",
            role=User.Role.SALES,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.sales_user, roles["sales"], self.company, self.branch)
        self.client = APIClient()
        self.customer = create_customer_with_opening(company=self.company, name="عميل خصم", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف خصم",
            sku="DISC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        self.today = str(datetime.date.today())

    def _post(self, **extra):
        self.client.force_authenticate(user=self.sales_user)
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        body.update(extra)
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_large_document_discount_needs_approval_like_line_discount(self):
        # خصم بند ٩٠ من ١٠٠ مرفوض لمن لا يملك retail:approve (السلوك الصحيح القائم).
        line_resp = self._post(
            lines=[{"product": self.product.pk, "quantity": "1", "price": "100", "discount_amount": "90"}]
        )
        self.assertEqual(line_resp.status_code, 400, line_resp.content)
        # ونفس الخصم على مستوى المستند لازم يرفض بنفس السبب، لا يمر بصمت.
        doc_resp = self._post(discount_total="90")
        self.assertEqual(doc_resp.status_code, 400, doc_resp.content)


class EmployeeExportAuditTests(Base):
    """بند ٤/٩ — تصدير الموظفين (فيه الرواتب) بلا سجل تدقيق."""

    def test_employee_export_writes_an_audit_event(self):
        from audit.models import AuditLog
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        before = AuditLog.objects.filter(company=self.company).count()
        resp = client.get("/api/hr/employees/export/")
        self.assertEqual(resp.status_code, 200, getattr(resp, "content", b"")[:300])
        after = AuditLog.objects.filter(company=self.company).count()
        self.assertGreater(after, before, "تصدير الموظفين لم يكتب أي حدث تدقيق")
