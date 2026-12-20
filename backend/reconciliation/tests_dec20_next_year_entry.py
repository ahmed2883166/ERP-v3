"""صف ٤٠ — التحقق بالأرقام: قيد السنة التانية لا يترك معلّقًا وهميًا.

السيناريو من التقرير: مطابقة سنة كاملة، ثم قيد ٥٠٠ على حساب البنك بتاريخ
السنة التانية، ثم مطابقة السنة التانية. النتيجة على الكود الحالي: القيد
يظهر بندًا دفتريًا في سنته، يُطابَق ببند الكشف، وتُكتمل المطابقة بفرق صفر،
ولا يبقى أي معلّق مرحّل للفترة التالية — يعني الحالة الموصوفة غير قابلة
للإنتاج بالمسار الطبيعي، والحارس الموجود (`_assert_reconciliation_period_not_closed`)
يمنع الطريق الخطر: ترحيل بتاريخ قبل أو داخل شهر مطابقة مكتملة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from modules.tests import make_company
from treasury.models import TreasuryAccount

from .services import (
    add_statement_line,
    book_items,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    match_statement_line,
)


class Item40ReproductionTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك صف ٤٠",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def _recon(self, year, month, balance="0"):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            created_by=self.user,
        )

    def _fee_entry(self, day, amount="500"):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="رسوم بنكية",
            lines=[
                {"account": get_account(self.company, "6000"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.bank.account, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_entry_dated_in_next_year_after_completed_year(self):
        # ١) سنة ٢٠٢٥ تُطابَق وتُكتمل (بلا حركة).
        y2025 = self._recon(2025, 12, "0")
        complete_reconciliation(y2025, user=self.user)
        # ٢) قيد ٥٠٠ بتاريخ السنة التانية.
        entry = self._fee_entry(datetime.date(2026, 1, 5))
        # ٣) مطابقة ٢٠٢٦/١: القيد يظهر بندًا دفتريًا.
        y2026 = self._recon(2026, 1, "-500")
        summary = compute_summary(y2026)
        rows = [(i["entry_id"], i["amount"], i["unmatched_amount"]) for i in summary["book_items"]]
        self.assertIn((entry.pk, Decimal("-500.00"), Decimal("-500.00")), rows)
        # ٤) بند كشف بنفس المبلغ يطابقه ويُكمل.
        line = add_statement_line(
            recon=y2026,
            line_date=datetime.date(2026, 1, 5),
            description="رسوم",
            amount=Decimal("-500"),
            user=self.user,
        )
        match_statement_line(recon=y2026, line=line, journal_entry=entry, user=self.user)
        y2026 = complete_reconciliation(y2026, user=self.user)
        self.assertEqual(Decimal(y2026.difference), Decimal("0"))
        # ٥) لا معلّق متبقٍّ في ٢٠٢٦ بعد الإكمال.
        later = self._recon(2026, 2, "-500")
        carried = [i for i in book_items(self.company, self.bank, later.period_start, later.period_end)]
        self.assertEqual(carried, [])
