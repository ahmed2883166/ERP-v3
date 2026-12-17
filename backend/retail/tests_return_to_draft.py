"""إرجاع فاتورة مبيعات معتمدة إلى مسودة — مسار نجاة قبل إقفال السنة (2026-12-13).

فاتورة معتمدة منتجها بلا رصيد مخزون: الترحيل يُرفض لنقص المخزون،
والحذف للمسودة فقط، والرفض للمعلَّقة فقط، والعكس للمرحّلة فقط — فتبقى
عالقة ولا يمكن حذفها، وبقاء أي فاتورة غير مرحّلة يمنع إقفال السنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import pre_close_check
from accounting.services import seed_default_chart
from core.models import FiscalYear, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.models import CompanyModule, Module
from modules.services import activate_core_modules
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice
from retail.services import approve_sales_invoice, submit_sales_invoice


class ReturnApprovedInvoiceToDraftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = create_company_with_setup(
            name="شركة مبيعات", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        seed_default_chart(company)
        activate_core_modules(company)
        CompanyModule.objects.update_or_create(
            company=company, module=Module.objects.get(code="retail"), defaults={"is_active": True}
        )
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="sales-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(cls.user, roles["admin"], company, branch)
        create_fiscal_year(company, 2026)
        cls.company = company
        cls.branch = branch
        cls.customer = Customer.objects.create(company=company, name="عميل")
        cls.product = Product.objects.create(company=company, name="صنف", sku="P1", sale_price=Decimal("100"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()
        self.user.refresh_from_db()

    def _invoice(self, submit=True):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-T1",
            invoice_date=datetime.date(2026, 2, 1),
            created_by=self.user,
        )
        invoice.lines.create(product=self.product, quantity=Decimal("1"), unit_price=Decimal("100"))
        if submit:
            submit_sales_invoice(invoice, user=self.user)
            approve_sales_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _blockers(self):
        fy = FiscalYear.objects.get(company=self.company, name="2026")
        return [b.get("kind") for b in pre_close_check(self.company, fy)]

    def test_return_to_draft_then_delete_clears_closing_blocker(self):
        invoice = self._invoice()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)
        # الحذف مرفوض وهي معتمدة — هذا هو الطريق المسدود.
        self.assertEqual(self.client.delete(f"/api/retail/invoices/{invoice.pk}/").status_code, 400)
        self.assertIn("sales_invoices", self._blockers())

        resp = self.client.post(
            f"/api/retail/invoices/{invoice.pk}/return-to-draft/", {"reason": "الصنف غير متوفر"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        # الآن الحذف مسموح، وبعده يخرج المانع من الإقفال.
        self.assertEqual(self.client.delete(f"/api/retail/invoices/{invoice.pk}/").status_code, 204)
        self.assertNotIn("sales_invoices", self._blockers())

    def test_reason_is_required(self):
        invoice = self._invoice()
        resp = self.client.post(f"/api/retail/invoices/{invoice.pk}/return-to-draft/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)

    def test_only_approved_invoice_can_be_returned(self):
        pending = self._invoice(submit=False)
        submit_sales_invoice(pending, user=self.user)
        pending.refresh_from_db()
        self.assertEqual(pending.status, SalesInvoice.Status.PENDING_APPROVAL)
        resp = self.client.post(f"/api/retail/invoices/{pending.pk}/return-to-draft/", {"reason": "خطأ"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
