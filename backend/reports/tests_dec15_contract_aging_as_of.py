"""أعمار ذمم المقاولات بتاريخ التقرير: التحصيل والإفراج بعد التاريخ لا يُخصمان.

مستخلص 1 فبراير صافي 72,000 → تقرير بتاريخ 3 فبراير = 72,000، وتحصيل
50,000 في 5 فبراير لا يخصم منه شيئًا (كان يطلع 22,000).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from contracting.models import BOQItem, BillingLine, Contract, ProgressBilling, Project
from contracting.services import approve_billing, collect_billing
from contracting.tests import make_company
from core.models import User
from partners.services import create_customer_with_opening
from reports.services import _contracting_open_items
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


class ContractAgingAsOfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج", client=self.customer, status="ACTIVE"
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number="C-AG",
            title="عقد",
            amount=D("200000"),
            retention_rate=D("0"),
            status="ACTIVE",
        )
        boq = BOQItem.objects.create(
            company=self.company,
            project=project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=D("100"),
            unit_price=D("1000"),
        )
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            number="PB-AG",
            billing_date=datetime.date(YEAR, 2, 1),
            retention_rate=D("0"),
        )
        BillingLine.objects.create(billing=billing, boq_item=boq, executed_quantity=D("72"), unit_price=D("1000"))
        self.billing = approve_billing(billing.pk, actor=self.approver, company=self.company)
        self.assertEqual(self.billing.net_amount, D("72000.00"))

    def _due(self, as_of):
        rows = _contracting_open_items(self.company, as_of)
        return sum((D(str(row["amount"])) for row in rows if row["label"] == self.billing.number), D("0"))

    def test_collection_after_the_report_date_is_not_deducted(self):
        self.assertEqual(self._due(datetime.date(YEAR, 2, 3)), D("72000.00"))
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=self.billing,
            treasury_account=self.cash,
            collection_date=datetime.date(YEAR, 2, 5),
            amount=D("50000"),
            user=self.user,
        )
        # تقرير 3 فبراير كما كان، وتقرير 6 فبراير يخصم التحصيل.
        self.assertEqual(self._due(datetime.date(YEAR, 2, 3)), D("72000.00"))
        self.assertEqual(self._due(datetime.date(YEAR, 2, 6)), D("22000.00"))
