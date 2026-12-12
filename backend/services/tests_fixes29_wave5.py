"""fixes29 wave5 — نطاق الفرع في فوترة الخدمات وتوليد الدورات، وNaN في
ساعات التنفيذ، ومعرّفات query params غير الرقمية."""

from decimal import Decimal

from core.models import Branch, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role

from .models import ServiceContract, ServiceOrder
from .tests import ServicesBase


def _branch_limited_user(test, username, branch):
    """دور بصلاحيات الخدمات فقط — بلا core:branch_all، فالمستخدم محدود بفرعه."""
    role = Role.objects.create(company=test.company, code=f"svc_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="services"):
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ACCOUNTANT, company=test.company, branch=branch
    )
    assign_role(user, role, test.company, branch)
    return user


class InvoiceBranchScopeTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.limited = _branch_limited_user(self, "limited", self.branch)

    def test_create_invoice_refuses_orders_of_another_branch(self):
        order = ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch2,
            customer=self.customer,
            title="زيارة فرع آخر",
            scheduled_date=self.today,
            amount=Decimal("500"),
            status=ServiceOrder.Status.DONE,
            checklist=[],
        )
        self.client.force_authenticate(user=self.limited)
        resp = self.client.post("/api/services/orders/create-invoice/", {"order_ids": [order.pk]}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))

    def test_generate_due_invoices_ignores_other_branches(self):
        ServiceContract.objects.create(
            company=self.company,
            branch=self.branch2,
            customer=self.customer,
            title="اشتراك فرع آخر",
            service_type="صيانة",
            start_date=self.today.replace(day=1),
            billing_mode=ServiceContract.BillingMode.MONTHLY,
            price=Decimal("1000"),
            status=ServiceContract.Status.ACTIVE,
        )
        self.client.force_authenticate(user=self.limited)
        resp = self.client.post("/api/services/contracts/generate-due-invoices/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], [])


class HoursValidationTests(ServicesBase):
    def test_complete_order_rejects_nan_hours(self):
        order = self.make_order()
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        for raw in ("NaN", "Infinity"):
            resp = self.client.post(
                f"/api/services/orders/{order['id']}/complete/", {"actual_hours": raw}, format="json"
            )
            self.assertEqual(resp.status_code, 400, resp.content)


class QueryParamValidationTests(ServicesBase):
    def test_non_numeric_customer_filter_is_400(self):
        resp = self.client.get("/api/services/orders/", {"customer": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_non_numeric_contract_filter_is_400(self):
        resp = self.client.get("/api/services/contracts/", {"customer": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)


class BranchlessRowsScopeTests(ServicesBase):
    """fixes29 (ملحق) — قاعدة المشروع: الصف القديم بلا فرع يظهر في كل الفروع.

    نطاق الفرع في توليد الدورات وفي فوترة الأوامر كان صارمًا (`branch=branch`)
    فحجب العقود والأوامر القديمة بلا فرع عن مستخدم محدود بفرع، خلافًا
    لـ`branch_scope_q`.
    """

    def setUp(self):
        super().setUp()
        self.limited = _branch_limited_user(self, "limited_nb", self.branch)

    def test_generate_due_invoices_reports_branchless_contract_instead_of_hiding_it(self):
        contract = ServiceContract.objects.create(
            company=self.company,
            branch=None,
            customer=self.customer,
            title="اشتراك قديم بلا فرع",
            service_type="صيانة",
            start_date=self.today.replace(day=1),
            billing_mode=ServiceContract.BillingMode.MONTHLY,
            price=Decimal("1000"),
            status=ServiceContract.Status.ACTIVE,
        )
        self.client.force_authenticate(user=self.limited)
        resp = self.client.post("/api/services/contracts/generate-due-invoices/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # العقد داخل النطاق (صف بلا فرع يظهر في كل الفروع)، لكن الفوترة نفسها
        # تحتاج فرعًا — فيظهر الخطأ صريحًا بدل أن يختفي العقد بصمت.
        self.assertEqual(resp.data["created"], [])
        self.assertEqual([row["contract"] for row in resp.data["errors"]], [contract.pk])
        self.assertIn("فرع", resp.data["errors"][0]["error"])

    def test_create_invoice_does_not_treat_a_branchless_order_as_foreign(self):
        from services.services import create_invoice_from_orders

        order = ServiceOrder.objects.create(
            company=self.company,
            branch=None,
            customer=self.customer,
            title="أمر قديم بلا فرع",
            scheduled_date=self.today,
            amount=Decimal("500"),
            status=ServiceOrder.Status.DONE,
            checklist=[],
        )
        # الأمر بلا فرع لا يُرفض كأمر «من فرع آخر»؛ الرفض الوحيد المسموح
        # هو حاجة الأمر لفرع قبل الفوترة.
        with self.assertRaises(ValueError) as ctx:
            create_invoice_from_orders(company=self.company, order_ids=[order.pk], branch=self.branch)
        self.assertNotIn("فرع آخر", str(ctx.exception))
        self.assertIn("يحتاج عميلًا وفرعًا", str(ctx.exception))
