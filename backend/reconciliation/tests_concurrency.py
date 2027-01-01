"""تزامن تخصيصات مطابقة البنك على بند كشف واحد.

بند كشف متبقّيه 1,000 وطلبان متزامنان يخصّص كلٌّ منهما 700 على
قيد دفتري مختلف: قفل المطابقة/البند/القيود يسلّسلهما، فينجح
واحد ويُرفض الثاني، ولا يتجاوز مجموع المخصَّص 1,000 أبدًا.
"""

import calendar
import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.db.models import Sum
from django.test import TransactionTestCase, override_settings

from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import BankReconciliation, StatementLine, StatementMatchAllocation
from .services import add_statement_line, confirm_match_allocations, create_reconciliation


# «النهاردة» مثبتة على آخر يوم في الشهر الحالي: إيصالات التست مؤرَّخة بأيام
# ٥/٢٨ من الشهر الجاري، وفي أول الشهر تكون مستقبلية فيرفضها حارس «لا مستند
# بتاريخ لم يأت بعد». التثبيت لا يغيّر أي رقم متوقع.
_TODAY = datetime.date.today()
_MONTH_END = datetime.date(_TODAY.year, _TODAY.month, calendar.monthrange(_TODAY.year, _TODAY.month)[1])


@override_settings(TEST_TODAY=_MONTH_END)
class MatchAllocationConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.user = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        today = datetime.date.today()
        self.year, self.month = today.year, today.month
        self.end = datetime.date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])
        # قيدا قبض دفتريان 700 لكلٍّ منهما: كل تخصيص صالح من جهة
        # قيده وحده، والتعارض على متبقي بند الكشف (1,000) فقط.
        self.entries = [
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.bank,
                kind="RECEIPT",
                amount=Decimal("700"),
                transaction_date=datetime.date(self.year, self.month, day),
                description=f"قبض {day}",
                created_by=self.user,
            ).journal_entry
            for day in (5, 6)
        ]
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.year,
            month=self.month,
            statement_balance=Decimal("1400"),
            created_by=self.user,
        )
        self.line = add_statement_line(
            recon=self.recon,
            line_date=datetime.date(self.year, self.month, 7),
            description="إيداع بالكشف",
            amount=Decimal("1000"),
            user=self.user,
        )

    def test_concurrent_allocations_one_succeeds_one_refused(self):
        barrier = threading.Barrier(2)
        results = []

        def worker(entry_id):
            try:
                barrier.wait(timeout=30)
                recon = BankReconciliation.objects.get(pk=self.recon.pk)
                line = StatementLine.objects.get(pk=self.line.pk)
                created = confirm_match_allocations(
                    recon=recon,
                    line=line,
                    allocations=[{"journal_entry": entry_id, "amount": "700"}],
                    user=self.user,
                )
                results.append(("ok", created[0].pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(entry.pk,)) for entry in self.entries]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIn("يتجاوز المتبقي من بند الكشف", errs[0][1])

        allocations = StatementMatchAllocation.objects.filter(statement_line=self.line)
        self.assertEqual(allocations.count(), 1)
        total = allocations.aggregate(total=Sum("amount"))["total"]
        self.assertEqual(total, Decimal("700"))
        self.assertLessEqual(total, Decimal("1000"))
