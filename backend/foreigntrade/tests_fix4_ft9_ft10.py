"""خارجي FT-9/FT-10 (دفعة 4).

FT-10: ربحية الشحنة بتاريخ قطع ``as_of`` — فاتورة بعد القطع لا
تدخل، وفرق لقطة تكلفة البيع عن الواقعة الحالية معلن برقم.
FT-9: لا بضاعة في الطريق ولا مقدمات مورد — إعلان صريح في مسلسل
الشحنة + حارس السداد قبل الاستلام القائم، والتنفيذ الكامل مؤجل
موثقًا (يحتاج حسابات ربط ومسار إقفال عند الاستلام وعكسًا).
"""

import datetime
from decimal import Decimal

from retail.models import SalesInvoice
from retail.services import post_sales_invoice
from warehouses.models import Warehouse

from .models import Shipment
from .serializers import ShipmentSerializer
from .services import create_invoice_from_shipment, receive_shipment, settle_foreign_supplier, shipment_profitability
from .tests import TradeBase


class Ft10ProfitabilityAsOfTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-FIX4", name="مخزن دفعة 4"
        )
        shipment = self.make_shipment()
        shipment.warehouse = self.warehouse
        shipment.save(update_fields=["warehouse"])
        self.shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.line = self.shipment.lines.get()

    def _posted_invoice(self, quantity, price, invoice_date):
        invoice = create_invoice_from_shipment(
            self.shipment.pk,
            company=self.company,
            lines=[{"shipment_line": self.line.pk, "quantity": str(quantity), "unit_price": str(price)}],
            customer=self.customer,
            actor=self.admin,
            invoice_date=invoice_date,
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.admin)
        return invoice

    def test_as_of_cutoff_excludes_later_invoice(self):
        # تكلفة الوحدة الواقعة 500 (10 دولار × 50، بلا تكاليف إضافية).
        self._posted_invoice(10, 700, datetime.date(2026, 12, 15))
        self._posted_invoice(10, 700, datetime.date(2026, 12, 28))

        cutoff = shipment_profitability(self.shipment, as_of=datetime.date(2026, 12, 20))
        self.assertEqual(cutoff["as_of"], "2026-12-20")
        self.assertEqual(Decimal(cutoff["revenue"]), Decimal("7000.00"))
        self.assertEqual(Decimal(cutoff["cogs"]), Decimal("5000.00"))
        self.assertEqual(cutoff["posted_invoices"], 1)

        full = shipment_profitability(self.shipment)
        self.assertIsNone(full["as_of"])
        self.assertEqual(Decimal(full["revenue"]), Decimal("14000.00"))
        self.assertEqual(full["posted_invoices"], 2)

    def test_cost_snapshot_difference_is_declared(self):
        self._posted_invoice(10, 700, datetime.date(2026, 12, 15))
        # تعديل الواقعة بعد البيع (كما لو عُدّلت قيمة الشحنة): اللقطة
        # 500 والواقعة الحالية 600 — الفرق 10 × 100 = 1,000 معلن.
        self.line.landed_unit_cost = Decimal("600")
        self.line.save(update_fields=["landed_unit_cost"])
        report = shipment_profitability(self.shipment)
        self.assertEqual(Decimal(report["cogs"]), Decimal("5000.00"))
        self.assertEqual(Decimal(report["cogs_snapshot_difference"]), Decimal("1000.00"))
        self.assertIn("لقطة", report["cost_basis_ar"])


class Ft9RecognitionDeclarationTests(TradeBase):
    def test_unreceived_shipment_declares_no_git_no_advance(self):
        shipment = self.make_shipment(status=Shipment.Status.IN_TRANSIT)
        data = ShipmentSerializer(shipment).data
        self.assertFalse(data["goods_in_transit_recognized"])
        self.assertFalse(data["supplier_advance_supported"])
        self.assertIn("لا بضاعة في الطريق", data["accounting_recognition_ar"])
        self.assertIn("الاعتراف عند الاستلام فقط", data["accounting_recognition_ar"])

    def test_supplier_payment_before_receipt_still_rejected(self):
        shipment = self.make_shipment(status=Shipment.Status.IN_TRANSIT)
        from treasury.models import TreasuryAccount
        from accounting.services import get_account

        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك FT-9",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        with self.assertRaises(ValueError) as ctx:
            settle_foreign_supplier(
                shipment.pk,
                company=self.company,
                amount_fc=Decimal("100"),
                rate=Decimal("50"),
                payment_date=datetime.date(2026, 12, 5),
                treasury_account=bank,
                actor=self.admin,
            )
        self.assertIn("لا سداد قبل استلام الشحنة", str(ctx.exception))
