"""سيناريو شحن شحنة استيراد: تغيير الحالة، تكوين التكلفة، والقيد الناتج.

الشحنة مسودة ببنود وتكاليف (شحن + جمارك) قبل الشحن. الشحن يحوّلها «في الطريق»،
الوصول يسجّل التاريخ، والاستلام يدخل المخزون بالتكلفة الواقعة ويُرحّل القيد.

الأرقام مقصودة: ١٠٠ وحدة × ١٠ دولار × سعر صرف ٥٠ = ٥٠٬٠٠٠، وتكاليف ١٬٥٠٠
توزّع على البند فيصير الوارد ٥١٬٥٠٠ (٥١٥ للوحدة).

التحقق في كل خطوة: الحالة، التكلفة الموزّعة على البند، الكمية والقيمة في
المخزون والطبقات، والقيد (مدين = دائن والحسابات الصح).
"""

from decimal import Decimal

from django.db.models import Sum

from accounting.models import JournalEntry, JournalLine
from foreigntrade.models import Shipment, ShipmentCost
from foreigntrade.services import allocate_costs, arrive_shipment, dispatch_shipment
from retail.costing import stock_value
from retail.models import Stock, StockCostLayer

from .tests import TradeBase


class DispatchShipmentScenarioTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        self.add_cost(self.shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(self.shipment, ShipmentCost.Kind.CUSTOMS, "500")

    # ------------------------------------------------------------------ أدوات

    def _balance(self, code):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code)
        debits = sum((row.debit for row in rows), Decimal("0"))
        credits = sum((row.credit for row in rows), Decimal("0"))
        return (debits - credits).quantize(Decimal("0.01"))

    def _dispatch(self, shipment=None):
        shipment = shipment or self.shipment
        return self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/dispatch/", {}, format="json")

    # -------------------------------------------------------------- السيناريو

    def test_dispatch_changes_status_and_keeps_costs_for_receipt(self):
        totals = allocate_costs(self.shipment)
        self.assertEqual(totals["landed_total"], Decimal("51500.00"))

        resp = self._dispatch()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, Shipment.Status.IN_TRANSIT)
        # الشحن نفسه لا يرحّل قيدًا: التكلفة تُقيَّد عند الاستلام لا عند الشحن.
        self.assertIsNone(self.shipment.journal_entry_id)
        self.assertEqual(self._balance("1200"), Decimal("0.00"))

        # التكاليف ما زالت على الشحنة ولم تُستهلك بالشحن.
        self.assertEqual(
            ShipmentCost.objects.filter(shipment=self.shipment).aggregate(total=Sum("amount"))["total"],
            Decimal("1500"),
        )

    def test_full_scenario_dispatch_arrive_receive_posts_the_landed_cost(self):
        allocate_costs(self.shipment)
        self.assertEqual(self._dispatch().status_code, 200)

        arrived = self.client.post(f"/api/foreigntrade/shipments/{self.shipment.pk}/arrive/", {}, format="json")
        self.assertEqual(arrived.status_code, 200, arrived.content)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, Shipment.Status.ARRIVED)

        received = self.client.post(f"/api/foreigntrade/shipments/{self.shipment.pk}/receive/", {}, format="json")
        self.assertEqual(received.status_code, 200, received.content)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, Shipment.Status.CLEARED)

        # البند: ٥٠٬٠٠٠ قيمة + ١٬٥٠٠ تكاليف = ٥١٬٥٠٠ (٥١٥ للوحدة).
        line = self.shipment.lines.get()
        self.assertEqual(line.landed_total, Decimal("51500.00"))
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))

        # المخزون: الكمية والقيمة والطبقة.
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("100.000"))
        self.assertEqual(stock.book_value, Decimal("51500.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("51500.00"))
        layers = StockCostLayer.objects.filter(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(sum((layer.quantity for layer in layers), Decimal("0")), Decimal("100.000"))
        self.assertEqual(
            sum((layer.quantity * layer.unit_cost for layer in layers), Decimal("0")).quantize(Decimal("0.01")),
            Decimal("51500.00"),
        )

        # القيد: متوازن، مخزون مدين ٥١٬٥٠٠، المورد دائن ٥٠٬٠٠٠، مستحقات التكاليف ١٬٥٠٠.
        entry = JournalEntry.objects.get(pk=self.shipment.journal_entry_id)
        lines = list(JournalLine.objects.filter(entry=entry).select_related("account"))
        debits = sum((row.debit for row in lines), Decimal("0"))
        credits = sum((row.credit for row in lines), Decimal("0"))
        self.assertEqual(debits, credits, "قيد الاستلام غير متوازن")
        self.assertEqual(self._balance("1200"), Decimal("51500.00"))
        self.assertEqual(self._balance("2000"), Decimal("-50000.00"))
        self.assertEqual(self._balance("2120"), Decimal("-1500.00"))

    def test_dispatch_is_refused_without_lines_or_shipping_date(self):
        empty = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="بلا بنود",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            shipping_date=self.shipment.shipping_date,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        with self.assertRaisesMessage(ValueError, "بنود"):
            dispatch_shipment(empty.pk, company=self.company, actor=self.admin)

        no_date = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="بلا تاريخ شحن",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        no_date.lines.create(product=self.product, quantity=Decimal("1"), unit_price=Decimal("10"))
        with self.assertRaisesMessage(ValueError, "تاريخ الشحن"):
            dispatch_shipment(no_date.pk, company=self.company, actor=self.admin)

    def test_dispatch_twice_is_refused_and_status_stays(self):
        self.assertEqual(self._dispatch().status_code, 200)
        second = self._dispatch()
        self.assertEqual(second.status_code, 400, second.content)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, Shipment.Status.IN_TRANSIT)

    def test_receipt_before_dispatch_is_refused(self):
        resp = self.client.post(f"/api/foreigntrade/shipments/{self.shipment.pk}/receive/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.status, Shipment.Status.DRAFT)

    def test_arrive_through_service_records_the_date(self):
        import datetime

        shipment = arrive_shipment(
            self.shipment.pk,
            company=self.company,
            actor=self.admin,
            arrival_date=datetime.date(2026, 12, 12),
        )
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED)
        self.assertEqual(shipment.arrival_date, datetime.date(2026, 12, 12))
