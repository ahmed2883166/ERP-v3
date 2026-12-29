"""رسالة رفض تجاوز الكمية تسمّي المستند الحاجز (منخفض — تقرير 26/12).

الحجز مقصود: المستخلص المعتمَد/المدفوع يحجز كميته فلا يُعتمد مستخلصان معًا
فوق كمية المقايسة، وشهادة معتمَدة تحجز كميتها من بند عقد الباطن. (المستخلص
«المقدَّم» غير المعتمَد لا يحجز — قرار ٢٩/١٢: لا توجد حالة REJECTED، فعدّه
كان يحجز الكمية إلى الأبد ويمنع اعتماد مستخلص سليم.) العيب أن
رسالة الرفض كانت تقول «تتجاوز» بلا اسم المستند الذي حجز الباقي، فيبحث
المستخدم عن السبب بلا دليل — وقد يظن أن الكمية المعتمدة كلها من مستند واحد.

هذه التستات تفشل قبل الإصلاح: الرسالة لا تحتوي رقم المستند الحاجز.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from contracting.models import (
    BOQItem,
    BillingLine,
    Contract,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorContract,
    SubcontractorContractLine,
)
from contracting.services import (
    approve_billing,
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    submit_billing,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening

D = Decimal
YEAR = 2026


class BillingQuantityBlockerMessageTests(TestCase):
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

    def _billing(self, number, qty, boq=None):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date(YEAR, 5, 10),
            retention_rate=D("0"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=boq or self.boq, executed_quantity=D(qty), unit_price=D("1000")
        )
        return billing

    def test_rejection_names_the_approved_billing_holding_the_quantity(self):
        # الحاجز هو المستخلص المعتمَد (قاعدة main: «المقدَّم» ليس تنفيذًا).
        held = self._billing("PB-HELD", "90")
        submit_billing(held.pk, company=self.company, actor=self.user)
        approve_billing(held.pk, actor=self.approver, company=self.company)
        fresh = self._billing("PB-NEW", "20")
        with self.assertRaisesMessage(ValueError, "PB-HELD"):
            approve_billing(fresh.pk, actor=self.approver, company=self.company)

    def test_submitted_billing_does_not_hold_the_quantity(self):
        # «المقدَّم» لا يحجز: مستخلص مقدَّم بـ90 لا يمنع اعتماد 20 على بند 100.
        pending = self._billing("PB-PENDING", "90")
        submit_billing(pending.pk, company=self.company, actor=self.user)
        fresh = self._billing("PB-NEW", "20")
        approve_billing(fresh.pk, actor=self.approver, company=self.company)
        fresh.refresh_from_db()
        self.assertEqual(fresh.status, ProgressBilling.Status.APPROVED)

    def test_rejection_message_stays_clear_without_other_holders(self):
        # بند مستقل بلا أي مستند حاجز: الرسالة تفهم بلا أسماء.
        other_boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B2",
            description="حديد",
            unit="طن",
            quantity=D("100"),
            unit_price=D("1000"),
        )
        alone = self._billing("PB-ALONE", "200", boq=other_boq)
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(alone.pk, actor=self.approver, company=self.company)


class CertificateQuantityBlockerMessageTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع باطن")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=D("100000"),
            retention_rate=D("0"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.contract_line = SubcontractorContractLine.objects.create(
            contract=self.contract,
            description="بند باطن",
            unit="م3",
            quantity=D("50"),
            unit_price=D("1000"),
        )

    def _certificate(self, qty):
        return create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D(qty) * D("1000"),
            user=self.user,
            lines=[{"contract_line": self.contract_line, "quantity": D(qty), "unit_price": D("1000")}],
        )

    def test_rejection_names_the_approved_certificate_holding_the_quantity(self):
        first = approve_subcontractor_certificate(self._certificate("41").pk, company=self.company, actor=self.approver)
        self.assertTrue(first.number)
        second = self._certificate("10")
        with self.assertRaisesMessage(ValueError, first.number):
            approve_subcontractor_certificate(second.pk, company=self.company, actor=self.approver)
