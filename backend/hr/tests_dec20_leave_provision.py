"""مخصص الإجازات (قرار أحمد: الطريقة الشهرية).

الالتزام = قيمة الإجازات السنوية المتراكمة غير المستخدمة (استحقاق × أجر
يوم). يُرحَّل الفرق شهريًا (مدين 6200 / دائن 2120 موسوم [LEAVE-EMP-<id>])،
وأي صرف فعلي (بدل إجازة في تسوية نهاية الخدمة) **يخفّض المخصص بالمدفوع
فعلًا** ولا يُسجَّل مصروفًا ثانيًا.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from hr.models import EndOfServiceSettlement
from hr.services import (
    employee_leave_provision,
    leave_provision_target,
    post_leave_provision,
)
from hr.tests import HrTestBase

AS_OF = datetime.date(2027, 3, 1)


class LeaveProvisionTests(HrTestBase):
    def _employee(self, code="E700", basic="30000", hire="2020-01-01"):
        return super()._employee(code=code, basic=basic, hire=hire)

    def _post_provision(self, as_of=AS_OF):
        return post_leave_provision(self.company, as_of=as_of, actor=self.user)

    def _leave_expense_lines(self):
        return JournalLine.objects.filter(entry__company=self.company, account__code="6200", entry__status="posted")

    def test_monthly_provision_posts_the_accrued_value(self):
        employee = self._employee()
        target = leave_provision_target(employee, AS_OF)
        self.assertGreater(target, Decimal("0"))
        result = self._post_provision()
        self.assertIsNotNone(result["entry_id"])
        self.assertEqual(employee_leave_provision(employee), target)
        # الشهر التالي: الفرق صفر ⇒ لا قيد جديد ولا مضاعفة.
        again = self._post_provision()
        self.assertIsNone(again["entry_id"], again)
        self.assertEqual(employee_leave_provision(employee), target)

    def test_leaving_paid_from_provision_does_not_create_new_expense(self):
        employee = self._employee()
        target = leave_provision_target(employee, AS_OF)
        self._post_provision()
        # 4 أيام من أصل رصيد الموظف: تُدفع من المخصص بقيمتها، بلا مصروف جديد.
        days = Decimal("4")
        created = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": str(AS_OF),
                "reason": "resignation",
                "unused_leave_days": str(days),
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        settlement = EndOfServiceSettlement.objects.get(pk=created.data["id"])
        posted = self.client.post(f"/api/hr/eos-settlements/{settlement.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        per_day = Decimal(str(settlement.salary_snapshot)) / Decimal("30")
        # 4 أيام من المخصص المدفوع + 6 أيام مخصص زائد اتصفّرت عند خروج
        # الموظف (وإلا بقيت على 2120 للأبد) ⇒ الرصيد صفر.
        self.assertEqual(employee_leave_provision(employee), Decimal("0.00"))
        # مفيش مصروف إجازات جديد: مدين المصروف في قيد التسوية = مكافأة
        # نهاية الخدمة وحدها، ومدين المخصص = المدفوع + الزائد المصروف.
        settlement.refresh_from_db()
        entry = settlement.journal_entry
        self.assertIsNotNone(entry)
        lines = list(entry.lines.all())
        expense_debit = sum(line.debit for line in lines if line.account.code == "6200")
        provision_debit = sum(line.debit for line in lines if line.account.code == "2120")
        self.assertEqual(expense_debit, Decimal(str(settlement.eos_amount)))
        self.assertEqual(provision_debit, Decimal(str(target)))
        # أُضيف في المراجعة: دائن التصفير لازم يرجع على 6200 (رد المصروف
        # السابق) لا على أي حساب إيراد آخر — وإلا الربح يبقى أعلى من حقيقته.
        orphan_credit = sum(line.credit for line in lines if line.account.code == "6200")
        self.assertEqual(orphan_credit, (Decimal(str(target)) - per_day * days).quantize(Decimal("0.01")))

    def test_settlement_of_all_accrued_days_zeroes_the_provision(self):
        employee = self._employee(code="E701")
        self._post_provision()
        self.assertGreater(employee_leave_provision(employee), Decimal("0"))
        created = self.client.post(
            "/api/hr/eos-settlements/",
            {"employee": employee.pk, "termination_date": str(AS_OF), "reason": "resignation"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        posted = self.client.post(f"/api/hr/eos-settlements/{created.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(employee_leave_provision(employee), Decimal("0.00"))

    def test_orphan_provision_is_zeroed_even_when_less_leave_is_paid(self):
        """موظف منتهٍ ومخصصه أكبر من البدل المدفوع: الباقي لا يبقى على 2120."""
        employee = self._employee(code="E703")
        target = leave_provision_target(employee, AS_OF)
        self._post_provision()
        created = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": str(AS_OF),
                "reason": "resignation",
                "unused_leave_days": "1",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        posted = self.client.post(f"/api/hr/eos-settlements/{created.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(employee_leave_provision(employee), Decimal("0.00"))
        self.assertGreater(Decimal(str(target)), Decimal("0"))
