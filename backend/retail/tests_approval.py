"""اختبارات اعتماد فواتير المبيعات: آلة الحالات والرفض كلها،
إعفاء نقطة البيع، قائمة انتظار المدير، وخط زمني السجل."""

import datetime
from decimal import Decimal

from django.core import mail
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from core.models import Branch, User
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession, Product, SalesInvoice, Stock
from retail.tests import (
    make_approver,
    make_company,
    submit_and_approve_invoice,
)
from treasury.models import TreasuryAccount


class InvoiceApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # افتراضي الشركة الجديد: الترحيل مباشرة بلا اعتماد (إعداد
        # sales_invoice_approval_required=False). هذه الاختبارات تخصّ
        # دورة الاعتماد نفسها، فتُشغَّل الرقابة صراحةً.
        cls.company.sales_invoice_approval_required = True
        cls.company.save(update_fields=["sales_invoice_approval_required"])
        cls.approver = make_approver(cls.company, cls.branch)
        # موظف مبيعات بلا صلاحية اعتماد.
        roles = seed_default_roles(cls.company)
        cls.sales_user = User.objects.create_user(
            username="sales1",
            password="<redacted>",
            role=User.Role.SALES,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.sales_user, roles["sales"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.sales_user.refresh_from_db()

    def _create_invoice(self, user=None):
        if user is not None:
            self.client.force_authenticate(user=user)
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.force_authenticate(user=self.user)
        return resp.data["id"]

    def _post(self, invoice_id):
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")

    def test_post_draft_refused(self):
        inv_id = self._create_invoice()
        resp = self._post(inv_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=inv_id).status, SalesInvoice.Status.DRAFT)

    def test_post_pending_refused(self):
        inv_id = self._create_invoice()
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._post(inv_id)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_self_approval_refused(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=inv_id).status, SalesInvoice.Status.PENDING_APPROVAL)

    def test_approve_by_non_manager_refused(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_reject_without_reason_refused(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/reject/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/reject/", {"reason": "السعر غير معتمد"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=inv_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.REJECTED)
        self.assertEqual(invoice.rejection_reason, "السعر غير معتمد")

    def test_rejected_invoice_editable_and_resubmittable(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{inv_id}/reject/", {"reason": "عدّل السعر"}, format="json")
        self.client.force_authenticate(user=self.user)
        resp = self.client.patch(
            f"/api/retail/invoices/{inv_id}/",
            {
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "90"}],
                # تخفيض عن قائمة الأسعار يحتاج سببًا مكتوبًا.
                "manual_price_discount_reason": "تعديل السعر بناءً على طلب العميل بعد الرفض",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self._post(inv_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")

    def test_pending_invoice_locked_for_edit(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        resp = self.client.patch(
            f"/api/retail/invoices/{inv_id}/",
            {"lines": [{"product": self.product.pk, "quantity": "2", "price": "90"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_pos_sale_exempt_from_approval(self):
        PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=self.cash)
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": 3}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")

    def test_manager_pending_queue(self):
        inv1 = self._create_invoice()
        self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv1}/submit/", {}, format="json")
        # المدير يرى المعلّقة فقط.
        self.client.force_authenticate(user=self.approver)
        resp = self.client.get("/api/retail/invoices/pending-approval/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["id"] for row in resp.data], [inv1])
        # موظف المبيعات بلا صلاحية اعتماد لا يرى القائمة.
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.get("/api/retail/invoices/pending-approval/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_history_timeline_with_old_new(self):
        inv_id = self._create_invoice()
        self.client.patch(
            f"/api/retail/invoices/{inv_id}/",
            {"lines": [{"product": self.product.pk, "quantity": "2", "price": "120"}]},
            format="json",
        )
        submit_and_approve_invoice(self.client, inv_id, self.approver)
        self.client.force_authenticate(user=self.user)
        self._post(inv_id)
        self.client.post(f"/api/retail/invoices/{inv_id}/reverse/", {"reason": "إلغاء بعد الاعتماد"}, format="json")
        resp = self.client.get(f"/api/retail/invoices/{inv_id}/history/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        actions = [row["action"] for row in resp.data]
        # الترتيب تنازلي بقصد: سجل المستند يعرض الأحدث أولًا (زي أودو).
        self.assertEqual(actions, ["reverse", "post", "approve", "submit", "update", "create"])
        update_row = [r for r in resp.data if r["action"] == "update"][0]
        changes = update_row["changes"]
        price_change = [c for c in changes if c.get("field") == "بند «صنف أ» — السعر"]
        self.assertEqual(len(price_change), 1)
        self.assertEqual(price_change[0]["old"], "100.00")
        self.assertEqual(price_change[0]["new"], "120.00")
        self.assertEqual(update_row["user_name"], "admin")

    def test_invoice_history_includes_legacy_events_for_the_accessible_invoice_only(self):
        invoice_id = self._create_invoice()
        another_invoice_id = self._create_invoice()
        another_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        another_company = create_company_with_setup(name="شركة أخرى")
        legacy_events = [
            AuditLog.objects.create(
                company=self.company,
                resource_type="sales_invoice",
                object_id=invoice_id,
                action="update",
                branch=branch,
            )
            for branch in (None, another_branch)
        ]
        for company, kind, document_id in (
            (self.company, "sales_invoice", another_invoice_id),
            (self.company, "purchase_invoice", invoice_id),
            (another_company, "sales_invoice", invoice_id),
        ):
            AuditLog.objects.create(company=company, resource_type=kind, object_id=document_id, action="update")

        self.client.force_authenticate(user=self.sales_user)
        url = f"/api/retail/invoices/{invoice_id}/history/"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        # الترتيب تنازلي بقصد: سجل المستند يعرض الأحدث أولًا (زي أودو).
        self.assertEqual([row["action"] for row in resp.data], ["update", "update", "create"])
        self.assertEqual([row["id"] for row in resp.data[:2]], [entry.pk for entry in reversed(legacy_events)])

        self.sales_user.branch = another_branch
        self.sales_user.save(update_fields=["branch"])
        assign_role(self.sales_user, seed_default_roles(self.company)["viewer"], self.company, another_branch)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_approve_emails_creator(self):
        self.user.email = "creator@example.com"
        self.user.save(update_fields=["email"])
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(f"/api/retail/invoices/{inv_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["creator@example.com"])
        from notifications.models import EmailLog

        log = EmailLog.objects.get(company=self.company)
        self.assertEqual(log.event, "invoice_approved")
        self.assertEqual(log.status, EmailLog.Status.SENT)

    def test_approve_without_creator_email_sends_nothing(self):
        inv_id = self._create_invoice()
        self.client.post(f"/api/retail/invoices/{inv_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(f"/api/retail/invoices/{inv_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(mail.outbox), 0)
        from notifications.models import EmailLog

        self.assertEqual(EmailLog.objects.count(), 0)
