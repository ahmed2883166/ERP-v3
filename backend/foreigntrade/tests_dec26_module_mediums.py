"""بنود التجارة الخارجية المتوسطة من «التقرير الواحد» (٢٦ ديسمبر ٢٠٢٦).

٣. دين الاستلام الجزئي غائب عن أعمار ومستحق المورد (`received_at__isnull`).
٤. أعمار الشحنة تستخدم `received_at` (وقت التنفيذ) لا تاريخ الحركة.
٥. فاتورة الشحنة لا تمرّر أرقام السيريال فلا تُباع شحنة متتبعة بالسيريال.
٦. حساب مصروفات التصدير غير مربوط افتراضيًا في شركة جديدة.
٧. شيك المقدمة لا يحمل رقم الشحنة بعد التطبيق التلقائي.
"""

import datetime
from decimal import Decimal

from accounting.models import AccountingSettings
from cheques.models import Cheque
from foreigntrade.models import ShipmentLine
from foreigntrade.services import create_invoice_from_shipment, receive_shipment
from foreigntrade.tests import TradeBase
from purchasing.services import create_supplier_payment, supplier_outstanding
from reports.services import ap_aging
from retail.models import Product, SalesInvoice


class PartialReceiptLiabilityTests(TradeBase):
    """بند ٣ — ذمة الحصة المستلمة تظهر في مستحق المورد والأعمار."""

    def test_partial_receipt_debt_is_in_supplier_outstanding_and_aging(self):
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="40")
        line = shipment.lines.get()
        receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(line.pk): "40"},
        )

        # 40% من 40,000 = 16,000 على 2000 — كانت صفرًا في الكشف والأعمار.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("16000.00"))
        aging = ap_aging(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(aging["total"]), Decimal("16000.00"))


class ReceiptDocumentDateTests(TradeBase):
    """بند ٤ — عمر الذمة من تاريخ حركة الاستلام لا من وقت التنفيذ."""

    def test_backdated_receipt_shows_in_the_aging_of_its_month(self):
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="40")
        receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            movement_date=datetime.date(2026, 11, 15),
        )

        # الشحنة 40,000 استُلمت بحركة ١٥ نوفمبر — أعمار ٣٠ نوفمبر تراها.
        aging = ap_aging(self.company, datetime.date(2026, 11, 30))
        self.assertEqual(Decimal(aging["total"]), Decimal("40000.00"))


class ShipmentInvoiceSerialsTests(TradeBase):
    """بند ٥ — بيع شحنة صنف متتبّع بالسيريال بفاتورة من الشحنة."""

    def setUp(self):
        super().setUp()
        self.serial_product = Product.objects.create(
            company=self.company,
            name="سيارة مستوردة",
            sku="CAR-IMP-2",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        self.shipment = self.make_shipment(quantity="1", unit_price="10", rate="50")
        self.shipment.lines.all().delete()
        self.line = ShipmentLine.objects.create(
            shipment=self.shipment,
            product=self.serial_product,
            quantity=Decimal("2"),
            unit_price=Decimal("10"),
            line_total_fc=Decimal("20"),
            serial_numbers=["VIN-101", "VIN-102"],
        )
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)

    def _invoice(self, **row):
        payload = {"shipment_line": self.line.pk, "quantity": "1", "unit_price": "700"}
        payload.update(row)
        return create_invoice_from_shipment(self.shipment.pk, company=self.company, actor=self.admin, lines=[payload])

    def test_serial_shipment_can_be_invoiced_with_its_serials(self):
        invoice = self._invoice(serial_numbers=["VIN-101"])

        self.assertIsInstance(invoice, SalesInvoice)
        serials = invoice.lines.get().serial_numbers.all() if hasattr(invoice.lines.get(), "serial_numbers") else None
        bound = list(invoice.lines.get().serials.values_list("serial__serial_number", flat=True))
        self.assertEqual(bound or (serials and list(serials)), ["VIN-101"])

    def test_missing_serials_on_a_tracked_product_are_refused_clearly(self):
        with self.assertRaisesMessage(ValueError, "متتبع بالسيريال"):
            self._invoice()

    def test_serial_of_another_shipment_is_refused(self):
        with self.assertRaisesMessage(ValueError, "ليس من سيريالات بند الشحنة"):
            self._invoice(serial_numbers=["VIN-999"])


class ExportCostDefaultLinkTests(TradeBase):
    """بند ٦ — تفعيل نشاط التجارة الخارجية يربط حساب مصروفات التصدير."""

    def test_activation_links_the_export_cost_account(self):
        settings_row = AccountingSettings.objects.get(company=self.company)
        self.assertIsNotNone(settings_row.export_cost_account_id)
        self.assertEqual(settings_row.export_cost_account.code, "6110")


class AdvanceChequeShipmentLinkTests(TradeBase):
    """بند ٧ — الشيك الذي سدّد شحنة يحمل رقمها على مستنده."""

    def test_cheque_of_the_advance_carries_the_shipment_number(self):
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.treasury,
            payment_date=datetime.date(2026, 12, 20),
            amount=Decimal("40000"),
            user=self.admin,
            confirm_negative_treasury=True,
        )
        cheque = Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.ISSUED,
            cheque_number="FT-ADV-2026",
            bank_name="بنك الاختبار",
            amount=Decimal("40000"),
            issue_date=datetime.date(2026, 12, 20),
            due_date=datetime.date(2026, 12, 20),
            supplier=self.supplier,
            clearance_payment_id=payment.pk,
        )
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        cheque.refresh_from_db()
        self.assertEqual(cheque.related_shipment_id, shipment.pk)
        self.assertEqual(cheque.related_shipment_number, shipment.display_number)
