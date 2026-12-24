"""بند ٥٤ من تقرير الست سنوات: مبادلة — استلام عربية العميل القديمة جزءًا
من تمن الجديدة.

القديمة تُشترى بفاتورة شراء من العميل (مورّد فرد) فتدخل المخزون بتكلفتها،
وذمتها تُقاصّ ذمة فاتورة البيع بقيمة المبادلة، وتمويلها يُسدَّد للمرتهن،
وفائض التمويل فوق قيمة المبادلة يُقيَّد على العميل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from cartrade.models import VehicleTradeIn
from cartrade.services import create_trade_in, reverse_trade_in, sell_vehicle, trade_in_report
from cartrade.tests_cartrade import CartradeTests
from purchasing.services import supplier_outstanding
from retail.services import customer_outstanding
from treasury.models import TreasuryAccount


class CartradeTradeInTests(TestCase):
    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _sold_new_car(self, chassis="NEW-1", price="1000000"):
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

    def _balance(self, code):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _trade_in(self, invoice, old, value="400000", appraised="400000", **kwargs):
        params = {
            "old_vehicle": old,
            "appraised_value": Decimal(appraised),
            "trade_in_value": Decimal(value),
            "appraisal_date": datetime.date(2026, 1, 6),
            "appraiser": "قسم التقييم",
        }
        params.update(kwargs)
        return create_trade_in(invoice, user=self.user, **params)

    def test_trade_in_buys_old_car_and_settles_against_sale(self):
        _new, invoice = self._sold_new_car()
        old = self.vehicle("OLD-1", receive=False)

        doc = self._trade_in(invoice, old)

        self.assertEqual(doc.status, VehicleTradeIn.Status.POSTED)
        self.assertEqual(doc.purchase_invoice.status, "POSTED")
        old.refresh_from_db()
        self.assertIsNotNone(old.purchase_invoice_line_id, "القديمة تدخل المخزون بفاتورة شراء")
        self.assertEqual(old.status, old.Status.AVAILABLE, "القديمة تصبح متاحة للبيع")
        self.assertEqual(old.total_cost, Decimal("400000"))
        # ذمة شراء القديمة تُقاصّ ذمة فاتورة الجديدة: 1100 و2000 يطابقان المستندات.
        self.assertEqual(supplier_outstanding(self.company, doc.supplier), Decimal("0"))
        # 2000 يحمل ذمة شراء العربية الجديدة (500,000) وحدها — ذمة القديمة
        # (400,000) اتقاصّت بالكامل.
        self.assertEqual(self._balance("2000"), Decimal("-500000"))
        self.assertEqual(self._balance("1100"), invoice.total - Decimal("400000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), invoice.total - Decimal("400000"))
        self.assertEqual(doc.net_applied, Decimal("400000"))

    def test_trade_in_value_above_appraisal_needs_approval(self):
        _new, invoice = self._sold_new_car(chassis="NEW-2")
        old = self.vehicle("OLD-2", receive=False)

        with self.assertRaisesMessage(ValueError, "أعلى من التقييم"):
            self._trade_in(invoice, old, value="450000", appraised="400000")

        doc = self._trade_in(invoice, old, value="450000", appraised="400000", allow_above_appraisal=True)
        self.assertTrue(doc.above_appraisal_approved)
        self.assertEqual(doc.appraisal_variance, Decimal("50000"))

    def test_trade_in_pays_lien_and_applies_net_value(self):
        _new, invoice = self._sold_new_car(chassis="NEW-3")
        old = self.vehicle("OLD-3", receive=False)
        before_cash = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance

        doc = self._trade_in(
            invoice,
            old,
            value="400000",
            lien_amount=Decimal("150000"),
            lien_holder="شركة تمويل",
            treasury_account=self.cash,
        )

        self.assertIsNotNone(doc.lien_payment_id)
        self.assertEqual(doc.lien_payment.amount, Decimal("150000"))
        self.assertIsNotNone(doc.settlement_entry_id)
        # قيد واحد: مدين 2000 بكامل فاتورة الشراء، ودائن 1100 بالمطبَّق،
        # والفرق تمويل دُفع للمرتهن من الخزينة.
        self.assertEqual(doc.settlement_entry.lines.get(account__code="2000").debit, Decimal("400000"))
        self.assertEqual(doc.net_applied, Decimal("250000"))
        self.assertEqual(self._balance("1100"), invoice.total - Decimal("250000"))
        self.assertEqual(supplier_outstanding(self.company, doc.supplier), Decimal("0"))
        self.assertEqual(
            TreasuryAccount.objects.get(pk=self.cash.pk).current_balance,
            before_cash - Decimal("150000"),
        )

    def test_negative_equity_is_charged_to_the_customer(self):
        _new, invoice = self._sold_new_car(chassis="NEW-4")
        old = self.vehicle("OLD-4", receive=False)
        before_cash = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance

        doc = self._trade_in(
            invoice,
            old,
            value="400000",
            lien_amount=Decimal("500000"),
            lien_holder="شركة تمويل",
            treasury_account=self.cash,
        )

        self.assertEqual(doc.negative_equity, Decimal("100000"))
        self.assertEqual(doc.net_applied, Decimal("0"))
        # المبادلة لا تُخصم من الفاتورة، وفائض التمويل ١٠٠٬٠٠٠ يُضاف لذمة العميل.
        self.assertEqual(self._balance("1100"), invoice.total + Decimal("100000"))
        self.assertEqual(supplier_outstanding(self.company, doc.supplier), Decimal("0"))
        self.assertEqual(
            TreasuryAccount.objects.get(pk=self.cash.pk).current_balance,
            before_cash - Decimal("500000"),
        )

    def test_reverse_trade_in_restores_books_and_vehicle(self):
        _new, invoice = self._sold_new_car(chassis="NEW-5")
        old = self.vehicle("OLD-5", receive=False)
        doc = self._trade_in(invoice, old)

        reverse_trade_in(doc, reason="اتفاق ملغي", user=self.user)

        doc.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual(doc.status, VehicleTradeIn.Status.REVERSED)
        self.assertEqual(old.status, old.Status.CANCELLED)
        self.assertIsNone(old.purchase_invoice_line_id)
        self.assertEqual(self._balance("1100"), invoice.total)
        self.assertEqual(self._balance("2000"), Decimal("-500000"))
        self.assertEqual(supplier_outstanding(self.company, doc.supplier), Decimal("0"))

    def test_trade_in_requires_free_old_car(self):
        _new, invoice = self._sold_new_car(chassis="NEW-6")
        received = self.vehicle("OLD-6", receive=True)

        with self.assertRaisesMessage(ValueError, "فاتورة شراء بالفعل"):
            self._trade_in(invoice, received)

        sold = self.vehicle("OLD-7", receive=False)
        sold.status = sold.Status.SOLD
        sold.save(update_fields=["status"])
        with self.assertRaisesMessage(ValueError, "غير متاحة للاستلام"):
            self._trade_in(invoice, sold)

    def test_report_lists_trade_in_with_appraisal_variance(self):
        _new, invoice = self._sold_new_car(chassis="NEW-7")
        old = self.vehicle("OLD-8", receive=False)
        self._trade_in(invoice, old, value="380000", appraised="400000")

        report = trade_in_report(self.company)

        self.assertEqual(len(report["rows"]), 1)
        row = report["rows"][0]
        self.assertEqual(row["variance"], "-20000.00")
        self.assertEqual(row["net_applied"], "380000.00")
        self.assertEqual(report["total_trade_in"], "380000.00")
