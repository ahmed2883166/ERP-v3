"""بند ٥٣ من تقرير الست سنوات: تقسيط بيع العربية للعميل.

الجدول على فاتورة البيع، سداد كل قسط بإيصال مخصَّص على الفاتورة، فائدة
القسط إيراد تمويل يُثبت عند التحصيل، وتقارير الأعمار والمستحق والمتأخر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from cartrade.services import (
    create_installment_plan,
    due_installments,
    installment_aging,
    pay_installment,
    sell_vehicle,
)
from cartrade.tests_cartrade import CartradeTests
from cartrade.models import VehicleInstallmentPlan
from treasury.models import TreasuryAccount


class CartradeInstallmentTests(TestCase):
    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _sold_on_credit(self, chassis="INST-1", price="1000000"):
        v = self.vehicle(chassis)
        v = sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        invoice = v.sale_invoice_line.invoice
        invoice.refresh_from_db()
        return v, invoice

    def _plan(self, invoice, **kwargs):
        params = {
            "installments_count": 12,
            "first_due_date": datetime.date(2026, 2, 1),
        }
        params.update(kwargs)
        return create_installment_plan(invoice, user=self.user, **params)

    def _balance(self, code="1100"):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def test_schedule_splits_invoice_evenly_without_interest(self):
        _v, invoice = self._sold_on_credit()

        plan = self._plan(invoice)

        self.assertEqual(plan.installments.count(), 12)
        total = sum((row.amount for row in plan.installments.all()), Decimal("0"))
        self.assertEqual(total, invoice.total)
        self.assertEqual(plan.principal_amount, invoice.total)
        self.assertEqual(plan.finance_charge, Decimal("0"))
        first = plan.installments.order_by("sequence").first()
        self.assertEqual(first.due_date, datetime.date(2026, 2, 1))
        self.assertEqual(first.amount, (invoice.total / 12).quantize(Decimal("0.01")))

    def test_due_dates_advance_monthly_and_clamp_to_month_end(self):
        _v, invoice = self._sold_on_credit(chassis="INST-2")

        plan = self._plan(invoice, installments_count=3, first_due_date=datetime.date(2026, 1, 31))

        due = [row.due_date for row in plan.installments.order_by("sequence")]
        self.assertEqual(due[0], datetime.date(2026, 1, 31))
        # ٣١ يناير + شهر = آخر فبراير (لا ٣ مارس)
        self.assertEqual(due[1], datetime.date(2026, 2, 28))
        self.assertEqual(due[2], datetime.date(2026, 3, 31))

    def test_flat_finance_charge_is_spread_over_installments(self):
        _v, invoice = self._sold_on_credit(chassis="INST-3")

        plan = self._plan(invoice, finance_charge=Decimal("120000"), interest_method="FLAT")

        self.assertEqual(plan.finance_charge, Decimal("120000"))
        self.assertEqual(plan.installments.count(), 12)
        for row in plan.installments.all():
            self.assertEqual(row.interest_amount, Decimal("10000"))
        self.assertEqual(sum((row.interest_amount for row in plan.installments.all()), Decimal("0")), Decimal("120000"))
        self.assertEqual(plan.total_amount, invoice.total + Decimal("120000"))

    def test_declining_rate_charges_interest_on_reducing_balance(self):
        _v, invoice = self._sold_on_credit(chassis="INST-4", price="100000")

        plan = self._plan(
            invoice,
            installments_count=12,
            interest_rate=Decimal("12"),
            interest_method="DECLINING",
        )

        rows = list(plan.installments.order_by("sequence"))
        # فائدة الرصيد المتناقص تتناقص مع الأقساط: الأولى أعلى من الأخيرة.
        self.assertGreater(rows[0].interest_amount, rows[-1].interest_amount)
        self.assertEqual(sum((row.principal_amount for row in rows), Decimal("0")), invoice.total)
        self.assertEqual(plan.finance_charge, sum((row.interest_amount for row in rows), Decimal("0")))

    def test_down_payment_reduces_financed_principal(self):
        _v, invoice = self._sold_on_credit(chassis="INST-5")

        plan = self._plan(invoice, down_payment=Decimal("140000"))

        self.assertEqual(plan.down_payment, Decimal("140000"))
        self.assertEqual(plan.principal_amount, invoice.total - Decimal("140000"))
        self.assertEqual(
            sum((row.principal_amount for row in plan.installments.all()), Decimal("0")),
            invoice.total - Decimal("140000"),
        )

    def test_pay_installment_creates_receipt_and_interest_income(self):
        _v, invoice = self._sold_on_credit(chassis="INST-6")
        plan = self._plan(invoice, installments_count=2, finance_charge=Decimal("10000"), interest_method="FLAT")
        first = plan.installments.order_by("sequence").first()
        before_cash = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        # الفائدة أُثبتت كاملة عند إنشاء الجدول: مدين 1100 / دائن 4230.
        self.assertEqual(self._balance(), invoice.total + Decimal("10000"))
        interest_lines = effective_journal_lines(self.company).filter(account__code="4230")
        self.assertEqual(sum((line.credit for line in interest_lines), Decimal("0")), Decimal("10000"))

        payment = pay_installment(
            first,
            treasury_account=self.cash,
            payment_date=datetime.date(2026, 2, 5),
            user=self.user,
        )

        first.refresh_from_db()
        self.assertEqual(first.status, first.Status.PAID)
        self.assertEqual(first.paid_principal, first.principal_amount)
        self.assertEqual(first.paid_interest, first.interest_amount)
        # الأصل يُحصَّل بإيصال مخصَّص على الفاتورة، والفائدة بحركة خزينة
        # تقفل 1100 — ولا يبقى أي جزء من الفائدة دفعة مقدمة عند العميل.
        self.assertIsNotNone(payment.receipt_id)
        self.assertEqual(payment.receipt.amount, first.principal_amount)
        self.assertIsNotNone(payment.interest_txn_id)
        self.assertEqual(payment.interest_txn.amount, first.interest_amount)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, before_cash + first.amount)
        self.assertEqual(self._balance(), invoice.total + Decimal("10000") - first.amount)
        advances = effective_journal_lines(self.company).filter(account__code="2140")
        self.assertEqual(sum((line.debit - line.credit for line in advances), Decimal("0")), Decimal("0"))

    def test_ar_after_first_installment_equals_remaining_principal(self):
        """بعد سداد القسط الأول: 1100 = 570,000 بالظبط (مش 575,000).

        فاتورة 1,140,000 مقسومة على قسطين بلا فائدة: القسط 570,000، وبعده
        يبقى في 1100 أصل القسط الثاني وحده.
        """
        _v, invoice = self._sold_on_credit(chassis="INST-13")
        plan = self._plan(invoice, installments_count=2)
        first = plan.installments.order_by("sequence").first()

        pay_installment(first, treasury_account=self.cash, payment_date=datetime.date(2026, 2, 5), user=self.user)

        self.assertEqual(invoice.total, Decimal("1140000"))
        self.assertEqual(self._balance(), Decimal("570000"))

    def test_partial_payment_marks_installment_partial(self):
        _v, invoice = self._sold_on_credit(chassis="INST-7")
        plan = self._plan(invoice, installments_count=1)
        first = plan.installments.get()

        pay_installment(
            first,
            treasury_account=self.cash,
            payment_date=datetime.date(2026, 2, 5),
            amount=Decimal("1000"),
            user=self.user,
        )

        first.refresh_from_db()
        self.assertEqual(first.status, first.Status.PARTIAL)
        self.assertEqual(first.remaining_amount, first.amount - Decimal("1000"))

    def test_plan_closes_when_every_installment_is_paid(self):
        _v, invoice = self._sold_on_credit(chassis="INST-8")
        plan = self._plan(invoice, installments_count=2)

        for row in plan.installments.order_by("sequence"):
            pay_installment(row, treasury_account=self.cash, payment_date=datetime.date(2026, 3, 5), user=self.user)

        plan.refresh_from_db()
        self.assertEqual(plan.status, VehicleInstallmentPlan.Status.CLOSED)
        self.assertEqual(plan.remaining_amount, Decimal("0"))

    def test_overdue_and_aging_reports(self):
        _v, invoice = self._sold_on_credit(chassis="INST-9")
        plan = self._plan(invoice, installments_count=3, first_due_date=datetime.date(2026, 2, 1))

        aging = installment_aging(self.company, datetime.date(2026, 3, 10))
        self.assertEqual(Decimal(aging["buckets"]["31_60"]) > 0, True, "قسط ١ فبراير متأخر ٣٧ يومًا")
        self.assertEqual(aging["total"], str(plan.total_amount))

        overdue = due_installments(self.company, datetime.date(2026, 3, 10), days=0)
        self.assertEqual(len(overdue["rows"]), 2, "قسطا ١ فبراير و١ مارس")
        self.assertEqual(overdue["rows"][0]["days_late"], 37)

        upcoming = due_installments(self.company, datetime.date(2026, 3, 10), days=30)
        self.assertEqual(len(upcoming["rows"]), 3, "المتأخران + قسط ١ أبريل")

    def test_plan_rejected_on_cash_invoice_and_on_duplicate(self):
        v = self.vehicle("INST-10")
        v = sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal("500000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CASH",
            treasury_account=self.cash,
            tax_code=self.tax,
            user=self.user,
        )
        invoice = v.sale_invoice_line.invoice
        with self.assertRaisesMessage(ValueError, "للفاتورة الآجلة"):
            self._plan(invoice)

        _v, credit_invoice = self._sold_on_credit(chassis="INST-11")
        self._plan(credit_invoice)
        with self.assertRaisesMessage(ValueError, "جدول أقساط بالفعل"):
            self._plan(credit_invoice)

    def test_payment_cannot_exceed_remaining(self):
        _v, invoice = self._sold_on_credit(chassis="INST-12")
        plan = self._plan(invoice, installments_count=1)
        first = plan.installments.get()

        with self.assertRaisesMessage(ValueError, "أكبر من متبقي القسط"):
            pay_installment(
                first,
                treasury_account=self.cash,
                payment_date=datetime.date(2026, 2, 5),
                amount=first.amount + Decimal("1"),
                user=self.user,
            )
