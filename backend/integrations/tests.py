"""اختبارات جاهزية الربط — الأهم: غياب الربط لا يعطّل أي عمل."""

import base64
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import AttendanceRecord, Employee
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, Stock
from treasury.models import TreasuryAccount

from .models import EInvoiceRecord, IntegrationSettings, RawPunch, ZakatReturn
from .services import compute_zakat, payload_preview


def make_company(country="EG", currency="EGP"):
    company = create_company_with_setup(
        name=unique_company_name(), country=country, currency_code=currency, tax_number="123456789"
    )
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="secret123", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    approver = User.objects.create_user(
        username="approver", password="secret123", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(approver, roles["accountant"], company, branch)
    return company, branch, user, approver


class EInvoiceReadinessTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.customer.tax_number = "987654321"
        self.customer.save(update_fields=["tax_number"])
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        self.today = str(datetime.date.today())

    def _invoice(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "100", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_invoice_posts_normally_with_integration_disabled(self):
        invoice_id = self._invoice()
        self.assertFalse(IntegrationSettings.objects.filter(company=self.company, enabled=True).exists())
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=invoice_id).status, SalesInvoice.Status.POSTED)

    def test_payload_preview_both_authorities_while_disabled(self):
        invoice = SalesInvoice.objects.get(pk=self._invoice())
        record, eta = payload_preview(invoice, authority="eta")
        self.assertIn('"documentType": "I"', eta)
        self.assertEqual(record.seller_tax_number, "123456789")
        self.assertEqual(record.buyer_tax_number, "987654321")
        self.assertTrue(record.qr_payload)
        record, zatca = payload_preview(invoice, authority="zatca")
        self.assertIn("<cbc:InvoiceTypeCode", zatca)
        self.assertIn(str(record.uuid), zatca)
        # QR TLV: أول وسم = 1 (اسم البائع).
        self.assertEqual(base64.b64decode(record.qr_payload)[0], 1)
        self.assertEqual(record.status, EInvoiceRecord.Status.NOT_SUBMITTED)

    def test_queue_refused_when_disabled_and_secrets_never_returned(self):
        invoice_id = self._invoice()
        resp = self.client.post(
            "/api/integrations/einvoice-records/queue/", {"sales_invoice": invoice_id}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.patch(
            "/api/integrations/settings/",
            {"authority": "eta", "enabled": True, "client_id": "cid", "client_secret": "topsecret"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn("client_secret", resp.data)
        self.assertTrue(resp.data["has_client_secret"])
        resp = self.client.get("/api/integrations/settings/")
        self.assertNotIn("topsecret", str(resp.data))
        # بعد التفعيل + الاعتماد: تدخل صندوق الصادر، والمحاولة تفشل
        # بخطأ صريح (لا شهادة توقيع) مع إعادة محاولة مجدولة.
        # الإرسال للمعتمدة/المرحّلة فقط (fixes23 G21).
        SalesInvoice.objects.filter(pk=invoice_id).update(status=SalesInvoice.Status.POSTED)
        resp = self.client.post(
            "/api/integrations/einvoice-records/queue/", {"sales_invoice": invoice_id}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        submission_id = resp.data["id"]
        resp = self.client.post(f"/api/integrations/einvoice-submissions/{submission_id}/process/", {}, format="json")
        self.assertEqual(resp.data["status"], "failed")
        self.assertEqual(resp.data["attempts"], 1)
        self.assertIsNotNone(resp.data["next_retry_at"])


class ZakatTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        # اعتماد إقرار الزكاة فعل على مستوى الشركة: الحارس على approve يشترط
        # core:branch_all (assert_company_wide_admin) لأن الإقرار التزام على
        # الشركة كلها لا على فرع. المحاسب الافتراضي لا يملكها، فتُمنح لدوره
        # في شركة هذا الاختبار وحده. السداد يبقى بنطاق الفرع ولا يتأثر.
        RolePermission.objects.get_or_create(
            role=Role.objects.get(company=self.company, code="accountant"),
            permission=Permission.objects.get(module__code="core", action="branch_all"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )

    def test_zakat_calc_approve_pay(self):
        resp = self.client.post(
            "/api/integrations/zakat-returns/",
            {
                "period_start": "2026-01-01",
                # فترة منتهية: اعتماد إقرار عن فترة لم تنته بعد مرفوض
                # (مراجعة 16 ديسمبر، بند 7) — التاريخ وحده تغيّر.
                "period_end": "2026-11-30",
                "equity": "1000000",
                "long_term_liabilities": "200000",
                "provisions": "50000",
                "fixed_assets": "300000",
                "long_term_investments": "100000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # الوعاء = 850,000 والزكاة 2.5% = 21,250
        self.assertEqual(Decimal(resp.data["base"]), Decimal("850000.00"))
        self.assertEqual(Decimal(resp.data["amount"]), Decimal("20049.44"))
        zakat_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/integrations/zakat-returns/{zakat_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.data["status"], "approved", resp.content)
        self.assertIsNotNone(resp.data["journal_entry"])
        resp = self.client.post(
            f"/api/integrations/zakat-returns/{zakat_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(resp.data["status"], "paid", resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("79950.56"))

    def test_zakat_base_never_negative(self):
        obj = ZakatReturn(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("100"),
            fixed_assets=Decimal("500"),
        )
        compute_zakat(obj)
        self.assertEqual(obj.base, Decimal("0.00"))
        self.assertEqual(obj.amount, Decimal("0.00"))


class FingerprintTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            company=self.company,
            code="E1",
            device_code="FP-7",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )
        self.client.patch(
            "/api/integrations/attendance-settings/",
            {"shift_start": "09:00", "shift_end": "17:00", "grace_minutes": 10},
            format="json",
        )

    def test_preview_pairing_late_and_unmatched(self):
        csv_text = (
            "device_code,punched_at,punch_type\n"
            "FP-7,2026-06-01T09:25:00,in\n"
            "FP-7,2026-06-01T17:00:00,out\n"
            "FP-99,2026-06-01T09:00:00,in\n"
            ",2026-06-01T09:00:00,in\n"
        )
        resp = self.client.post("/api/integrations/punches/preview/", {"csv_text": csv_text}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["matched"], 2)
        self.assertEqual(resp.data["unmatched_codes"], ["FP-99"])
        self.assertEqual(len(resp.data["errors"]), 1)
        # المعاينة لا تحفظ شيئًا.
        self.assertEqual(RawPunch.objects.count(), 0)

        resp = self.client.post("/api/integrations/punches/commit/", {"csv_text": csv_text}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], 3)
        self.assertEqual(resp.data["pairing"]["unmatched_codes"], ["FP-99"])
        record = AttendanceRecord.objects.get(employee=self.employee, work_date=datetime.date(2026, 6, 1))
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.late_minutes, 15)  # 25 دقيقة - سماح 10
        self.assertEqual(record.worked_hours, Decimal("7.58"))
        # إعادة الاستيراد لا تكرر البصمات.
        resp = self.client.post("/api/integrations/punches/commit/", {"csv_text": csv_text}, format="json")
        self.assertEqual(resp.data["created"], 0)
        self.assertEqual(resp.data["duplicates"], 3)

    def test_manual_attendance_unchanged_without_device(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee, work_date=datetime.date(2026, 6, 2), status=AttendanceRecord.Status.PRESENT
        )
        self.assertEqual(record.late_minutes, 0)
        resp = self.client.get("/api/integrations/punches/unmatched/")
        self.assertEqual(resp.data["unmatched_codes"], [])
