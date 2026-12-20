"""CAR-1 على البيانات القائمة — أمر ربط طبقات العربيات القديمة بسيريالاتها.

العربيات المستلمة قبل هجرة 0060 طبقاتها بلا سيريال، فصرفها FIFO على مستوى
الصنف: بيع العربية الأغلى يتحمّل تكلفة أقدم طبقة في الموديل. الأمر
`backfill_vehicle_cost_layers` يربط كل طبقة ببند شرائها، وما لا يطابق
يُعرض للمراجعة بدل التخمين.

هذه التستات تفشل قبل الأمر: الأولى تُثبت العيب على الحالة القديمة، والباقي
يُثبت أن الأمر يصلحه بلا كتابة في حالة عدم المطابقة.
"""

import datetime
import io
from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from accounting.models import ChartOfAccount, JournalLine
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import OpeningStock, Product, ProductSerial, Stock, StockCostLayer
from retail.costing import consume_stock_detail
from retail.services import create_opening_stock
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import Vehicle
from .services import (
    backfill_vehicle_cost_layers,
    create_vehicle,
    receive_vehicle_purchase,
    sell_vehicle,
    write_off_damaged_vehicle,
)


class VehicleLayerBackfillTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.product = Product.objects.create(
            company=self.company, name="تويوتا كورولا", sku="COR", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.tax = TaxCode.objects.create(company=self.company, code="VAT14", name="قيمة مضافة", rate=Decimal("14"))
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            branch=self.branch,
        )

    def legacy_vehicle(self, chassis, cost):
        """عربية بحالة ما قبل CAR-1: طبقة واحدة على بند الشراء بلا سيريال."""
        vehicle = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number=chassis,
            make="تويوتا",
            user=self.user,
        )
        receive_vehicle_purchase(
            vehicle,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal(cost),
            user=self.user,
        )
        vehicle.refresh_from_db()
        line = vehicle.purchase_invoice_line
        StockCostLayer.objects.filter(
            source_type="purchase_invoice_line", source_id=str(line.pk), product=self.product
        ).delete()
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(cost),
            source_type="purchase_invoice_line",
            source_id=str(line.pk),
            received_date=datetime.date(2026, 1, 2),
        )
        return Vehicle.objects.get(pk=vehicle.pk)

    def sell(self, vehicle, price="800000"):
        return sell_vehicle(
            vehicle,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )

    def balance(self, code):
        account = ChartOfAccount.objects.filter(company=self.company, code=code).first()
        if account is None:
            return Decimal("0")
        totals = JournalLine.objects.filter(account=account, entry__status="POSTED").aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))

    def unbound_layers(self):
        return StockCostLayer.objects.filter(company=self.company, product=self.product, serial__isnull=True)

    def test_legacy_state_charges_the_oldest_layer_not_the_sold_car(self):
        """الحالة القديمة قبل الأمر: بيع الأغلى يتحمّل تكلفة الأرخص — العيب نفسه."""
        self.legacy_vehicle("A", "500000")
        expensive = self.legacy_vehicle("B", "700000")
        self.assertEqual(self.unbound_layers().count(), 2)
        self.sell(expensive)
        expensive.refresh_from_db()
        self.assertEqual(expensive.sale_invoice_line.cogs_amount, Decimal("500000.00"))

    def test_backfill_then_sale_costs_the_vehicle_itself(self):
        """بعد الأمر: كل عربية تصرف طبقتها هي، والمخزون الختامي يطابق الموجود."""
        self.legacy_vehicle("A", "500000")
        expensive = self.legacy_vehicle("B", "700000")

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(len(result["bound"]), 2)
        self.assertEqual(result["unmatched"], [])
        self.assertEqual(self.unbound_layers().count(), 0)
        self.assertTrue(StockCostLayer.objects.filter(serial__serial_number="A", quantity__gt=0).exists())
        self.assertTrue(StockCostLayer.objects.filter(serial__serial_number="B", quantity__gt=0).exists())

        self.sell(expensive)
        expensive.refresh_from_db()
        self.assertEqual(expensive.sale_invoice_line.cogs_amount, Decimal("700000.00"))
        self.assertEqual(self.balance("5000"), Decimal("700000.00"))
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("1.000"))
        self.assertEqual(stock.book_value, Decimal("500000.00"))

    def test_vehicle_without_a_layer_is_reported_not_guessed(self):
        """بلا طبقة استلام: تُعرض للمراجعة، ولا تُخترع لها طبقة ولا تُربط بعربية أخرى."""
        orphan = self.legacy_vehicle("C", "400000")
        StockCostLayer.objects.filter(source_type="purchase_invoice_line").delete()

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(result["bound"], [])
        self.assertEqual([item["chassis_number"] for item in result["unmatched"]], ["C"])
        self.assertIn("لا طبقة استلام", result["unmatched"][0]["reason"])
        self.assertEqual(StockCostLayer.objects.filter(company=self.company).count(), 0)
        self.assertFalse(StockCostLayer.objects.filter(serial__serial_number=orphan.chassis_number).exists())

    def test_quantity_mismatch_is_reported_not_guessed(self):
        """بند فيه عربيتان بطبقة واحدة: لا يُربط أي سيريال بالطبقة الوحيدة."""
        self.legacy_vehicle("D", "300000")
        second = self.legacy_vehicle("E", "300000")
        # الحالة القديمة الفعلية: بندان منفصلان. نوحّدهما لبند واحد بطبقة واحدة.
        line = second.purchase_invoice_line
        StockCostLayer.objects.filter(source_type="purchase_invoice_line").exclude(source_id=str(line.pk)).delete()
        Vehicle.objects.filter(chassis_number="D").update(purchase_invoice_line=line)

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(result["bound"], [])
        self.assertEqual(len(result["unmatched"]), 2)
        self.assertIn("لا تساوي عدد العربيات", result["unmatched"][0]["reason"])
        self.assertEqual(self.unbound_layers().count(), 1)

    def test_partially_bound_line_is_reported_and_left_untouched(self):
        """بند فيه عربية مربوطة وأخرى لأ: مفيش ربط تلقائي للتانى، والاتنين في التقرير.

        إعادة تقسيم البند كانت هتفكّ ربط العربية الأولى وتعيد توزيع الوحدات،
        فالبند المختلط يُعرض للمراجعة بالعين ولا يُلمس: الطبقة المربوطة تفضل
        على سيريالها، وغير المربوطة تفضل بلا سيريال.
        """
        first = self.legacy_vehicle("J", "500000")
        second = self.legacy_vehicle("K", "600000")
        line = first.purchase_invoice_line
        serial_j = ProductSerial.objects.get(company=self.company, serial_number="J")
        layer_j = StockCostLayer.objects.get(
            source_type="purchase_invoice_line", source_id=str(line.pk), product=self.product
        )
        layer_j.serial = serial_j
        layer_j.save(update_fields=["serial"])
        # العربية التانية على نفس بند الشراء، وطبقتها لسه بلا سيريال.
        Vehicle.objects.filter(pk=second.pk).update(purchase_invoice_line=line)
        layer_k = StockCostLayer.objects.get(
            source_type="purchase_invoice_line", source_id=str(second.purchase_invoice_line_id)
        )
        layer_k.source_id = str(line.pk)
        layer_k.save(update_fields=["source_id"])
        layers_before = sorted(StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id"))

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual([item["chassis_number"] for item in result["already"]], ["J"])
        self.assertEqual([item["chassis_number"] for item in result["unmatched"]], ["K"])
        self.assertIn("مربوطة جزئيًا", result["unmatched"][0]["reason"])
        self.assertEqual(result["bound"], [])
        layers_after = sorted(StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id"))
        self.assertEqual(layers_after, layers_before)
        layer_j.refresh_from_db()
        layer_k.refresh_from_db()
        self.assertEqual(layer_j.serial_id, serial_j.pk)
        self.assertIsNone(layer_k.serial_id)

    def test_dry_run_writes_nothing(self):
        self.legacy_vehicle("F", "500000")

        result = backfill_vehicle_cost_layers(company=self.company, dry_run=True)

        self.assertEqual(len(result["bound"]), 1)
        self.assertEqual(self.unbound_layers().count(), 1)
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, serial__isnull=False).exists())

    def test_second_run_is_a_no_op(self):
        """إعادة التشغيل لا تفكّ ربطًا ولا تُنشئ طبقات مكررة."""
        self.legacy_vehicle("G", "500000")
        backfill_vehicle_cost_layers(company=self.company)
        layers_before = list(
            StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id", "quantity", "unit_cost")
        )

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(result["bound"], [])
        self.assertEqual(len(result["already"]), 1)
        layers_after = list(
            StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id", "quantity", "unit_cost")
        )
        self.assertEqual(sorted(layers_before), sorted(layers_after))

    def test_command_prints_the_report_and_does_not_raise_on_unmatched(self):
        """الأمر يُطبع تقريرًا مفهومًا حتى لو كل العربيات غير مطابقة."""
        self.legacy_vehicle("H", "500000")
        StockCostLayer.objects.filter(source_type="purchase_invoice_line").delete()
        out = io.StringIO()

        call_command("backfill_vehicle_cost_layers", company=self.company.pk, stdout=out)

        text = out.getvalue()
        self.assertIn("تم ربط طبقات 0 عربية", text)
        self.assertIn("تحتاج مراجعة بالعين: 1", text)
        self.assertIn("H", text)

    def test_write_off_error_points_to_the_backfill_command(self):
        """شطب عربية قديمة: الرسالة تقول للمستخدم الأمر الذي يصلح الطبقة."""
        vehicle = self.legacy_vehicle("I", "500000")
        serial = ProductSerial.objects.get(company=self.company, serial_number="I")
        StockCostLayer.objects.filter(serial=serial).delete()
        with self.assertRaisesMessage(ValueError, "backfill_vehicle_cost_layers"):
            write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)

    def legacy_opening_stock(self, numbers, cost):
        """رصيد افتتاحي بحالة ما قبل CAR-5: سيريالات موجودة وطبقة واحدة بلا سيريال."""
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(len(numbers)),
            unit_cost=Decimal(cost),
            opening_date=datetime.date(2026, 1, 1),
            serial_numbers=list(numbers),
            created_by=self.user,
        )
        StockCostLayer.objects.filter(source_type="opening_stock", source_id=str(entry.pk)).delete()
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(len(numbers)),
            unit_cost=Decimal(cost),
            source_type="opening_stock",
            source_id=str(entry.pk),
            received_date=datetime.date(2026, 1, 1),
        )
        return OpeningStock.objects.get(pk=entry.pk)

    def test_legacy_opening_stock_vehicles_are_bound_without_a_vehicle_row(self):
        """عربية افتتاحية قديمة مالهاش صف Vehicle: الأمر بيربطها من بند الافتتاح.

        الافتتاحي الأرخص (٤٠٠ ألف) أقدم من الأغلى (٦٠٠ ألف): بلا ربط كان صرف
        الأغلى ياخد ٤٠٠ ألف (FIFO). بعد الأمر بياخد ٦٠٠ ألف.
        """
        self.legacy_opening_stock(["OP-OLD"], "400000")
        self.legacy_opening_stock(["OP-NEW"], "600000")
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, serial__isnull=False).exists())

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(sorted(item["chassis_number"] for item in result["bound"]), ["OP-NEW", "OP-OLD"])
        self.assertEqual(result["unmatched"], [])
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, serial__isnull=True).exists())
        new_serial = ProductSerial.objects.get(company=self.company, serial_number="OP-NEW")
        cogs, _breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            serials=[new_serial],
            source_type="test",
            source_id="opening-new",
        )
        self.assertEqual(cogs, Decimal("600000.00"))

    def test_opening_stock_dry_run_writes_nothing(self):
        self.legacy_opening_stock(["OP-DRY"], "500000")

        result = backfill_vehicle_cost_layers(company=self.company, dry_run=True)

        self.assertEqual(len(result["bound"]), 1)
        self.assertTrue(StockCostLayer.objects.filter(company=self.company, serial__isnull=True).exists())

    def test_opening_stock_of_a_non_serial_product_is_not_a_review_item(self):
        """رصيد افتتاحي لصنف عادي (بلا سيريالات): بيتعدّ في سلة لوحده، مش «محتاج مراجعة»."""
        plain = Product.objects.create(
            company=self.company, name="أسمنت", sku="CEM", tracking_mode=Product.TrackingMode.NONE
        )
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=plain,
            quantity=Decimal("100"),
            unit_cost=Decimal("1000"),
            opening_date=datetime.date(2026, 1, 1),
            created_by=self.user,
        )
        self.legacy_opening_stock(["OP-MIX"], "500000")

        result = backfill_vehicle_cost_layers(company=self.company)

        # الصنف العادي مش في «محتاج مراجعة» ولا بيتحسب من ضمن العربيات.
        self.assertEqual(result["unmatched"], [])
        self.assertEqual(len(result["not_serial_tracked"]), 1)
        self.assertIn("غير متتبَّع بالسيريال", result["not_serial_tracked"][0]["reason"])
        # والعربية الحقيقية اتربطت في نفس التمريرة.
        self.assertEqual([item["chassis_number"] for item in result["bound"]], ["OP-MIX"])
        out = io.StringIO()
        call_command("backfill_vehicle_cost_layers", company=self.company.pk, stdout=out)
        self.assertIn("1 رصيد افتتاحي مش متتبّع بالسيريال", out.getvalue())

    def test_partially_bound_opening_stock_is_never_re_split(self):
        """افتتاحي فيه طبقة مربوطة وأخرى لأ ومجموع الكميات = السيريالات الحرة.

        `bind_received_layers_to_serials` تحذف كل طبقات المصدر وتعيد إنشاءها،
        فبلا حارس صريح كان الربط هيمسح الطبقة المربوطة ويعيد تقسيمها على
        سيريالات تانية. البيانات غير المتسقة دي تُعرض للمراجعة وما تتلمسش.
        """
        from retail.tracking import create_serials

        entry = self.legacy_opening_stock(["OP-P1", "OP-P2"], "500000")
        StockCostLayer.objects.filter(source_type="opening_stock", source_id=str(entry.pk)).delete()
        create_serials(company=self.company, branch=self.branch, product=self.product, serial_numbers=["FOREIGN"])
        foreign = ProductSerial.objects.get(company=self.company, serial_number="FOREIGN")
        bound_layer = StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("500000"),
            source_type="opening_stock",
            source_id=str(entry.pk),
            serial=foreign,
            received_date=datetime.date(2026, 1, 1),
        )
        free_layer = StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("500000"),
            source_type="opening_stock",
            source_id=str(entry.pk),
            received_date=datetime.date(2026, 1, 1),
        )
        layers_before = sorted(StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id"))

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(result["bound"], [])
        self.assertTrue(any("مربوطة جزئيًا" in item["reason"] for item in result["unmatched"]))
        # ولا طبقة اتحذفت ولا اتعاد تقسيمها.
        layers_after = sorted(StockCostLayer.objects.filter(company=self.company).values_list("id", "serial_id"))
        self.assertEqual(layers_after, layers_before)
        bound_layer.refresh_from_db()
        free_layer.refresh_from_db()
        self.assertEqual(bound_layer.serial_id, foreign.pk)
        self.assertIsNone(free_layer.serial_id)

    def test_opening_stock_layer_quantity_mismatch_is_reported(self):
        """بند افتتاحي بطبقة كمية ٢ وسيريال واحد متاح: مايتخمّنش، بيتعرض للمراجعة."""
        self.legacy_opening_stock(["OP-M1", "OP-M2"], "500000")
        ProductSerial.objects.filter(company=self.company, serial_number="OP-M2").update(
            status=ProductSerial.Status.SOLD
        )

        result = backfill_vehicle_cost_layers(company=self.company)

        self.assertEqual(result["bound"], [])
        self.assertTrue(any("لا تساوي عدد السيريالات" in item["reason"] for item in result["unmatched"]))
        self.assertTrue(StockCostLayer.objects.filter(company=self.company, serial__isnull=True).exists())
