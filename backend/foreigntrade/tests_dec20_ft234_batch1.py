"""FT-2/FT-3/FT-4 (عالية) — دفعة الإصلاح الأولى للتجارة الخارجية.

- FT-3: بيع فوق متبقي شحنة بتكرار صف بند الشحنة نفسه (60+60 على 100).
- FT-4: عكس استلام سُدّد مورده كان يترك ذمة مدينة معلّقة على 2000.
- FT-2: ذمة مورد أجنبي لا تُعاد تقييمها آخر سنة — شحنة 1,000 دولار
  بسعر 50 = 50,000، سعر إقفال 52 ⇒ التزام 52,000 وخسارة غير محققة
  2,000 على 5720؛ والسداد بعدها يقفل القيمة الدفترية وينقل غير
  المحقق إلى محقق فلا يبقى معلّقًا على 2000/5720.
"""

import datetime
from decimal import Decimal

from core.models import Currency
from currency.models import ExchangeRate, FxInvoiceRevaluation
from currency.services import invoice_revaluation_preview, revalue_open_invoices

from .services import (
    create_invoice_from_shipment,
    receive_shipment,
    reverse_shipment_receipt,
    settle_foreign_supplier,
    shipment_supplier_balance,
)
from .tests import TradeBase, _balances


class DuplicateShipmentLineSaleTests(TradeBase):
    def test_duplicate_rows_for_same_shipment_line_cannot_exceed_remaining(self):
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        line = received.lines.get()

        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            create_invoice_from_shipment(
                received.pk,
                company=self.company,
                lines=[
                    {"shipment_line": line.pk, "quantity": "60", "unit_price": "700"},
                    {"shipment_line": line.pk, "quantity": "60", "unit_price": "700"},
                ],
                customer=self.customer,
                actor=self.admin,
            )
        line.refresh_from_db()
        self.assertEqual(line.remaining_quantity, Decimal("100.000"))

    def test_duplicate_rows_within_remaining_still_sell(self):
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        line = received.lines.get()

        invoice = create_invoice_from_shipment(
            received.pk,
            company=self.company,
            lines=[
                {"shipment_line": line.pk, "quantity": "40", "unit_price": "700"},
                {"shipment_line": line.pk, "quantity": "60", "unit_price": "700"},
            ],
            customer=self.customer,
            actor=self.admin,
        )
        self.assertEqual(invoice.lines.get().quantity, Decimal("100.000"))


class ReverseReceiptAfterSettlementTests(TradeBase):
    def test_reverse_receipt_refused_after_supplier_settlement(self):
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        settle_foreign_supplier(
            received.pk,
            company=self.company,
            amount_fc=Decimal("1000"),
            rate=Decimal("50"),
            payment_date=datetime.date(2026, 12, 15),
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

        with self.assertRaisesMessage(ValueError, "لا يُعكس الاستلام فوق سداد قائم"):
            reverse_shipment_receipt(received.pk, company=self.company, actor=self.admin)

        received.refresh_from_db()
        self.assertIsNotNone(received.received_at)
        # لا ذمة مدينة معلّقة تولّدت من محاولة العكس.
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))


class ShipmentSupplierRevaluationTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="Dollar", symbol="$")
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        shipment.currency = self.usd
        shipment.save(update_fields=["currency"])
        self.shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.shipment.refresh_from_db()
        # سعر إقفال 20/12/2026 = 52 (داخل الفترة المحاسبية المفتوحة للاختبار).
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=datetime.date(2026, 12, 20),
            rate=Decimal("52"),
        )
        self.as_of = datetime.date(2026, 12, 20)

    def _revalue(self):
        return revalue_open_invoices(self.company, self.usd, self.as_of, user=self.admin)

    def test_preview_includes_shipment_supplier_liability(self):
        preview = invoice_revaluation_preview(self.company, self.usd, self.as_of)
        rows = [d for d in preview["details"] if d["invoice_kind"] == "SHIPMENT"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["remaining_fc"]), Decimal("1000.00"))
        self.assertEqual(Decimal(rows[0]["carrying_base"]), Decimal("50000.00"))
        self.assertEqual(Decimal(rows[0]["target_base"]), Decimal("52000.00"))
        self.assertEqual(Decimal(rows[0]["difference"]), Decimal("2000.00"))

    def test_revaluation_posts_unrealized_loss_and_rerun_is_zero(self):
        rows, _preview = self._revalue()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].invoice_kind, FxInvoiceRevaluation.InvoiceKind.SHIPMENT)
        self.assertEqual(_balances(self.company, "2000"), Decimal("-52000.00"))
        self.assertEqual(_balances(self.company, "5720"), Decimal("2000.00"))
        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("1000.00"))
        self.assertEqual(balance["remaining_base"], Decimal("52000.00"))

        rows_again, preview_again = self._revalue()
        self.assertEqual(rows_again, [])
        self.assertEqual(Decimal(preview_again["total_difference"]), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-52000.00"))

    def test_settlement_after_revaluation_closes_carrying_and_realizes(self):
        self._revalue()
        # سداد كامل بسعر 53: نقد 53,000، ذمة دفترية 52,000 تُقفل،
        # فرق محقق إضافي 1,000، وغير المحقق 2,000 ينتقل لمحقق.
        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("1000"),
            rate=Decimal("53"),
            # تاريخ سداد ماضٍ: حركة الخزينة ترفض تاريخًا في المستقبل،
            # والسداد صار يمرّ على الخزينة (بند ٥ من تقرير الخارجي).
            payment_date=datetime.date(2026, 12, 20),
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "5720"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "5710"), Decimal("3000.00"))
        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("0.00"))
        self.assertEqual(balance["remaining_base"], Decimal("0.00"))

    def test_partial_settlement_after_revaluation_keeps_remainder_at_closing_rate(self):
        self._revalue()
        # سداد 400 دولار بسعر 53: يقفل 20,800 دفترية (400×52)،
        # والمتبقي 600 × 52 = 31,200.
        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("400"),
            rate=Decimal("53"),
            # تاريخ سداد ماضٍ: حركة الخزينة ترفض تاريخًا في المستقبل،
            # والسداد صار يمرّ على الخزينة (بند ٥ من تقرير الخارجي).
            payment_date=datetime.date(2026, 12, 20),
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(_balances(self.company, "2000"), Decimal("-31200.00"))
        self.assertEqual(_balances(self.company, "5720"), Decimal("1200.00"))
        self.assertEqual(_balances(self.company, "5710"), Decimal("1200.00"))
        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("600.00"))
        self.assertEqual(balance["remaining_base"], Decimal("31200.00"))

        # إعادة تقييم لاحقة بالسعر نفسه: لا فرق جديد على المتبقي.
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=datetime.date(2026, 12, 31),
            rate=Decimal("52"),
        )
        preview = invoice_revaluation_preview(self.company, self.usd, datetime.date(2026, 12, 31))
        rows = [d for d in preview["details"] if d["invoice_kind"] == "SHIPMENT"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["difference"]), Decimal("0.00"))

    def test_reverse_receipt_refused_while_revaluation_posted(self):
        self._revalue()
        with self.assertRaisesMessage(ValueError, "إعادة تقييم عملة مرحّلة"):
            reverse_shipment_receipt(self.shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(_balances(self.company, "2000"), Decimal("-52000.00"))
