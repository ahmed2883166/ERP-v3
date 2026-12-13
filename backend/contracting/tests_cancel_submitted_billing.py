"""إلغاء مستخلص «مقدَّم» بلا اعتماد — مسار نجاة قبل إقفال السنة.

قبل الإصلاح: مستخلص مُقدَّم (SUBMITTED) بلا قيد لا يُحذف (الحذف للمسودة
فقط) ولا يُعكس (العكس للمعتمَد فقط)، ويبقى مانعًا لإقفال السنة المالية
إلى الأبد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import seed_default_chart
from contracting.models import BillingLine, BOQItem, Contract, ProgressBilling, Project
from contracting.services import approve_billing, cancel_billing, submit_billing
from core.models import FiscalYear, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles


class CancelSubmittedBillingTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(
            name="شركة إلغاء", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="cancel-user", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        create_fiscal_year(company, 2026)
        self.company = company
        self.branch = branch
        customer = Customer.objects.create(company=company, name="عميل")
        self.project = Project.objects.create(company=company, branch=branch, name="مشروع", client=customer)
        self.contract = Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("5"),
        )
        self.boq = BOQItem.objects.create(
            company=company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )

    def _billing(self, number="BILL-C1"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date(2026, 2, 1),
            retention_rate=Decimal("5"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=Decimal("10"), unit_price=Decimal("1000")
        )
        return billing

    def _close_blockers(self):
        fy = FiscalYear.objects.get(company=self.company, name="2026")
        return pre_close_check(self.company, fy)

    def test_submitted_billing_can_be_cancelled_and_unblocks_closing(self):
        billing = self._billing()
        submit_billing(billing.pk, company=self.company, actor=self.user)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.SUBMITTED)
        kinds = [b.get("kind") for b in self._close_blockers()]
        self.assertIn("progress_billings", kinds)

        cancelled = cancel_billing(billing.pk, company=self.company, actor=self.user)
        self.assertEqual(cancelled.status, ProgressBilling.Status.REVERSED)
        kinds_after = [b.get("kind") for b in self._close_blockers()]
        self.assertNotIn("progress_billings", kinds_after)

    def test_draft_billing_can_be_cancelled(self):
        billing = self._billing("BILL-C2")
        cancelled = cancel_billing(billing.pk, company=self.company, actor=self.user)
        self.assertEqual(cancelled.status, ProgressBilling.Status.REVERSED)

    def test_approved_billing_cannot_be_cancelled(self):
        billing = self._billing("BILL-C3")
        submit_billing(billing.pk, company=self.company, actor=self.user)
        approve_billing(billing.pk, company=self.company, actor=self.user)
        with self.assertRaises(ValueError):
            cancel_billing(billing.pk, company=self.company, actor=self.user)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertIsNotNone(billing.journal_entry_id)
