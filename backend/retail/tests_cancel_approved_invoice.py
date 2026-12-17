"""إلغاء فاتورة مبيعات معتمدة لم تُرحَّل — يخرجها من موانع إقفال السنة (2026-12-13)."""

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


class CancelApprovedInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = create_company_with_setup(
            name="شركة إلغاء فواتير", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        seed_default_chart(company)
        activate_core_modules(company)
        CompanyModule.objects.update_or_create(
            company=company, module=Module.objects.get(code="retail"), defaults={"is_active": True}
        )
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="cancel-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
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

    def _approved_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-C1",
            invoice_date=datetime.date(2026, 2, 1),
            created_by=self.user,
        )
        invoice.lines.create(product=self.product, quantity=Decimal("1"), unit_price=Decimal("100"))
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _blockers(self):
        fy = FiscalYear.objects.get(company=self.company, name="2026")
        return [b.get("kind") for b in pre_close_check(self.company, fy)]

    def test_cancel_removes_closing_blocker(self):
        invoice = self._approved_invoice()
        self.assertIn("sales_invoices", self._blockers())
        resp = self.client.post(
            f"/api/retail/invoices/{invoice.pk}/cancel/", {"reason": "الصنف غير متوفر"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CANCELLED")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.CANCELLED)
        self.assertIn("الصنف غير متوفر", invoice.rejection_reason)
        self.assertNotIn("sales_invoices", self._blockers())

    def test_reason_is_required(self):
        invoice = self._approved_invoice()
        resp = self.client.post(f"/api/retail/invoices/{invoice.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)

    def test_draft_invoice_cannot_be_cancelled_this_way(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-C2",
            invoice_date=datetime.date(2026, 2, 2),
            created_by=self.user,
        )
        invoice.lines.create(product=self.product, quantity=Decimal("1"), unit_price=Decimal("100"))
        resp = self.client.post(f"/api/retail/invoices/{invoice.pk}/cancel/", {"reason": "x"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
