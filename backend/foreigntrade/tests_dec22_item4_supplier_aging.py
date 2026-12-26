"""بند ٤ (عالٍ) — ذمة شحنة المورد الأجنبي في مستحق المورد وأعمار الموردين.

السيناريو من تقرير التجارة الخارجية (2026-12-22): شحنة 30,000 مستلمة،
الدفتر 2000 دائن 30,000، ومتبقي الشحنة صحيح — لكن `supplier_outstanding`
وأعمار الموردين صفر، ونهاية 2025 دفتر 2000 دائن 107,527.20 والأعمار 0.00.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import receive_shipment, settle_foreign_supplier
from foreigntrade.tests import TradeBase
from purchasing.services import supplier_outstanding
from reports.services import ap_aging


class ShipmentSupplierLiabilityTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()
        # ٦٠ × ١٠ دولار × ٥٠ = ٣٠٬٠٠٠ جنيه ذمة على 2000.
        self.shipment = self.make_shipment(quantity="60", unit_price="10", rate="50")
        # تاريخ حركة الاستلام = اليوم: تاريخ مستند الاستلام هو أساس العمر
        # (بند ٤ في مراجعة ٢٦ ديسمبر)، فبلا تمريره يصبح تاريخ الوصول
        # (2026-12-10) أساسًا — وهو الأصح محاسبيًا لكنه يغيّر معنى «قبل
        # الاستلام» في التست الأخير.
        self.shipment = receive_shipment(
            self.shipment.pk, company=self.company, actor=self.admin, movement_date=self.today
        )

    def test_supplier_outstanding_includes_the_received_shipment(self):
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("30000.00"))

    def test_ap_aging_includes_the_shipment_in_its_received_bucket(self):
        aging = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("30000.00"))
        rows = {row["supplier_id"]: row for row in aging["suppliers"]}
        self.assertIn(self.supplier.pk, rows)
        self.assertEqual(Decimal(rows[self.supplier.pk]["total"]), Decimal("30000.00"))
        self.assertEqual(Decimal(aging["buckets"]["current"]) + Decimal(aging["buckets"]["1_30"]), Decimal("30000.00"))

    def test_partial_settlement_reduces_both_reports(self):
        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("200"),
            rate=Decimal("50"),
            payment_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("20000.00"))
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["total"]), Decimal("20000.00"))

    def test_draft_shipment_does_not_add_liability(self):
        draft = self.make_shipment(quantity="5", unit_price="10", rate="50", status="DRAFT")
        self.assertIsNotNone(draft)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("30000.00"))

    def test_aging_as_of_a_date_before_receipt_excludes_the_shipment(self):
        before = ap_aging(self.company, self.today - datetime.timedelta(days=3))
        self.assertEqual(Decimal(before["total"]), Decimal("0.00"))
