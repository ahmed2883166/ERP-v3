"""إغلاق العهدة بالعجز المحمّل على الموظف (MH-003 / MH-004).

قبل الإصلاح: عهدة 10,000 ومصروف موثّق 7,000 ومرتجع 2,500 تترك 500 معلّقة،
ولا مسار لإقفالها — فتبقى العهدة PARTIALLY_SETTLED وتمنع صرف عهدة جديدة
للموظف نفسه إلى الأبد. الآن يُحمَّل العجز على الموظف ذمةً مدينة (مدين 1155
«عجز عهدة محمَّل على الموظف» / دائن حساب العهدة) بسبب مكتوب إلزامًا، فتُقفل
العهدة ويبقى المبلغ ذمة قائمة على الموظف في 1155 — منفصلة عن 1150 سلف
الموظفين فلا تُظهر تقارير السلف فرقًا بلا تفسير.

كل الأرقام محسوبة يدويًا.
"""

from decimal import Decimal

from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase, gl_balance
from accounting.models import JournalEntry


class CustodyShortageClosureTests(CustodyTestBase):
    def _settle_shortage(self, custody_id, shortage, reason="عجز نقدي غير موثّق", lines=None, returned="0", date=None):
        body = {
            "lines": lines or [],
            "returned_amount": returned,
            "shortage_amount": shortage,
            "shortage_reason": reason,
            "treasury_account": self.cash.pk,
            "settlement_date": date or "2027-01-20",
        }
        return self.client.post(f"/api/custody/custodies/{custody_id}/settle/", body, format="json")

    def test_shortage_in_same_settlement_closes_custody(self):
        """10,000 = 7,000 مصروف + 2,500 مرتجع + 500 عجز ← مغلقة بلا تعليق."""
        data = self._issue(amount="10000")
        resp = self._settle_shortage(data["id"], "500", lines=[self._line("6000", "7000")], returned="2500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["shortage_amount"]), Decimal("500"))
        self.assertEqual(Decimal(resp.data["covered_expense"]), Decimal("7000"))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.remaining_balance, Decimal("0"))
        # حساب العهدة صُفّر، والعجز صار ذمة على الموظف (مدين 1155).
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("500"))
        # الخزينة: 100,000 − 10,000 صرف + 2,500 مرتجع.
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("92500"))
        journal = CustodySettlement.objects.get(pk=resp.data["id"]).expense_journal
        self.assertEqual(journal.status, JournalEntry.Status.POSTED)

    def test_shortage_requires_reason(self):
        data = self._issue(amount="10000")
        resp = self._settle_shortage(data["id"], "500", reason="", lines=[self._line("6000", "9500")])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("shortage_reason", resp.data)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
        self.assertEqual(custody.settlements.count(), 0)

    def test_reason_without_shortage_refused(self):
        data = self._issue(amount="10000")
        resp = self._settle_shortage(data["id"], "0", reason="سبب بلا مبلغ", lines=[self._line("6000", "10000")])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("shortage_amount", resp.data)

    def test_shortage_with_returned_exceeding_remaining_refused(self):
        """2,500 مرتجع + 800 عجز على متبقي 500 ← مرفوض."""
        data = self._issue(amount="10000")
        first = self._settle(data["id"], [self._line("6000", "7000")], returned="2500")
        self.assertEqual(first.status_code, 201, first.content)
        resp = self._settle_shortage(data["id"], "800")
        self.assertEqual(resp.status_code, 400, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.remaining_balance, Decimal("500"))

    def test_second_settlement_closes_partially_settled_custody(self):
        """MH-004: تسوية أولى تترك 500، ثم تسوية عجز تُقفل وتفتح الطريق لعهدة جديدة."""
        data = self._issue(amount="10000")
        first = self._settle(data["id"], [self._line("6000", "7000")], returned="2500")
        self.assertEqual(first.status_code, 201, first.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)
        self.assertEqual(custody.remaining_balance, Decimal("500"))

        resp = self._settle_shortage(data["id"], "500", reason="فرق نقدي عند الجرد")
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.remaining_balance, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("500"))

        # الطريق مفتوح لعهدة جديدة للموظف نفسه.
        second = self._issue(amount="1000", date="2027-02-01")
        self.assertEqual(second["status"], "OPEN")

    def test_pure_shortage_without_expense_lines(self):
        """عهدة 3,000 ضاعت كلها: عجز 3,000 بلا سطور مصروف ولا مرتجع."""
        data = self._issue(amount="3000")
        resp = self._settle_shortage(data["id"], "3000", reason="فقدان كامل")
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))

    def test_reverse_shortage_settlement_restores(self):
        """عكس تسوية العجز يرجع العهدة كما كانت ويُصفّر 1155."""
        data = self._issue(amount="10000")
        first = self._settle(data["id"], [self._line("6000", "7000")], returned="2500")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._settle_shortage(data["id"], "500", reason="فرق نقدي")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("500"))

        resp = self.client.post(
            f"/api/custody/settlements/{second.data['id']}/reverse/",
            {"reversal_date": "2027-01-25"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)
        self.assertEqual(custody.remaining_balance, Decimal("500"))
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("0"))
        # عاد الرصيد المدين المتبقي على حساب العهدة (500 لم يُسوَّ بعد).
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("500"))

    def test_shortage_negative_refused(self):
        data = self._issue(amount="1000")
        resp = self._settle_shortage(data["id"], "-100", lines=[self._line("6000", "500")])
        self.assertEqual(resp.status_code, 400, resp.content)


class CustodyShortageClosedAtIssueDateTests(CustodyTestBase):
    def test_shortage_date_cannot_precede_issue(self):
        data = self._issue(amount="1000", date="2027-02-10")
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/settle/",
            {
                "lines": [],
                "returned_amount": "0",
                "shortage_amount": "1000",
                "shortage_reason": "عجز",
                "treasury_account": self.cash.pk,
                "settlement_date": "2027-01-05",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Custody.objects.get(pk=data["id"]).status, Custody.Status.OPEN)


class CustodyShortagePriorityAndAccountTests(CustodyTestBase):
    """مراجعة 0001: أولوية المصروف الموثّق، وفصل حساب العجز عن سلف الموظفين."""

    def _settle_shortage(self, custody_id, shortage, reason="عجز نقدي", lines=None, returned="0"):
        return self.client.post(
            f"/api/custody/custodies/{custody_id}/settle/",
            {
                "lines": lines or [],
                "returned_amount": returned,
                "shortage_amount": shortage,
                "shortage_reason": reason,
                "treasury_account": self.cash.pk,
                "settlement_date": "2027-01-20",
            },
            format="json",
        )

    def test_shortage_cannot_exceed_leftover_after_documented_expenses(self):
        """عهدة 10,000: مصروف موثّق 9,000 وعجز 1,500 ← مرفوض.

        الصيغة القديمة كانت تخصم العجز أولًا فتغطي 8,500 فقط من المصروف،
        وتحوّل 500 من مصروف موثّق إلى مستحق للموظف — أي عجز أكبر من الحقيقي.
        """
        data = self._issue(amount="10000")
        resp = self._settle_shortage(data["id"], "1500", lines=[self._line("6000", "9000")])
        self.assertEqual(resp.status_code, 400, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
        self.assertEqual(custody.settlements.count(), 0)

    def test_shortage_within_leftover_closes_and_keeps_expenses_covered(self):
        """عهدة 10,000: مصروف موثّق 9,000 + عجز 1,000 ← المصروف مغطى كاملًا."""
        data = self._issue(amount="10000")
        resp = self._settle_shortage(data["id"], "1000", lines=[self._line("6000", "9000")])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["covered_expense"]), Decimal("9000"))
        self.assertEqual(Decimal(resp.data["payable_amount"]), Decimal("0"))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.remaining_balance, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("1000"))

    def test_shortage_does_not_touch_employee_loan_account(self):
        """عجز العهدة على 1155؛ حساب السلف 1150 يبقى صفرًا فتقرير السلف نظيف."""
        data = self._issue(amount="3000")
        resp = self._settle_shortage(data["id"], "3000", reason="فقدان كامل")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(gl_balance(self.company, "1155"), Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "1150"), Decimal("0"))
