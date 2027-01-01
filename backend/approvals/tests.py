"""اختبارات الاعتمادات المالية: سياسة الخصم، طلبات الاعتماد العامة،
وبوابة الترحيل عند تجاوز حد الخصم."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from approvals.models import (
    DiscountApprovalPolicy,
    FinancialApprovalRequest,
)
from approvals.services import (
    check_discount_policy,
    discount_approval_exists,
)
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    # معتمِد ثانٍ بدور مدير أيضًا (يملك approvals:approve
    # و retail:approve) — اعتماد الذات مرفوض في الحالتين.
    approver = User.objects.create_user(
        username="approver",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(approver, roles["admin"], company, branch)
    viewer = User.objects.create_user(
        username="viewer",
        password="<redacted>",
        role=User.Role.VIEWER,
        company=company,
        branch=branch,
    )
    assign_role(viewer, roles["viewer"], company, branch)
    return company, branch, user, approver, viewer


class ApprovalTests(TestCase):
    def setUp(self):
        (self.company, self.branch, self.user, self.approver, self.viewer) = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    # ---------------------------------------------------------- مساعدات
    def _policy_editor(self):
        """محرر سياسة بصلاحية تعديل وحدها — من يملك الاعتماد لا يطلب توسيعًا."""
        from permissions.models import Permission, Role, RolePermission

        if getattr(self, "_policy_editor_user", None) is not None:
            return self._policy_editor_user
        role = Role.objects.create(company=self.company, code="policy-editor", name_ar="محرر سياسة")
        for code in ("approvals:view", "approvals:edit"):
            RolePermission.objects.create(
                role=role,
                permission=Permission.objects.get(module__code="approvals", action=code.split(":")[1]),
            )
        user = User.objects.create_user(
            username="policy-editor", password="pass1234", company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, None)
        self._policy_editor_user = user
        return user

    def _set_policy(self, **caps):
        self.client.force_authenticate(user=self._policy_editor())
        resp = self.client.put("/api/approvals/policy/", caps, format="json")
        # M-032: رفع حد الخصم لا يسري بيد واحدة — الطلب يعلّق (202) حتى
        # يعتمده مستخدم آخر. التضييق يسري فورًا (200).
        if resp.status_code == 202:
            self.client.force_authenticate(user=self.approver)
            resp = self.client.post("/api/approvals/policy/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _create_sales_invoice(self, discount_total=None, qty="2"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "price": "100"}],
        }
        if discount_total is not None:
            body["discount_total"] = discount_total
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _approve_sales_invoice(self, invoice_id):
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)

    def _post_sales_invoice(self, invoice_id):
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")

    def _create_purchase_invoice(self, qty="1", unit_cost="100"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _create_request(self, doc_type, document_id, reason="اعتماد مطلوب"):
        return self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": doc_type,
                "document_id": document_id,
                "reason": reason,
            },
            format="json",
        )

    def _request_audit(self, req_id, action):
        """أحداث التدقيق المسجلة على طلب اعتماد بعينه."""
        return AuditLog.objects.filter(
            resource_type="financial_approval_request",
            object_id=req_id,
            action=action,
        )

    # ------------------------------------------------------ سياسة الخصم
    def test_policy_get_empty_then_put(self):
        resp = self.client.get("/api/approvals/policy/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data)
        data = self._set_policy(sales_max_discount_pct="10", sales_max_discount_amount="500")
        self.assertEqual(data["sales_max_discount_pct"], "10.00")
        self.assertEqual(data["sales_max_discount_amount"], "500.00")
        resp = self.client.get("/api/approvals/policy/")
        self.assertEqual(resp.data["sales_max_discount_pct"], "10.00")
        # بلا سياسة ثانية — PUT يحدّث السجل نفسه.
        self._set_policy(sales_max_discount_pct="15")
        self.assertEqual(DiscountApprovalPolicy.objects.filter(company=self.company).count(), 1)

    def test_policy_permissions(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get("/api/approvals/policy/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.put("/api/approvals/policy/", {"sales_max_discount_pct": "10"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_policy_invalid_pct_rejected(self):
        resp = self.client.put("/api/approvals/policy/", {"sales_max_discount_pct": "150"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_policy_change_logs_old_and_new_limits(self):
        """تعديل حدود سياسة الخصم يسجل الحدود القديمة والجديدة."""
        self._set_policy(sales_max_discount_pct="10")
        entry = AuditLog.objects.filter(resource_type="discount_approval_policy", action="create").first()
        self.assertIsNotNone(entry, "إنشاء سياسة الخصم بلا حدث تدقيق")
        # M-032: الطلب من محرر السياسة، وسريان الرفع بتوقيع المعتمِد.
        self.assertEqual(entry.user, self._policy_editor())
        self.assertEqual(entry.details["snapshot"]["sales_max_discount_pct"], "10.00")
        self._set_policy(sales_max_discount_pct="25")
        entry = AuditLog.objects.filter(resource_type="discount_approval_policy", action="update").first()
        self.assertIsNotNone(entry, "تعديل سياسة الخصم بلا حدث تدقيق")
        self.assertEqual(entry.user, self.approver, "سريان الرفع يُسجَّل باسم المعتمِد لا الطالب")
        changes = {change["field"]: (change["old"], change["new"]) for change in entry.details["changes"]}
        self.assertEqual(changes["sales_max_discount_pct"], ("10.00", "25.00"))
        # حفظ بلا تغيير فعلي لا يضيف حدثًا.
        self._set_policy(sales_max_discount_pct="25")
        self.assertEqual(AuditLog.objects.filter(resource_type="discount_approval_policy", action="update").count(), 1)

    def test_check_discount_policy_unit(self):
        blocked, _ = check_discount_policy(self.company, "SALES_INVOICE", Decimal("50"), Decimal("100"))
        self.assertFalse(blocked)  # بلا سياسة = بلا حد.
        self._set_policy(sales_max_discount_pct="10")
        blocked, reason = check_discount_policy(self.company, "SALES_INVOICE", Decimal("20"), Decimal("40"))
        self.assertTrue(blocked)
        self.assertIn("20", reason)
        blocked, _ = check_discount_policy(self.company, "SALES_INVOICE", Decimal("10"), Decimal("20"))
        self.assertFalse(blocked)  # عند الحد تمامًا مسموح.
        self._set_policy(sales_max_discount_pct=None, sales_max_discount_amount="30")
        blocked, reason = check_discount_policy(self.company, "SALES_INVOICE", Decimal("5"), Decimal("40"))
        self.assertTrue(blocked)
        self.assertIn("40", reason)

    # ------------------------------------------------- دورة طلب الاعتماد
    def test_request_lifecycle_approve(self):
        inv = self._create_purchase_invoice()
        resp = self._create_request("PURCHASE_INVOICE", inv["id"], reason="فاتورة كبيرة")
        self.assertEqual(resp.status_code, 201, resp.content)
        req_id = resp.data["id"]
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(resp.data["document_number"], inv["number"])
        self.assertEqual(resp.data["requested_amount"], "100.00")
        self.assertIn("supplier", resp.data["snapshot"])
        # طلب مفتوح ثانٍ على المستند نفسه مرفوض.
        resp = self._create_request("PURCHASE_INVOICE", inv["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        # الإرسال ثم الاعتماد.
        resp = self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "PENDING")
        # منشئ الطلب لا يعتمد طلبه.
        resp = self.client.post(f"/api/approvals/requests/{req_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "APPROVED")
        self.assertEqual(resp.data["approved_by"], self.approver.pk)
        # اعتماد ثانٍ مرفوض.
        resp = self.client.post(f"/api/approvals/requests/{req_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # الاعتماد مسجَّل في سجل التدقيق.
        self.assertTrue(
            AuditLog.objects.filter(
                resource_type="financial_approval_request", object_id=req_id, action="approve"
            ).exists()
        )

    def test_request_reject_requires_reason(self):
        inv = self._create_purchase_invoice()
        resp = self._create_request("PURCHASE_INVOICE", inv["id"])
        req_id = resp.data["id"]
        self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req_id}/reject/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            f"/api/approvals/requests/{req_id}/reject/", {"reason": "المبلغ غير مبرر"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REJECTED")
        self.assertEqual(resp.data["rejection_reason"], "المبلغ غير مبرر")
        # المرفوض لا يُرسل مجددًا — بيد منشئه (غير المنشئ ياخد 403 من حارس الإرسال).
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_request_create_validation(self):
        inv = self._create_purchase_invoice()
        # نوع مستند غير معروف.
        resp = self._create_request("NOPE", inv["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        # مستند غير موجود.
        resp = self._create_request("PURCHASE_INVOICE", 999999)
        self.assertEqual(resp.status_code, 400, resp.content)
        # بلا سبب.
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "PURCHASE_INVOICE",
                "document_id": inv["id"],
                "reason": "  ",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # مبلغ سالب.
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "PURCHASE_INVOICE",
                "document_id": inv["id"],
                "reason": "اختبار",
                "requested_amount": "-5",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_request_update_negative_amount_refused(self):
        inv = self._create_purchase_invoice()
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "PURCHASE_INVOICE",
                "document_id": inv["id"],
                "reason": "اختبار",
                "requested_amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        req_id = resp.data["id"]
        self.assertEqual(resp.data["requested_amount"], "100.00")
        # تعديل المسودة لقيمة سالبة مرفوض كالإنشاء، والمبلغ لا يتغير.
        resp = self.client.patch(
            f"/api/approvals/requests/{req_id}/",
            {"requested_amount": "-5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        req = FinancialApprovalRequest.objects.get(pk=req_id)
        self.assertEqual(req.requested_amount, Decimal("100.00"))
        # تعديل لقيمة موجبة ما زال يعمل.
        resp = self.client.patch(
            f"/api/approvals/requests/{req_id}/",
            {"requested_amount": "90"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["requested_amount"], "90.00")

    def test_request_update_logs_old_and_new_values(self):
        """تعديل المسودة يترك حدث تدقيق فيه القيم القديمة والجديدة."""
        inv = self._create_purchase_invoice()
        resp = self._create_request("PURCHASE_INVOICE", inv["id"], reason="فاتورة كبيرة")
        req_id = resp.data["id"]
        self.assertFalse(self._request_audit(req_id, "update").exists())
        resp = self.client.patch(
            f"/api/approvals/requests/{req_id}/",
            {"reason": "المبلغ أقل من قيمة الفاتورة", "requested_amount": "80"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["requested_amount"], "80.00")
        entry = self._request_audit(req_id, "update").first()
        self.assertIsNotNone(entry, "تعديل المسودة بلا حدث تدقيق")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.label, inv["number"])
        self.assertEqual(entry.details["doc_type"], "PURCHASE_INVOICE")
        changes = {change["field"]: (change["old"], change["new"]) for change in entry.details["changes"]}
        self.assertEqual(changes["reason"], ("فاتورة كبيرة", "المبلغ أقل من قيمة الفاتورة"))
        self.assertEqual(changes["requested_amount"], ("100.00", "80.00"))

    def test_request_update_without_change_logs_nothing(self):
        """حفظ بلا فرق فعلي ليس تعديلًا — ولا يملأ السجل بلا معنى."""
        inv = self._create_purchase_invoice()
        req_id = self._create_request("PURCHASE_INVOICE", inv["id"], reason="نفس السبب").data["id"]
        resp = self.client.patch(
            f"/api/approvals/requests/{req_id}/",
            {"reason": "نفس السبب"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._request_audit(req_id, "update").count(), 0)

    def test_request_delete_logs_actor_and_data(self):
        """حذف المسودة يسجل من حذفها ورقم الطلب وبياناته قبل الحذف."""
        inv = self._create_purchase_invoice()
        resp = self._create_request("PURCHASE_INVOICE", inv["id"], reason="فاتورة كبيرة")
        req_id = resp.data["id"]
        resp = self.client.delete(f"/api/approvals/requests/{req_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(FinancialApprovalRequest.objects.filter(pk=req_id).exists())
        entry = self._request_audit(req_id, "delete").first()
        self.assertIsNotNone(entry, "حذف المسودة بلا حدث تدقيق")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.label, inv["number"])
        self.assertEqual(entry.object_id, req_id)
        details = entry.details
        self.assertEqual(details["doc_type"], "PURCHASE_INVOICE")
        self.assertEqual(details["document_id"], inv["id"])
        self.assertEqual(details["document_number"], inv["number"])
        self.assertEqual(details["requested_amount"], "100.00")
        self.assertEqual(details["reason"], "فاتورة كبيرة")
        self.assertEqual(details["requested_by"], self.user.pk)
        self.assertEqual(details["snapshot"]["status"], "DRAFT")
        self.assertEqual(details["document_snapshot"]["number"], inv["number"])

    def test_request_delete_non_draft_refused_without_audit(self):
        """سلوك الحذف لم يتغير: غير المسودة مرفوض ولا حدث له."""
        inv = self._create_purchase_invoice()
        req_id = self._create_request("PURCHASE_INVOICE", inv["id"]).data["id"]
        self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        resp = self.client.delete(f"/api/approvals/requests/{req_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(FinancialApprovalRequest.objects.filter(pk=req_id).exists())
        self.assertEqual(self._request_audit(req_id, "delete").count(), 0)

    def test_request_update_non_draft_refused_without_audit(self):
        """سلوك التعديل لم يتغير: غير المسودة مرفوض ولا حدث له."""
        inv = self._create_purchase_invoice()
        req_id = self._create_request("PURCHASE_INVOICE", inv["id"]).data["id"]
        self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        resp = self.client.patch(
            f"/api/approvals/requests/{req_id}/",
            {"reason": "محاولة بعد الإرسال"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._request_audit(req_id, "update").count(), 0)

    def test_request_create_forbidden_for_viewer(self):
        inv = self._create_purchase_invoice()
        self.client.force_authenticate(user=self.viewer)
        resp = self._create_request("PURCHASE_INVOICE", inv["id"])
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_request_list_filters(self):
        inv = self._create_purchase_invoice()
        self._create_request("PURCHASE_INVOICE", inv["id"])
        resp = self.client.get("/api/approvals/requests/?status=DRAFT")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        resp = self.client.get("/api/approvals/requests/?status=APPROVED")
        self.assertEqual(len(resp.data["results"]), 0)
        resp = self.client.get("/api/approvals/requests/?doc_type=SALES_INVOICE")
        self.assertEqual(len(resp.data["results"]), 0)

    # ------------------------------------------------------ بوابة الترحيل
    def test_discount_gate_blocks_posting_until_approved(self):
        self._set_policy(sales_max_discount_pct="10")
        # فاتورة 200 بخصم 40 (20%) — فوق الحد.
        inv = self._create_sales_invoice(discount_total="40")
        self._approve_sales_invoice(inv["id"])
        resp = self._post_sales_invoice(inv["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتجاوز", resp.data["detail"])
        self.assertIn("اعتماد", resp.data["detail"])
        # طلب اعتماد على الفاتورة نفسها — اللقطة تحمل الخصم 20%.
        resp = self._create_request("SALES_INVOICE", inv["id"], reason="خصم خاص لعميل كبير")
        self.assertEqual(resp.status_code, 201, resp.content)
        req_id = resp.data["id"]
        self.assertEqual(resp.data["discount_pct"], "20.00")
        self.assertEqual(resp.data["discount_amount"], "40.00")
        self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # بعد الاعتماد: الترحيل يمر.
        self.client.force_authenticate(user=self.user)
        resp = self._post_sales_invoice(inv["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")

    def test_discount_gate_amount_cap(self):
        self._set_policy(sales_max_discount_amount="30")
        inv = self._create_sales_invoice(discount_total="40")
        self._approve_sales_invoice(inv["id"])
        resp = self._post_sales_invoice(inv["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("40", resp.data["detail"])

    def test_no_policy_no_block(self):
        # خصم 50% بلا سياسة — يُرحَّل عادي.
        inv = self._create_sales_invoice(discount_total="100")
        self._approve_sales_invoice(inv["id"])
        resp = self._post_sales_invoice(inv["id"])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_purchase_invoice_posts_despite_policy(self):
        # فاتورة الشراء بلا حقل خصم — حد السياسة لا يحظرها.
        self._set_policy(purchase_max_discount_pct="1", purchase_max_discount_amount="1")
        inv = self._create_purchase_invoice(qty="2", unit_cost="100")
        resp = self.client.post(f"/api/purchasing/invoices/{inv['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_approval_covers_only_approved_discount(self):
        self._set_policy(sales_max_discount_pct="10")
        inv = self._create_sales_invoice(discount_total="40")
        resp = self._create_request("SALES_INVOICE", inv["id"])
        req_id = resp.data["id"]
        self.client.post(f"/api/approvals/requests/{req_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/approvals/requests/{req_id}/approve/", {}, format="json")
        # الاعتماد يغطي 20% / 40 بالضبط أو أقل — لا أكثر.
        self.assertTrue(
            discount_approval_exists(self.company, "SALES_INVOICE", inv["id"], Decimal("20"), Decimal("40"))
        )
        self.assertTrue(
            discount_approval_exists(self.company, "SALES_INVOICE", inv["id"], Decimal("15"), Decimal("30"))
        )
        self.assertFalse(
            discount_approval_exists(self.company, "SALES_INVOICE", inv["id"], Decimal("25"), Decimal("50"))
        )
