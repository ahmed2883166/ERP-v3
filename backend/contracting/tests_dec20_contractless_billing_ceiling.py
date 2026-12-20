"""سقف قيمة العقود يمتد للمستخلص بلا عقد (بند ٦٨ — الشق ب).

العيب: فحص سقف العقد في ``approve_billing`` كان يعمل فقط عندما يكون
المستخلص مربوطًا بعقد؛ مستخلص بلا عقد (مسموح) كان يتجاوز قيمة عقود
المشروع بلا أي حارس — مشروع بعقد 100,000 يقبل مستخلصات بلا عقد بـ120,000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from contracting.models import BillingLine, BOQItem, Contract, Project, ProgressBilling
from contracting.services import approve_billing
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year

D = Decimal
YEAR = 2026


class ContractlessBillingCeilingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع بلا عقد")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد المشروع",
            amount=D("100000"),
            retention_rate=D("0"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=D("200"),
            unit_price=D("1000"),
        )

    def _billing(self, quantity, day):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=None,
            billing_date=datetime.date(YEAR, 5, day),
            retention_rate=D("0"),
            tax_rate=D("0"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D(quantity), unit_price=D("1000")
        )
        return billing

    def test_contractless_billing_within_project_contract_value_is_approved(self):
        approved = approve_billing(self._billing("60", 10).pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.status, ProgressBilling.Status.APPROVED)

    def test_contractless_billing_beyond_project_contract_value_is_refused(self):
        approve_billing(self._billing("60", 10).pk, company=self.company, actor=self.approver)
        with self.assertRaisesMessage(ValueError, "يتجاوز قيمة عقود المشروع"):
            approve_billing(self._billing("50", 20).pk, company=self.company, actor=self.approver)


class ContractRateRetentionTests(TestCase):
    """حارس ٦٩ لا يمس الحساب الصحيح: مستخلص بنسبة العقد يحسب المحجوز كما كان."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع ٥٪")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد ٥٪",
            amount=D("100000"),
            retention_rate=D("5"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=D("100"),
            unit_price=D("1000"),
        )

    def test_five_percent_billing_on_five_percent_contract_withholds_correctly(self):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=datetime.date(YEAR, 5, 10),
            retention_rate=D("5"),
            tax_rate=D("0"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D("100"), unit_price=D("1000")
        )
        approved = approve_billing(billing.pk, company=self.company, actor=self.approver)
        approved.refresh_from_db()
        self.assertEqual(approved.amount, D("100000.00"))
        self.assertEqual(approved.retention_amount, D("5000.00"))
        self.assertEqual(approved.net_amount, D("95000.00"))
