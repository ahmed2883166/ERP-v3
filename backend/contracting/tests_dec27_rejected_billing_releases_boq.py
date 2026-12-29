"""بند منخفض ٧ — مستخلص مرفوض في الاعتماد يظل حاجزًا لكمية المقايسة.

`ProgressBilling.Status` فيه DRAFT/SUBMITTED/APPROVED/PAID/REVERSED — لا
حالة REJECTED. فمستخلص تجاوز الكمية يُرفض عند الاعتماد (ValueError) ويبقى
SUBMITTED، و`_executed_qty_other` كان يعدّ SUBMITTED ضمن «المنفَّذ»، فيحجز
كمية المقايسة إلى الأبد ويمنع اعتماد مستخلص سليم.

الكمية المنفَّذة = أعمال معتمَدة فقط (APPROVED/PAID). الاعتماد نفسه متسلسل
بقفل العقد، فحارس التجاوز بين مستخلصين لا يعتمد على عدّ «المقدَّم».
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from contracting.models import BOQItem, BillingLine, Contract, ProgressBilling, Project
from contracting.services import approve_billing, submit_billing
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening

D = Decimal
YEAR = 2026


class RejectedBillingReleasesQuantityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="مشروع", client=self.customer, status=Project.Status.ACTIVE
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=D("100000"),
            retention_rate=D("0"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=D("100"),
            unit_price=D("1000"),
        )

    def _billing(self, number, qty):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date(YEAR, 5, 10),
            retention_rate=D("0"),
        )
        BillingLine.objects.create(billing=billing, boq_item=self.boq, executed_quantity=D(qty), unit_price=D("1000"))
        return billing

    def test_rejected_billing_does_not_hold_the_boq_quantity(self):
        over = self._billing("PB-OVER", "101")
        submit_billing(over.pk, company=self.company, actor=self.user)
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(over.pk, actor=self.approver, company=self.company)
        over.refresh_from_db()
        self.assertEqual(over.status, ProgressBilling.Status.SUBMITTED)

        valid = self._billing("PB-OK", "10")
        approve_billing(valid.pk, actor=self.approver, company=self.company)
        valid.refresh_from_db()
        self.assertEqual(valid.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(valid.amount, D("10000.00"))

    def test_two_approved_billings_still_cannot_exceed_the_boq(self):
        """حرس ضد التراجع: الحارس بين المستخلصات المعتمدة قائم."""
        first = self._billing("PB-60A", "60")
        approve_billing(first.pk, actor=self.approver, company=self.company)
        second = self._billing("PB-60B", "60")
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(second.pk, actor=self.approver, company=self.company)
