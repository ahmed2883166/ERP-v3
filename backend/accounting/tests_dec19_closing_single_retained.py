"""قيد الإقفال: سطر أرباح مرحلة واحد لكل فرع (L-001).

قبل الإصلاح كان القيد يضيف سطر أرباح مرحلة (3200) مقابل كل صف P&L، أي
سطر لكل (حساب، فرع) — شركة بعشرين حساب نتيجة تُنتج عشرين سطرًا متقابلًا
على 3200 في قيد واحد، فتظهر حركة الأرباح المرحلة سطورًا متكررة في القيد
وفي كشف حركة الحساب. الأرقام كانت صحيحة (مجموعها صافٍ واحد)، والعيب في
العرض وحجم القيد.

القاعدة بعد الإصلاح:
- كل حساب إيراد/مصروف يُصفَّر بسطر واحد كما كان.
- الأرباح المرحلة تُجمَّع بالفرع: سطر واحد لكل فرع، بمبلغ صافي ربح ذلك
  الفرع — نسبة الأرباح المرحلة لفرعها تبقى كما هي (ميزانية الفرع).
- فرع صافي أرباحه المرحلة صفر لا يأخذ سطرًا بمبلغ صفر.
- القيد يظل متوازنًا، ومجموع الأرباح المرحلة = صافي ربح السنة، وإعادة
  الفتح تستعيد أرصدة P&L.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, preview_close, reopen_fiscal_year
from accounting.services import post_journal, trial_balance
from accounting.tests import make_company
from core.models import Branch
from core.services import create_fiscal_year
from reports.services import balance_sheet, income_statement

RET = "3200"


def _post(company, branch, date, revenue_lines, expense_lines):
    """قيد إيراد (مدين نقدية) وقيد مصروف (دائن نقدية)، كلٌّ على فرعه."""
    for code, amount in revenue_lines:
        post_journal(
            company=company,
            entry_date=date,
            description="إيراد اختبار",
            branch=branch,
            lines=[
                {"account": "1000", "debit": Decimal(amount)},
                {"account": code, "credit": Decimal(amount)},
            ],
        )
    for code, amount in expense_lines:
        post_journal(
            company=company,
            entry_date=date,
            description="مصروف اختبار",
            branch=branch,
            lines=[
                {"account": code, "debit": Decimal(amount)},
                {"account": "1000", "credit": Decimal(amount)},
            ],
        )


def _tb(company, branch=None):
    data = trial_balance(
        company,
        date_from=datetime.date(2024, 1, 1),
        date_to=datetime.date(2024, 12, 31),
        branch=branch,
    )
    return {r["code"]: Decimal(r["balance"]) for r in data["rows"]}


class SingleRetainedLineTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)
        self.june = datetime.date(2024, 6, 15)
        self.branch_a = self.company.branches.filter(is_main=True).first()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع B")

    def _retained_lines(self, entry):
        return [line for line in entry.lines.all() if line.account.code == RET]

    def test_one_retained_line_per_branch_not_per_account(self):
        # الفرع A: إيرادان ومصروفان (أربعة حسابات نتيجة) — كان يأخذ
        # أربعة سطور أرباح مرحلة. الفرع B: حساب واحد.
        _post(
            self.company,
            self.branch_a,
            self.june,
            [("4000", "100000"), ("4100", "20000")],
            [("5000", "30000"), ("6000", "10000")],
        )
        _post(self.company, self.branch_b, self.june, [("4000", "50000")], [])
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)

        retained = self._retained_lines(entry)
        self.assertEqual(len(retained), 2, [(l.branch_id, l.debit, l.credit) for l in retained])
        by_branch = {line.branch_id: (line.debit, line.credit) for line in retained}
        # A: 120000 إيراد − 40000 مصروف = 80000 دائن.
        self.assertEqual(by_branch[self.branch_a.pk], (Decimal("0"), Decimal("80000")))
        self.assertEqual(by_branch[self.branch_b.pk], (Decimal("0"), Decimal("50000")))

        # القيد متوازن، وكل حساب نتيجة مصفَّر على مستوى الشركة وفرعه.
        debit = sum((l.debit for l in entry.lines.all()), Decimal("0"))
        credit = sum((l.credit for l in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)
        for code in ("4000", "4100", "5000", "6000"):
            self.assertEqual(_tb(self.company).get(code, Decimal("0")), Decimal("0"), code)
        for branch in (self.branch_a, self.branch_b):
            for code in ("4000", "4100", "5000", "6000"):
                self.assertEqual(_tb(self.company, branch).get(code, Decimal("0")), Decimal("0"), (branch.name, code))

        # مجموع الأرباح المرحلة = صافي ربح السنة (130000)، وموزَّع على فرعيه.
        self.assertEqual(_tb(self.company).get(RET), Decimal("-130000"))
        self.assertEqual(_tb(self.company, self.branch_a).get(RET), Decimal("-80000"))
        self.assertEqual(_tb(self.company, self.branch_b).get(RET), Decimal("-50000"))

    def test_preview_lines_equal_posted_entry_lines(self):
        """المعاينة تعرض نفس سطور القيد الذي سيُرحَّل — نفس الحساب والفرع والجانب."""
        _post(self.company, self.branch_a, self.june, [("4000", "100000"), ("4100", "20000")], [("5000", "30000")])
        _post(self.company, self.branch_b, self.june, [("4000", "10000")], [("6000", "25000")])
        preview = preview_close(self.company, self.fy)
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)

        preview_lines = [
            (line["code"], line["branch_id"], Decimal(line["debit"]), Decimal(line["credit"]))
            for line in preview["closing_lines"]
        ]
        entry_lines = [(line.account.code, line.branch_id, line.debit, line.credit) for line in entry.lines.all()]
        self.assertEqual(preview_lines, entry_lines)
        # المعاينة والقيد: سطر أرباح مرحلة واحد لكل فرع (فرعان)، والربح
        # والخسارة بجانبيهما الصحيحين.
        retained = [line for line in preview_lines if line[0] == RET]
        self.assertEqual(len(retained), 2)
        by_branch = {line[1]: (line[2], line[3]) for line in retained}
        self.assertEqual(by_branch[self.branch_a.pk], (Decimal("0"), Decimal("90000")))
        self.assertEqual(by_branch[self.branch_b.pk], (Decimal("15000"), Decimal("0")))
        self.assertEqual(Decimal(preview["total_debit"]), Decimal(preview["total_credit"]))
        self.assertEqual(Decimal(preview["total_debit"]), sum((l[2] for l in preview_lines), Decimal("0")))

    def test_profit_and_loss_branches_carry_opposite_signs(self):
        """فرع رابح وفرع خاسر في نفس السنة: كل واحد بسطر 3200 بجانبه الصحيح."""
        _post(self.company, self.branch_a, self.june, [("4000", "60000")], [])
        _post(self.company, self.branch_b, self.june, [("4000", "5000")], [("6000", "20000")])
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        retained = {line.branch_id: line for line in self._retained_lines(entry)}
        self.assertEqual(set(retained), {self.branch_a.pk, self.branch_b.pk})
        # الرابح: دائن 60000. الخاسر: مدين 15000.
        self.assertEqual(
            (retained[self.branch_a.pk].debit, retained[self.branch_a.pk].credit), (Decimal("0"), Decimal("60000"))
        )
        self.assertEqual(
            (retained[self.branch_b.pk].debit, retained[self.branch_b.pk].credit), (Decimal("15000"), Decimal("0"))
        )
        # الأرباح المرحلة على مستوى الشركة = 45000 دائن (60000 − 15000)،
        # وميزانية كل فرع متوازنة بعد الإقفال.
        self.assertEqual(_tb(self.company).get(RET), Decimal("-45000"))
        self.assertEqual(_tb(self.company, self.branch_a).get(RET), Decimal("-60000"))
        self.assertEqual(_tb(self.company, self.branch_b).get(RET), Decimal("15000"))
        for branch in (self.branch_a, self.branch_b):
            data = balance_sheet(self.company, as_of_date=datetime.date(2024, 12, 31), branch=branch)
            self.assertTrue(data["balanced"], (branch.name, data["difference"]))

    def test_many_accounts_single_branch_yield_one_retained_line(self):
        _post(
            self.company,
            self.branch_a,
            self.june,
            [("4000", "90000"), ("4100", "10000"), ("4200", "5000")],
            [("5000", "40000"), ("6000", "20000")],
        )
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        retained = self._retained_lines(entry)
        self.assertEqual(len(retained), 1)
        self.assertEqual((retained[0].debit, retained[0].credit), (Decimal("0"), Decimal("45000")))
        # 5 حسابات نتيجة + سطر أرباح مرحلة واحد.
        self.assertEqual(entry.lines.count(), 6)

    def test_zero_net_branch_gets_no_retained_line(self):
        _post(self.company, self.branch_a, self.june, [("4000", "70000")], [("6000", "20000")])
        # الفرع B: إيراد = مصروف، صافي صفر.
        _post(self.company, self.branch_b, self.june, [("4000", "1000")], [("6000", "1000")])
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        retained = self._retained_lines(entry)
        self.assertEqual([line.branch_id for line in retained], [self.branch_a.pk])
        self.assertEqual(retained[0].credit, Decimal("50000"))
        # لا سطر بمبلغ صفر في القيد، والقيد يظل متوازنًا.
        self.assertFalse([l for l in entry.lines.all() if l.debit == 0 and l.credit == 0])
        debit = sum((l.debit for l in entry.lines.all()), Decimal("0"))
        credit = sum((l.credit for l in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)

    def test_reverse_balance_expense_still_aggregates_per_branch(self):
        # مصروف دائن (استرداد أكبر من المصروف): يُقفل بقلب الجانب، ويُجمَّع
        # مع بقية حسابات فرعه في سطر أرباح مرحلة واحد.
        _post(self.company, self.branch_a, self.june, [("4000", "10000")], [("6000", "4000")])
        post_journal(
            company=self.company,
            entry_date=self.june,
            description="استرداد مصروف",
            branch=self.branch_a,
            lines=[
                {"account": "1000", "debit": Decimal("6000")},
                {"account": "6000", "credit": Decimal("6000")},
            ],
        )
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        retained = self._retained_lines(entry)
        self.assertEqual(len(retained), 1)
        # صافي الفرع: 10000 إيراد + 2000 مصروف عكسي (دائن) = 12000 ربح.
        self.assertEqual((retained[0].debit, retained[0].credit), (Decimal("0"), Decimal("12000")))
        self.assertEqual(_tb(self.company).get("6000", Decimal("0")), Decimal("0"))
        debit = sum((l.debit for l in entry.lines.all()), Decimal("0"))
        credit = sum((l.credit for l in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)

    def test_reports_unchanged_and_reopen_restores_pl(self):
        _post(self.company, self.branch_a, self.june, [("4000", "100000")], [("6000", "40000")])
        _post(self.company, self.branch_b, self.june, [("4100", "30000")], [("5000", "10000")])
        prev = preview_close(self.company, self.fy)
        net = Decimal(prev["net_profit"])
        _fy, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        self.assertEqual(net, Decimal("80000"))

        bs = balance_sheet(self.company, as_of_date=datetime.date(2024, 12, 31))
        # الميزانية بعد الإقفال: صافي الدخل في 3200 (الأرباح المرحلة)،
        # ونتيجة الفترة في الميزانية صفر لأن قيود الإقفال داخلة فيها.
        self.assertTrue(bs["balanced"], bs["difference"])
        self.assertEqual(Decimal(str(bs["net_income"])), Decimal("0"))
        self.assertEqual(Decimal(str(bs["total_equity"])), Decimal("80000"))
        inc = income_statement(self.company, date_from=datetime.date(2024, 1, 1), date_to=datetime.date(2024, 12, 31))
        # قائمة الدخل تستبعد قيود الإقفال فلا تُصفَّر بعد الإقفال.
        self.assertEqual(Decimal(str(inc["net_income"])), Decimal("80000"))

        # إعادة الفتح تعكس القيد وتستعيد أرصدة الإيراد والمصروف كما كانت.
        reopen_fiscal_year(self.company, self.fy, user=self.user)
        tb = _tb(self.company)
        self.assertEqual(tb.get("4000"), Decimal("-100000"))
        self.assertEqual(tb.get("4100"), Decimal("-30000"))
        self.assertEqual(tb.get("6000"), Decimal("40000"))
        self.assertEqual(tb.get("5000"), Decimal("10000"))
        self.assertEqual(tb.get(RET, Decimal("0")), Decimal("0"))
