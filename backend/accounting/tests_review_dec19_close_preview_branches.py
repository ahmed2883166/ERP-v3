"""معاينة الإقفال يجب أن تكون صورة القيد الفعلي — لا نسخة ثانية من المنطق.

الادعاء (مراجعة ١٩ ديسمبر): `preview_close` تُظهر سطر «الأرباح المرحلة»
(3200) واحدًا بـ`branch_id=None`، بينما `close_fiscal_year` يُنشئ سطر أرباح
مرحلة **لكل فرع** بصافي فرعه. الإجماليات متوازنة في الحالتين، فتفاصيل
المعاينة كانت تخالف الترحيل الحقيقي في أي شركة بأكثر من فرع.

الإصلاح: الاثنان يُبنيان من `_closing_line_specs` نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, preview_close
from accounting.services import post_journal
from accounting.tests import make_company
from audit.models import AuditLog
from core.models import Branch
from core.services import create_fiscal_year

CENT = Decimal("0.01")


class ClosePreviewMatchesEntryTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.main = self.company.branches.filter(is_main=True).first()
        self.second = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.fy = create_fiscal_year(self.company, 2024)

    def _pl(self, branch, revenue="0", expense="0"):
        """إيراد على 4000 مقابل ذمة 1100، ومصروف على 6000 مقابل مستحق 2100."""
        if revenue != "0":
            post_journal(
                company=self.company,
                entry_date=datetime.date(2024, 6, 15),
                description="إيراد اختبار",
                branch=branch,
                lines=[
                    {"account": "1100", "debit": Decimal(revenue)},
                    {"account": "4000", "credit": Decimal(revenue)},
                ],
            )
        if expense != "0":
            post_journal(
                company=self.company,
                entry_date=datetime.date(2024, 6, 20),
                description="مصروف اختبار",
                branch=branch,
                lines=[
                    {"account": "6000", "debit": Decimal(expense)},
                    {"account": "2100", "credit": Decimal(expense)},
                ],
            )

    @staticmethod
    def _key(code, branch_id, debit, credit):
        return (code, branch_id, Decimal(debit).quantize(CENT), Decimal(credit).quantize(CENT))

    def test_preview_lines_match_closing_entry_per_branch(self):
        # الفرع الرئيسي: ربح 6,000 — الفرع الثاني: ربح 5,000 ⇒ صافي 11,000.
        self._pl(self.main, revenue="10000", expense="4000")
        self._pl(self.second, revenue="6000", expense="1000")

        preview = preview_close(self.company, self.fy)
        _, entry = close_fiscal_year(self.company, self.fy, user=self.user)
        self.assertIsNotNone(entry)

        preview_lines = sorted(
            self._key(line["code"], line["branch_id"], line["debit"], line["credit"])
            for line in preview["closing_lines"]
        )
        entry_lines = sorted(
            self._key(line.account.code, line.branch_id, line.debit, line.credit) for line in entry.lines.all()
        )
        # المعاينة والقيد سطر بسطر: نفس الحساب، نفس الفرع، نفس المبلغ.
        self.assertEqual(preview_lines, entry_lines)

        # المعاينة متوازنة بنفسها كما القيد.
        self.assertEqual(Decimal(preview["total_debit"]), Decimal(preview["total_credit"]))
        debits = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credits = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debits, credits)

        # سطر أرباح مرحلة لكل فرع بصافي فرعه — لا سطر واحد بلا فرع.
        retained = {
            line["branch_id"]: Decimal(line["credit"]) - Decimal(line["debit"])
            for line in preview["closing_lines"]
            if line["code"] == "3200"
        }
        self.assertEqual(
            retained,
            {self.main.pk: Decimal("6000.00"), self.second.pk: Decimal("5000.00")},
        )
        self.assertNotIn(None, retained)

        # سجل التدقيق يسجّل صافي الشركة (11,000) لا صافي آخر فرع: حلقة
        # سطر الأرباح المرحلة كانت تُعيد استخدام اسم `net` فتطمس الإجمالي.
        log = AuditLog.objects.filter(company=self.company, action="close").order_by("-id").first()
        self.assertEqual(Decimal(log.details["net_profit"]), Decimal("11000.00"))
