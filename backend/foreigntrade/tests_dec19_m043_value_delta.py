"""M-043: تعديل قيمة الشحنة بعد الاستلام يُرحّل قيد الفرق — لا يترك المستند يخالف الدفتر.

الأرقام مكتوبة صريحة: شحنة ١٠٠ وحدة بعشرة دولارات وسعر صرف ٥٠ + شحن ١٬٠٠٠
تعني قيمة بضاعة ٥٠٬٠٠٠ وتكلفة واقعة ٥١٬٠٠٠ (٥١٠ للوحدة).

الفرق بعد الاستلام يتوزّع بين المخزون وتكلفة المبيعات بنسبة الكمية المباعة:
الكمية المباعة كان لازم تتحمّل فرقها في تكلفة المبيعات، وإلا يفضل في
المخزون قيمة بضاعة مش موجودة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.accounts import resolve_product_accounts
from retail.models import Product, SalesInvoice
from retail.services import post_sales_invoice

from .models import Shipment, ShipmentCost, ShipmentLine
from .services import create_invoice_from_shipment, post_value_delta, receive_shipment


class ValueDeltaBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة تعديل قيمة — M-043")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="trade-m043-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد خارجي")
        self.customer = Customer.objects.create(company=self.company, name="عميل تصدير")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مستورد — M-043",
            sku="IMP-M043-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        accounts = resolve_product_accounts(self.company, product=self.product)
        self.inventory_account = accounts["inventory_account"]
        self.cogs_account = accounts["cogs_account"]
        self.accrued_account = get_account(self.company, "2120")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    # ---------------------------------------------------------------- مساعدات

    def balance(self, account):
        """رصيد الحساب من القيود المرحّلة (مدين − دائن)."""
        lines = JournalLine.objects.filter(account=account, entry__status="POSTED")
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        return debit - credit

    def arrived_shipment(self, *, quantity="100"):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة تعديل قيمة",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("10"),
        )
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))
        return shipment

    def received_shipment(self, *, quantity="100"):
        return receive_shipment(self.arrived_shipment(quantity=quantity).pk, company=self.company, actor=self.admin)

    def sell(self, shipment, *, quantity):
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": shipment.lines.get().pk, "quantity": quantity, "unit_price": "700"}],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.admin)
        return invoice

    def add_cost(self, shipment, amount):
        return ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.PORT, amount=Decimal(amount))


class DeltaPostingTests(ValueDeltaBase):
    def test_cost_added_after_receipt_posts_inventory_delta(self):
        shipment = self.received_shipment()
        self.assertEqual(self.balance(self.inventory_account), Decimal("51000.00"))

        self.add_cost(shipment, "500")
        post_value_delta(shipment.pk, company=self.company, actor=self.admin, reason="فرق ميناء")

        # المخزون = المستند: ٥١٬٥٠٠ لا ٥١٬٠٠٠.
        shipment.refresh_from_db()
        self.assertEqual(shipment.landed_total, Decimal("51500.00"))
        self.assertEqual(self.balance(self.inventory_account), Decimal("51500.00"))
        # المقابل على المصروف المستحق: ١٬٠٠٠ شحن + ٥٠٠ فرق.
        self.assertEqual(self.balance(self.accrued_account), Decimal("-1500.00"))
        self.assertEqual(shipment.posted_costs_total, Decimal("1500.00"))

    def test_delta_entry_is_dated_and_linked_to_the_shipment(self):
        shipment = self.received_shipment()
        self.add_cost(shipment, "500")

        post_value_delta(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            entry_date=datetime.date(2026, 12, 18),
            reason="فرق ميناء",
        )

        entry = (
            JournalLine.objects.filter(
                account=self.inventory_account,
                entry__source_type="foreigntrade_shipment",
                entry__source_id=str(shipment.pk),
            )
            .latest("id")
            .entry
        )
        self.assertEqual(entry.entry_date, datetime.date(2026, 12, 18))
        self.assertIn(shipment.display_number, entry.description)

    def test_second_edit_reverses_the_first_instead_of_editing_it(self):
        shipment = self.received_shipment()
        cost = self.add_cost(shipment, "500")
        post_value_delta(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(self.balance(self.inventory_account), Decimal("51500.00"))

        # التعديل التاني بيرجّع الرقم: بند الميناء يرجع صفر، فالإجمالي ١٬٠٠٠
        # تاني — قيد عكسي، لا تعديل للقيد الأول.
        cost.amount = Decimal("0")
        cost.save(update_fields=["amount"])
        post_value_delta(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        self.assertEqual(self.balance(self.inventory_account), Decimal("51000.00"))
        self.assertEqual(self.balance(self.accrued_account), Decimal("-1000.00"))
        self.assertEqual(shipment.posted_costs_total, Decimal("1000.00"))


class DeltaSplitBySoldQuantityTests(ValueDeltaBase):
    def test_unsold_shipment_takes_the_whole_delta_to_inventory(self):
        shipment = self.received_shipment()
        self.add_cost(shipment, "500")
        post_value_delta(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(self.balance(self.inventory_account), Decimal("51500.00"))
        self.assertEqual(self.balance(self.cogs_account), Decimal("0.00"))

    def test_fully_sold_shipment_takes_the_whole_delta_to_cogs(self):
        shipment = self.received_shipment()
        self.sell(shipment, quantity="100")
        inventory_before = self.balance(self.inventory_account)
        cogs_before = self.balance(self.cogs_account)

        self.add_cost(shipment, "500")
        post_value_delta(shipment.pk, company=self.company, actor=self.admin)

        # المخزون ما اتغيّرش (البضاعة خرجت)، والفرق كله تكلفة مبيعات.
        self.assertEqual(self.balance(self.inventory_account), inventory_before)
        self.assertEqual(self.balance(self.cogs_account), cogs_before + Decimal("500.00"))

    def test_half_sold_shipment_splits_the_delta(self):
        shipment = self.received_shipment()
        self.sell(shipment, quantity="50")
        inventory_before = self.balance(self.inventory_account)
        cogs_before = self.balance(self.cogs_account)

        self.add_cost(shipment, "500")
        post_value_delta(shipment.pk, company=self.company, actor=self.admin)

        # ٥٠ مباع من ١٠٠ ⇒ ٢٥٠ على تكلفة المبيعات و٢٥٠ على المخزون.
        self.assertEqual(self.balance(self.inventory_account), inventory_before + Decimal("250.00"))
        self.assertEqual(self.balance(self.cogs_account), cogs_before + Decimal("250.00"))


class DeltaGuardsTests(ValueDeltaBase):
    def test_shipment_not_received_is_rejected(self):
        shipment = self.arrived_shipment()
        with self.assertRaisesMessage(ValueError, "لم تُستلم"):
            post_value_delta(shipment.pk, company=self.company, actor=self.admin)

    def test_no_change_is_rejected(self):
        shipment = self.received_shipment()
        with self.assertRaisesMessage(ValueError, "لا فرق"):
            post_value_delta(shipment.pk, company=self.company, actor=self.admin)

    def test_api_action_posts_the_delta(self):
        shipment = self.received_shipment()
        self.add_cost(shipment, "500")

        response = self.client.post(
            f"/api/foreigntrade/shipments/{shipment.pk}/post-value-delta/",
            {"reason": "فرق ميناء"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance(self.inventory_account), Decimal("51500.00"))
