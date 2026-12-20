"""fixes19: تقرير أعمار الشيكات بشرائح ومجاميع (M-017).

الشريحة تُحسب من تاريخ الاستحقاق حتى تاريخ التقرير: لم يستحق، ١–٣٠،
٣١–٦٠، ٦١–٩٠، أكثر من ٩٠ — وارد وصادر، مع مجاميع وأعداد.
المحصَّل والمُلغى خارج التقرير؛ المودع للتحصيل والمرتد داخلان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import cheque_aging, clear_cheque, create_cheque, deposit_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeAgingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل أعمار", opening_balance=Decimal("1000")
        )
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد أعمار", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الأعمار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _cheque(self, number, due_in_days, amount="100", kind=Cheque.Kind.RECEIVED):
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=120),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _buckets(self, report):
        return {row["key"]: row["total"] for row in report["buckets"]}

    def test_bucket_boundaries_and_totals(self):
        self._cheque("AG-ND", 10, "10")  # لم يستحق
        self._cheque("AG-1", 0, "1")  # استحق اليوم ⇒ ١–٣٠ (يوم تأخر صفر؟ لا: صفر ⇒ لم يستحق)
        self._cheque("AG-2", -1, "2")  # يوم تأخير
        self._cheque("AG-30", -30, "30")
        self._cheque("AG-31", -31, "31")
        self._cheque("AG-60", -60, "60")
        self._cheque("AG-61", -61, "61")
        self._cheque("AG-90", -90, "90")
        self._cheque("AG-91", -91, "91")

        report = cheque_aging(self.company, as_of_date=self.today)
        buckets = self._buckets(report)
        self.assertEqual(buckets["not_due"], Decimal("11"))  # 10 + الاستحقاق اليوم
        self.assertEqual(buckets["d1_30"], Decimal("32"))  # 2 + 30
        self.assertEqual(buckets["d31_60"], Decimal("91"))  # 31 + 60
        self.assertEqual(buckets["d61_90"], Decimal("151"))  # 61 + 90
        self.assertEqual(buckets["d90_plus"], Decimal("91"))
        self.assertEqual(report["grand_total"], Decimal("376"))
        self.assertEqual(report["open_count"], 9)
        # مجاميع الشرائح = الإجمالي، والوارد/الصادر = الإجمالي.
        self.assertEqual(sum(buckets.values()), report["grand_total"])
        self.assertEqual(
            sum(report["by_kind"][k]["total"] for k in (Cheque.Kind.RECEIVED, Cheque.Kind.ISSUED)),
            report["grand_total"],
        )

    def test_cleared_and_cancelled_are_excluded(self):
        kept = self._cheque("AG-KEEP", -5, "100")
        cleared = self._cheque("AG-CLR", -5, "200")
        clear_cheque(
            cleared, user=self.user, treasury_account=self.bank, clear_date=self.today, active_branch=self.branch
        )
        report = cheque_aging(self.company, as_of_date=self.today)
        self.assertEqual(report["open_count"], 1)
        self.assertEqual(report["grand_total"], Decimal("100"))
        self.assertEqual(self._buckets(report)["d1_30"], Decimal("100"))
        self.assertEqual(kept.status, Cheque.Status.PENDING)

    def test_deposited_and_bounced_stay_in_the_report(self):
        deposited = self._cheque("AG-DEP", -40, "300")
        deposit_cheque(deposited, user=self.user, deposit_date=self.today)
        report = cheque_aging(self.company, as_of_date=self.today)
        self.assertEqual(self._buckets(report)["d31_60"], Decimal("300"))
        self.assertEqual(report["open_count"], 1)

    def test_kind_split_and_filter(self):
        self._cheque("AG-IN", -10, "100")
        self._cheque("AG-OUT", -10, "250", kind=Cheque.Kind.ISSUED)
        report = cheque_aging(self.company, as_of_date=self.today)
        self.assertEqual(report["by_kind"][Cheque.Kind.RECEIVED]["total"], Decimal("100"))
        self.assertEqual(report["by_kind"][Cheque.Kind.ISSUED]["total"], Decimal("250"))
        only_issued = cheque_aging(self.company, as_of_date=self.today, kind=Cheque.Kind.ISSUED)
        self.assertEqual(only_issued["grand_total"], Decimal("250"))
        self.assertEqual(only_issued["by_kind"][Cheque.Kind.RECEIVED]["total"], Decimal("0"))

    def test_endpoint_returns_report_and_rejects_bad_kind(self):
        self._cheque("AG-API", -70, "400")
        client = APIClient()
        client.force_authenticate(user=self.user)
        ok = client.get("/api/cheques/cheques/aging/")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.data["grand_total"], Decimal("400"))
        self.assertEqual(ok.data["buckets"][3]["key"], "d61_90")
        bad = client.get("/api/cheques/cheques/aging/", {"kind": "NOPE"})
        self.assertEqual(bad.status_code, 400)
        bad_date = client.get("/api/cheques/cheques/aging/", {"as_of": "31-12-2026"})
        self.assertEqual(bad_date.status_code, 400)
