"""بند ٢/١٤ — زكاة الدفاتر والسداد (تقرير ١٧ ديسمبر).

أ) الوعاء من الدفاتر كان يقرأ حقوق الملكية وحدها، وربح السنة الجارية لا
   يجلس فيها إلا بعد الإقفال — فيتجاهله الوعاء كله.
ب) السداد كان بتاريخ اليوم دائمًا وبالمبلغ كاملًا، فلا سداد جزئي ولا
   بتاريخ فعلي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat, zakat_components_from_books, zakat_paid_total
from treasury.models import TreasuryAccount

TODAY = datetime.date.today()


class ZakatBooksAndPartialPaymentTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.approver = User.objects.create_user(
            username="approver", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )
        # رأس المال 100,000 + إيراد 10,000 غير مقفل (لم تُقفل السنة).
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 2),
            description="رأس المال",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 1),
            description="إيراد غير مقفل",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            created_by=self.user,
        )

    def test_components_include_unclosed_profit(self):
        parts = zakat_components_from_books(self.company, datetime.date(2026, 11, 30))
        self.assertEqual(parts["unclosed_profit"], Decimal("10000"))
        self.assertEqual(parts["equity"], Decimal("110000"))

    def _return(self):
        obj = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("110000"),
            long_term_liabilities=Decimal("0"),
            provisions=Decimal("0"),
            fixed_assets=Decimal("0"),
            long_term_investments=Decimal("0"),
            created_by=self.user,
        )
        compute_zakat(obj)
        obj.save()
        approve_zakat(obj, user=self.approver)
        obj.refresh_from_db()
        return obj

    def test_partial_payment_keeps_the_return_open(self):
        obj = self._return()
        total = obj.amount
        pay_zakat(obj, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user, amount=Decimal("1000"))
        obj.refresh_from_db()
        self.assertEqual(obj.status, ZakatReturn.Status.APPROVED)
        self.assertEqual(zakat_paid_total(obj), Decimal("1000"))
        pay_zakat(obj, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user, amount=total - Decimal("1000"))
        obj.refresh_from_db()
        self.assertEqual(obj.status, ZakatReturn.Status.PAID)
        self.assertEqual(zakat_paid_total(obj), total)

    def test_payment_date_is_the_actual_date(self):
        obj = self._return()
        day = TODAY - datetime.timedelta(days=3)
        pay_zakat(obj, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user, payment_date=day)
        obj.refresh_from_db()
        from treasury.models import TreasuryTransaction

        txn = TreasuryTransaction.objects.filter(journal_entry_id=obj.payment_entry_id).first()
        self.assertEqual(txn.transaction_date, day)

    def test_future_payment_date_refused(self):
        obj = self._return()
        with self.assertRaisesMessage(ValueError, "مستقبلي"):
            pay_zakat(
                obj,
                TreasuryAccount.objects.get(pk=self.bank.pk),
                user=self.user,
                payment_date=TODAY + datetime.timedelta(days=5),
            )
