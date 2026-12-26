"""إطفاء إيراد مقدم شامل الضريبة: تقسيم الصافي بعد الضريبة لا الإجمالي.

مراجعة ٢٦ ديسمبر ٢٠٢٦ (بند عالٍ في موديول الخدمات): عقد سنوي 41,040 شاملة
ضريبة 14%، الصافي 36,000 التزامًا في 2140 والضريبة 5,040 مستحقة في 2100 يوم
القبض. جدول الإطفاء كان يقسم الإجمالي (41,040 ÷ 12 = 3,420) فيعترف بالضريبة
إيرادًا مرة ثانية بعد استحقاقها، ويستنزف 2140 بمعدل الإجمالي فيبقى 1,800، ثم
يُرفض السطران 11 و12 بحارس «الالتزام الصافي المتبقي» — فيبقى الالتزام عالقًا
بلا مسار ترحيل ويُحجب إقفال السنة.

المطلوب: مجموع الإطفاء = الصافي بعد الضريبة، ولا شهر عالق، و2140 يتصفّر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import effective_journal_lines, get_account, post_journal
from core.models import FiscalYear, Period
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvanceScheduleLine
from retail.services import (
    create_customer_advance,
    due_advance_schedule_lines,
    post_advance_schedule_line,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class AdvanceScheduleTaxInclusiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل عقد سنوي", opening_balance=0)
        cls.year = 2025
        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company,
            name=str(cls.year),
            start_date=datetime.date(cls.year, 1, 1),
            end_date=datetime.date(cls.year, 12, 31),
        )
        for month in range(1, 13):
            start = datetime.date(cls.year, month, 1)
            end = datetime.date(cls.year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
            Period.objects.create(
                fiscal_year=cls.fiscal_year,
                name=f"{cls.year}-{month:02d}",
                start_date=start,
                end_date=end,
            )
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق الخدمات",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )
        post_journal(
            company=cls.company,
            entry_date=datetime.date(cls.year, 1, 1),
            description="رصيد نقدي افتتاحي",
            lines=[
                {"account": get_account(cls.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            branch=cls.branch,
        )

    def _annual_advance(self, amount="41040", rate="14"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=Decimal(amount),
            advance_date=datetime.date(self.year, 1, 1),
            tax_rate=Decimal(rate),
            service_start_date=datetime.date(self.year, 1, 1),
            service_months=12,
            created_by=self.user,
        )

    def test_schedule_splits_net_of_tax(self):
        advance = self._annual_advance()
        self.assertEqual(advance.tax_amount, Decimal("5040.00"))
        self.assertEqual(advance.net_amount, Decimal("36000.00"))

        lines = list(advance.schedule_lines.order_by("sequence"))
        self.assertEqual(len(lines), 12)
        self.assertEqual(
            sum(line.amount for line in lines),
            Decimal("36000.00"),
            "مجموع الإطفاء = الصافي بعد الضريبة لا الإجمالي",
        )
        self.assertEqual(lines[0].amount, Decimal("3000.00"), "الشهر = الصافي ÷ ١٢")
        self.assertTrue(all(line.amount == Decimal("3000.00") for line in lines))

    def test_full_year_posts_and_clears_liability(self):
        advance = self._annual_advance()
        for line in advance.schedule_lines.order_by("sequence"):
            post_advance_schedule_line(line, created_by=self.user)

        advance.refresh_from_db()
        lines = advance.schedule_lines.all()
        self.assertTrue(
            all(line.status == CustomerAdvanceScheduleLine.Status.POSTED for line in lines),
            "لا سطر عالق في نهاية السنة",
        )
        self.assertEqual(advance.recognized_amount, Decimal("36000.00"), "إيراد السنة = الصافي")
        self.assertEqual(_balance(self.company, "4000"), Decimal("-36000.00"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("0"), "الالتزام يتصفّر بنهاية المدة")
        self.assertEqual(_balance(self.company, "2100"), Decimal("-5040.00"), "الضريبة استحقت مرة واحدة يوم القبض")

        due = due_advance_schedule_lines(self.company, self.fiscal_year.end_date)
        self.assertEqual(len(due), 0, "لا سطر مستحق غير مرحّل آخر السنة")
        blockers = [b for b in pre_close_check(self.company, self.fiscal_year) if b["kind"] == "advance_schedule_due"]
        self.assertEqual(blockers, [], "إقفال السنة غير محجوب بسطور إطفاء عالقة")

    def test_rounding_last_line_absorbs_and_posts(self):
        advance = self._annual_advance(amount="10000")
        self.assertEqual(advance.net_amount, Decimal("8771.93"))
        lines = list(advance.schedule_lines.order_by("sequence"))
        self.assertEqual(sum(line.amount for line in lines), Decimal("8771.93"), "لا يضيع قرش ولا يزيد")
        for line in lines:
            self.assertGreater(line.amount, Decimal("0"))
            post_advance_schedule_line(line, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("8771.93"))
        self.assertEqual(_balance(self.company, "2140"), Decimal("0"))
