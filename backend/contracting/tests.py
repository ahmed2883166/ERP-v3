"""اختبارات المقاولات: مستخلصات ومحجوز ضمان وتحصيل ومقاولو باطن ومصروفات."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "contracting")
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="admin123",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user, roles


def make_approver(company, branch, roles):
    """معتمِد ثانٍ غير المنشئ (فصل الأدوار مفعّل افتراضيًا)."""
    approver = User.objects.create_user(
        username="approver", password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(approver, roles["accountant"], company, branch)
    return approver


def journal_lines(entry):
    """سطور قيد كـ {كود الحساب: (مدين، دائن)}."""
    out = {}
    for line in JournalLine.objects.filter(entry=entry).select_related("account"):
        out[line.account.code] = (line.debit, line.credit)
    return out


class ContractingBillingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل المشروع", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "برج سكني",
                "client": self.customer.pk,
                "budget": "500000",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.assertEqual(project.status_code, 201, project.content)
        self.project_id = project.data["id"]
        contract = self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "title": "عقد البرج",
                "amount": "100000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.assertEqual(contract.status_code, 201, contract.content)
        self.contract_id = contract.data["id"]
        boq = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project_id,
                "code": "B1",
                "description": "خرسانة",
                "unit": "م3",
                "quantity": "100",
                "unit_price": "1000",
            },
            format="json",
        )
        self.assertEqual(boq.status_code, 201, boq.content)
        self.boq_id = boq.data["id"]

    def _make_billing(self, qty="40", retention="10"):
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "contract": self.contract_id,
                "billing_date": self.today,
                "retention_rate": retention,
                "lines": [{"boq_item": self.boq_id, "executed_quantity": qty, "unit_price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _approve(self, billing_id):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/contracting/billings/{billing_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_approve_posts_correct_journal(self):
        billing = self._make_billing()
        approved = self._approve(billing["id"])
        self.assertEqual(approved["status"], "APPROVED")
        self.assertEqual(approved["amount"], "40000.00")
        self.assertEqual(approved["retention_amount"], "4000.00")
        self.assertEqual(approved["net_amount"], "36000.00")
        entry = JournalEntry.objects.get(pk=approved["journal_entry"])
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = journal_lines(entry)
        self.assertEqual(lines["1100"], (Decimal("36000"), Decimal("0")))
        self.assertEqual(lines["1310"], (Decimal("4000"), Decimal("0")))
        self.assertEqual(lines["4300"], (Decimal("0"), Decimal("40000")))

    def test_over_boq_quantity_refused(self):
        billing = self._make_billing(qty="120")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_cumulative_executed_quantity_enforced(self):
        first = self._approve(self._make_billing(qty="70")["id"])
        self.assertEqual(first["status"], "APPROVED")
        second = self._make_billing(qty="40")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/contracting/billings/{second['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_collect_full_marks_paid(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "36000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("136000"))
        detail = self.client.get(f"/api/contracting/billings/{billing['id']}/")
        self.assertEqual(detail.data["status"], "PAID")
        self.assertEqual(detail.data["collected"], "36000.00")
        self.assertEqual(detail.data["outstanding"], "0.00")

    def test_over_collect_refused(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "36001",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_blocked_with_collection(self):
        billing = self._approve(self._make_billing()["id"])
        self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "10000",
            },
            format="json",
        )
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_restores_journal(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        entry = JournalEntry.objects.get(pk=billing["journal_entry"])
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)

    def test_retention_release_then_collect(self):
        billing = self._approve(self._make_billing()["id"])
        self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "36000",
            },
            format="json",
        )
        release = self.client.post(
            f"/api/contracting/billings/{billing['id']}/release/",
            {
                "amount": "4000",
                "release_date": self.today,
            },
            format="json",
        )
        self.assertEqual(release.status_code, 201, release.content)
        detail = self.client.get(f"/api/contracting/billings/{billing['id']}/")
        # بعد الإفراج يعود المستخلص قابلًا للتحصيل (غير مدفوع بالكامل).
        self.assertEqual(detail.data["status"], "APPROVED")
        self.assertEqual(detail.data["retention_remaining"], "0.00")
        self.assertEqual(detail.data["outstanding"], "4000.00")
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "4000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/contracting/billings/{billing['id']}/")
        self.assertEqual(detail.data["status"], "PAID")
        # ميزان الحسابات: العملاء صفر، المحجوز صفر، الإيراد 40000.
        from accounting.services import trial_balance

        tb = trial_balance(self.company)
        by_code = {row["code"]: row["balance"] for row in tb["rows"]}
        self.assertEqual(by_code.get("1100", Decimal("0")), Decimal("0"))
        self.assertEqual(by_code.get("1310", Decimal("0")), Decimal("0"))
        self.assertEqual(by_code.get("4300", Decimal("0")), Decimal("-40000"))

    def test_release_over_retention_refused(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/release/",
            {
                "amount": "4001",
                "release_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_delete_approved_billing_refused(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.delete(f"/api/contracting/billings/{billing['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_submit_then_approve(self):
        billing = self._make_billing()
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        approved = self._approve(billing["id"])
        self.assertEqual(approved["status"], "APPROVED")

    def test_viewer_cannot_approve(self):
        billing = self._make_billing()
        viewer = User.objects.create_user(
            username="viewer",
            password="viewer123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(viewer, self.roles["viewer"], self.company, self.branch)
        self.client.force_authenticate(user=viewer)
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


class SubcontractorFlowTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مقاول توريد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "فيلا",
                "client": self.customer.pk,
                "status": "ACTIVE",
            },
            format="json",
        )
        self.project_id = project.data["id"]
        sub = self.client.post(
            "/api/contracting/subcontractors/",
            {
                "name": "مقاول حدادة",
                "supplier": self.supplier.pk,
                "specialty": "حدادة",
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(sub.status_code, 201, sub.content)
        self.sub_id = sub.data["id"]
        contract = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": self.sub_id,
                "project": self.project_id,
                "title": "أعمال حدادة",
                "amount": "50000",
                "retention_rate": "10",
                "status": "ACTIVE",
                "lines": [{"description": "أبواب حديد", "unit": "باب", "quantity": "10", "unit_price": "5000"}],
            },
            format="json",
        )
        self.assertEqual(contract.status_code, 201, contract.content)
        self.contract_id = contract.data["id"]
        self.assertEqual(contract.data["outstanding"], "50000.00")

    def _pay(self, amount, retention="0", confirm=True):
        return self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "branch": self.branch.pk,
                "contract": self.contract_id,
                "treasury_account": self.cash.pk,
                "payment_date": self.today,
                "amount": amount,
                "retention_held": retention,
                "confirm_negative_treasury": confirm,
            },
            format="json",
        )

    def test_payment_with_retention_posts_two_journals(self):
        resp = self._pay("20000", "2000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["certified_amount"], "22000.00")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("80000"))
        # المحجوز: مدين 6300 / دائن 2300؛ والنقدي: مدين 6300 / دائن الخزينة.
        from accounting.services import trial_balance

        tb = trial_balance(self.company)
        by_code = {row["code"]: row["balance"] for row in tb["rows"]}
        self.assertEqual(by_code.get("2300", Decimal("0")), Decimal("-2000"))
        self.assertEqual(by_code.get("6300", Decimal("0")), Decimal("22000"))
        detail = self.client.get(f"/api/contracting/subcontractor-contracts/{self.contract_id}/")
        self.assertEqual(detail.data["outstanding"], "28000.00")

    def test_payment_over_outstanding_refused(self):
        resp = self._pay("40000", "20000")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_payment_insufficient_balance_refused(self):
        self.cash.current_balance = Decimal("1000")
        self.cash.save(update_fields=["current_balance"])
        resp = self._pay("5000", confirm=False)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")

    def test_reverse_payment_restores_balance(self):
        resp = self._pay("20000", "2000")
        payment_id = resp.data["id"]
        rev = self.client.post(f"/api/contracting/subcontractor-payments/{payment_id}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        self.assertEqual(rev.data["status"], "REVERSED")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
        from accounting.services import trial_balance

        tb = trial_balance(self.company)
        by_code = {row["code"]: row["balance"] for row in tb["rows"]}
        self.assertEqual(by_code.get("6300", Decimal("0")), Decimal("0"))
        self.assertEqual(by_code.get("2300", Decimal("0")), Decimal("0"))

    def test_reverse_payment_dates_the_reversal_on_the_reversal_day(self):
        # سياسة العكس (reverse_journal، ومنها هذه الخدمة): قيد العكس يقع في
        # يوم العكس الفعلي لا تاريخ الأصل — وإلا حُبس العكس في فترة الأصل
        # المقفلة فصار المستند غير قابل للعكس للأبد. ولا يسبق تاريخ الأصل.
        # (الاختبار كان يثبّت السياسة القديمة «تاريخ الأصل» بعد تغييرها.)
        past = str(datetime.date.today() - datetime.timedelta(days=10))
        resp = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "branch": self.branch.pk,
                "contract": self.contract_id,
                "treasury_account": self.cash.pk,
                "payment_date": past,
                "amount": "20000",
                "retention_held": "2000",
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        rev = self.client.post(f"/api/contracting/subcontractor-payments/{resp.data['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        from treasury.models import TreasuryTransaction

        counter = TreasuryTransaction.objects.get(pk=rev.data["reversal_transaction"])
        today = datetime.date.today()
        self.assertEqual(counter.transaction_date, today)
        self.assertEqual(counter.journal_entry.entry_date, today)
        self.assertNotEqual(counter.transaction_date, datetime.date.fromisoformat(past))

    def test_delete_payment_refused(self):
        resp = self._pay("10000")
        deleted = self.client.delete(f"/api/contracting/subcontractor-payments/{resp.data['id']}/")
        self.assertEqual(deleted.status_code, 400, deleted.content)


class DirectExpenseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("50000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "موقع أ",
                "client": self.customer.pk,
                "status": "ACTIVE",
            },
            format="json",
        )
        self.project_id = project.data["id"]

    def test_expense_and_reverse(self):
        resp = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "treasury_account": self.cash.pk,
                "description": "نقل معدات",
                "amount": "3000",
                "expense_date": self.today,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("47000"))
        from accounting.services import trial_balance

        tb = trial_balance(self.company)
        by_code = {row["code"]: row["balance"] for row in tb["rows"]}
        self.assertEqual(by_code.get("6300", Decimal("0")), Decimal("3000"))
        rev = self.client.post(f"/api/contracting/direct-expenses/{resp.data['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("50000"))

    def test_expense_insufficient_balance_refused(self):
        resp = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "treasury_account": self.cash.pk,
                "description": "معدات",
                "amount": "60000",
                "expense_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
