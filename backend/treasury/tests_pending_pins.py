"""تستات تثبيت لبنود الخزينة المعلّقة: ٥١ · ٥٥ · ٢١٠ · ٢١٣.

مكتوبة على السلوك الصحيح المفروض بعد الإصلاح، بلا أي تعديل في
`treasury/services.py` — فهي تفشل الآن وتنجح بعد الإصلاح، وتثبت أن العيب
حقيقي قبل ما يُلمس الكود.

- **٥١** مقاصة خسارة عملة داخل مكسب صافٍ: خزينة ربحها ١,٠٠٠ وأخرى خسارتها
  ٥٠٠ كانت تُرحَّل صافي ٥٠٠ على 4720 وحده، فتُختفي الخسارة من 5720.
- **٢١٠** قيد مستقبلي على حساب بنك يدخل جانب الدليل في مطابقة الخزينة ولا
  يدخل الرصيد التشغيلي، فيظهر فرق وهمي بقدره.
- **٢١٣** التقرير الأسبوعي للسالب يُرشَّح بتاريخ التأكيد لا بتاريخ الحركة،
  فحركة عمرها ٤٠ يومًا تظهر في تقرير الأسبوع لمجرد أن تأكيدها وقع اليوم.
- **٥٥** الشيك المؤجل الصادر (المفتاح مفعّل): قيدا إصداره زوج داخلي
  صافي صفر على البنك، فلا يظهران بندين معلّقين في مطابقة البنك
  (بند ٤٢) — حركة البنك الحقيقية هي قيد التحصيل وحده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company
from reconciliation.services import book_items, compute_summary, create_reconciliation
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import (
    create_treasury_fx,
    post_treasury_fx,
    post_treasury_transaction,
    post_unrealized_fx,
    treasury_reconciliation,
    weekly_negative_treasury_report,
)

JAN_10 = datetime.date(2026, 1, 10)
JAN_31 = datetime.date(2026, 1, 31)


def gl_balance(company, code):
    from accounting.models import JournalLine

    total = Decimal("0")
    for line in JournalLine.objects.filter(entry__company=company, account__code=code):
        total += line.debit - line.credit
    return total


class PendingPinBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # قيود هذه السنة والسنة القادمة: قيد مستقبلي أو شيك يستحق بعد سنة
        # يحتاج فترة مفتوحة تغطي تاريخه.
        create_fiscal_year(self.company, datetime.date.today().year)
        create_fiscal_year(self.company, datetime.date.today().year + 1)
        self.usd = get_or_create_currency("USD")
        self.counterpart = get_account(self.company, "1100")

    def _account(self, name, code, currency=None, branch=None):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch or self.branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, code),
            currency=currency,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )

    def _fx_receipt(self, account, fc, rate, day, currency=None):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=account,
            kind="RECEIPT",
            currency=currency or self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=day,
            description="تحصيل",
            counterpart_account=self.counterpart,
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def _rate(self, day, rate, currency=None):
        ExchangeRate.objects.create(
            company=self.company, currency=currency or self.usd, rate_date=day, rate=Decimal(rate)
        )


class Item51FxGainLossNettingPins(PendingPinBase):
    """٥١ — الخسارة لا تُقاصّ داخل المكسب الصافي."""

    def setUp(self):
        super().setUp()
        self.gain_bank = self._account("بنك دولار ربح", "1010", currency=self.usd)
        self.loss_bank = self._account("بنك دولار خسارة", "1010", currency=self.usd)

    def _post(self):
        # ربح: 200$ بسعر 50 = 10,000 وبسعر الإقفال 55 = 11,000 ⇒ +1,000.
        self._fx_receipt(self.gain_bank, "200", "50", JAN_10)
        # خسارة: 100$ بسعر 60 = 6,000 وبسعر الإقفال 55 = 5,500 ⇒ −500.
        self._fx_receipt(self.loss_bank, "100", "60", JAN_10)
        self._rate(JAN_31, "55")
        return post_unrealized_fx(self.company, JAN_31, user=self.user)

    def test_gain_and_loss_are_booked_to_their_own_accounts(self):
        self._post()
        # الربح كامل على 4720 (دائن) والخسارة كاملة على 5720 (مدين).
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-1000.00"))
        self.assertEqual(gl_balance(self.company, "5720"), Decimal("500.00"))

    def test_net_total_is_still_the_difference_of_the_two(self):
        summary = self._post()
        self.assertEqual(summary["total_difference"], "500.00")


class Item210FutureEntryInReconciliationPins(PendingPinBase):
    """٢١٠ — القيد المؤرخ في المستقبل لا يدخل مطابقة اليوم."""

    def setUp(self):
        super().setUp()
        self.bank = self._account("بنك", "1010")
        self.future = datetime.date.today() + datetime.timedelta(days=40)

    def _future_entry(self):
        return post_journal(
            company=self.company,
            entry_date=self.future,
            description="قيد مستقبلي على البنك",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            created_by=self.user,
        )

    def test_future_dated_entry_does_not_create_a_reconciliation_difference(self):
        self._future_entry()
        row = next(r for r in treasury_reconciliation(self.company) if self.bank.pk in r["treasury_accounts"])
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"])

    def test_future_dated_entry_is_not_a_book_item_of_this_period(self):
        entry = self._future_entry()
        today = datetime.date.today()
        items = book_items(self.company, self.bank, today.replace(day=1), today)
        self.assertNotIn(entry.pk, [item["entry_id"] for item in items])


class Item213WeeklyNegativeDatePins(PendingPinBase):
    """٢١٣ — التقرير الأسبوعي يُرشَّح بتاريخ الحركة لا بتاريخ التأكيد."""

    def setUp(self):
        super().setUp()
        self.cash = self._account("صندوق", "1000")

    def _negative_movement(self, day):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("500"),
            transaction_date=day,
            description="صرف بلا رصيد",
            counterpart_account=get_account(self.company, "6000"),
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _report(self, days=7):
        return weekly_negative_treasury_report(self.company, days=days)

    def test_old_movement_confirmed_today_is_not_in_the_week(self):
        old = datetime.date.today() - datetime.timedelta(days=40)
        self._negative_movement(old)
        report = self._report()
        stale = [row for row in report["rows"] if (row.get("entry_date") or "") < report["date_from"]]
        self.assertEqual(
            stale,
            [],
            "حركة عمرها ٤٠ يومًا ظهرت في تقرير الأسبوع لأن تأكيدها وقع اليوم",
        )

    def test_recent_movement_is_reported(self):
        self._negative_movement(datetime.date.today() - datetime.timedelta(days=1))
        report = self._report()
        self.assertTrue(report["rows"], "حركة أمس المؤكدة اليوم لازم تظهر في التقرير")
        self.assertTrue(all((row.get("entry_date") or "") >= report["date_from"] for row in report["rows"]))


class Item55ChequeInReconciliationPins(PendingPinBase):
    """٥٥ — زوج إصدار الشيك المؤجل لا يظهر بندًا معلّقًا في مطابقة البنك."""

    def setUp(self):
        super().setUp()
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self.bank = self._account("بنك الشيكات", "1010")

    def test_post_dated_issue_pair_is_not_a_reconciliation_item(self):
        # بند ٤٢ حسمها بعد كتابة هذا التثبيت: الإصدار يرحّل حركتين
        # متعاكستين على البنك نفسه (وسيط مدين البنك/دائن 2105، ودفعة
        # مدين 2000/دائن البنك) صافيهما صفر؛ إظهارهما بندين معلّقين
        # ±المبلغ يجعل المطابقة مستحيلة، فحركة البنك هي التحصيل وحده
        # (انظر reconciliation/tests_dec20_b42_post_dated_interim).
        from cheques.models import Cheque
        from cheques.post_dated import post_issue

        from partners.models import Supplier

        supplier = Supplier.objects.create(company=self.company, name="مورد", opening_balance=Decimal("0"))
        cheque = Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.ISSUED,
            cheque_number="PD-55",
            bank_name="بنك",
            amount=Decimal("3000"),
            issue_date=datetime.date.today(),
            due_date=datetime.date.today() + datetime.timedelta(days=30),
            supplier=supplier,
            treasury_account=self.bank,
        )
        post_issue(cheque, user=self.user, branch=self.branch)
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_interim_entry_id)
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=datetime.date.today().year,
            month=datetime.date.today().month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        today = datetime.date.today()
        items = book_items(self.company, self.bank, today.replace(day=1), today)
        item_ids = [item["entry_id"] for item in items]
        self.assertNotIn(cheque.post_dated_interim_entry_id, item_ids)
        from purchasing.models import SupplierPayment

        payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        payment_entry_id = payment.treasury_transaction.journal_entry_id
        self.assertNotIn(payment_entry_id, item_ids)
        # والزوج الصافي صفر لا يصنع فرق مطابقة وهميًا.
        self.assertEqual(compute_summary(recon)["difference"], Decimal("0.00"))

    def test_deposited_cheque_without_entry_is_an_exception_not_a_difference(self):
        """الشيك الوارد المودع بلا قيد: استثناء ظاهر، ولا يغيّر فرق المطابقة."""
        from cheques.models import Cheque
        from partners.models import Customer

        customer = Customer.objects.create(company=self.company, name="عميل", opening_balance=Decimal("0"))
        today = datetime.date.today()
        Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="RC-55",
            bank_name="بنك",
            amount=Decimal("1500"),
            issue_date=today,
            due_date=today,
            customer=customer,
            treasury_account=self.bank,
            status=Cheque.Status.UNDER_COLLECTION,
            deposit_date=today,
        )
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=today.year,
            month=today.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["difference"], Decimal("0.00"))
        self.assertEqual(summary["deposits_in_transit"], Decimal("0.00"))
        self.assertIn("شيك وارد RC-55", [row["document"] for row in summary["exceptions"]])
