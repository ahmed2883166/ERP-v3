"""ربحية الشحنة: تكلفة المرتجع الفعلية + تقييد الفرع (بند ٢٣٦).

عيبان في `shipment_profitability` و`ProfitabilityViewSet`:

١) تكلفة المرتجع كانت نسبة من الإيراد:
   ``cogs += sale_cogs * (gross - sale_returns) / gross``
   وهي تفترض أن كل بنود الفاتورة بنفس الهامش. مرتجع البند الرخيص يُنقص
   التكلفة بنسبة البند الغالي فيُبالغ في الربح. التكلفة الفعلية محفوظة على
   بند المرتجع نفسه (``SalesReturnLine.cogs_amount``) وقت الترحيل.

٢) التقرير كان مقيّدًا بالشركة فقط: مستخدم مقيّد بفرع يقرأ إيراد وتكلفة
   وربح شحنات فروع أخرى في نفس الشركة، بينما قائمة الشحنات نفسها مصفّاة
   بالفرع (`ShipmentViewSet`).
"""

import datetime
from decimal import Decimal

from core.models import Branch, User
from retail.models import Product
from permissions.models import Permission, RolePermission
from permissions.services import assign_role
from rest_framework.test import APIClient
from retail.models import SalesInvoice, SalesReturn, SalesReturnLine
from retail.services import post_sales_return

from .models import Shipment, ShipmentLine
from .services import create_invoice_from_shipment, receive_shipment, shipment_profitability
from .tests import TradeBase


class ShipmentReturnCogsTests(TradeBase):
    def _shipment_with_two_margins(self):
        """شحنة بندين بهامشين مختلفين: A تكلفته ٥٠٠ وسعر بيعه ١٢٠٠، B تكلفته ٥٠٠٠ وسعره ٦٠٠٠."""
        product_b = Product.objects.create(
            company=self.company,
            name="صنف مستورد غالي",
            sku="IMP-2",
            purchase_price=Decimal("5000"),
            sale_price=Decimal("6000"),
            tax_rate=Decimal("0"),
        )
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة هامشين",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        line_a = ShipmentLine.objects.create(
            shipment=shipment, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        line_b = ShipmentLine.objects.create(
            shipment=shipment, product=product_b, quantity=Decimal("10"), unit_price=Decimal("100")
        )
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin), line_a, line_b

    def test_return_cogs_uses_actual_returned_cost_not_revenue_ratio(self):
        shipment, line_a, line_b = self._shipment_with_two_margins()
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[
                {"shipment_line": line_a.pk, "quantity": "2", "unit_price": "1200"},
                {"shipment_line": line_b.pk, "quantity": "2", "unit_price": "6000"},
            ],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        from retail.services import post_sales_invoice

        post_sales_invoice(invoice, created_by=self.admin)

        before = shipment_profitability(shipment)
        # ٢ × ٥٠٠ + ٢ × ٥٠٠٠ = ١١٬٠٠٠ تكلفة البيع، و١٤٬٤٠٠ إيراد.
        self.assertEqual(before["cogs"], "11000.00")
        self.assertEqual(before["gross_profit"], "3400.00")

        # مرتجع البند الرخيص وحده: ٢ × ١٢٠٠ = ٢٤٠٠ إيراد، وتكلفته ٢ × ٥٠٠ = ١٠٠٠.
        invoice_line_a = invoice.lines.get(product=self.product)
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date(2026, 12, 16),
            status=SalesReturn.Status.DRAFT,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=invoice_line_a,
            quantity=Decimal("2"),
            unit_price=Decimal("1200"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.admin)

        report = shipment_profitability(shipment)
        self.assertEqual(report["returns"], "2400.00")
        self.assertEqual(report["revenue"], "12000.00")
        # التكلفة الفعلية: ١١٬٠٠٠ − ١٬٠٠٠. النسبة القديمة كانت تعطي
        # ١١٬٠٠٠ × (١٤٬٤٠٠ − ٢٬٤٠٠) / ١٤٬٤٠٠ = ٩٬١٦٦٫٦٧ وتربح ٢٬٨٣٣٫٣٣.
        self.assertEqual(report["cogs"], "10000.00")
        self.assertEqual(report["gross_profit"], "2000.00")


class ProfitabilityBranchScopeTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع تاني")
        self.limited = User.objects.create_user(
            username="trade-profit-branch",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, self.roles["accountant"], self.company, self.branch)
        for permission in Permission.objects.filter(module__code="foreigntrade"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.other_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            reference="شحنة الفرع التاني",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=self.other_shipment, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        self.own_shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة فرعي",
            shipping_date=datetime.date(2026, 12, 1),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=self.own_shipment, product=self.product, quantity=Decimal("5"), unit_price=Decimal("10")
        )

    def _client(self):
        client = APIClient()
        client.force_authenticate(user=self.limited)
        return client

    def test_branch_restricted_user_sees_only_own_branch_shipments(self):
        response = self._client().get("/api/foreigntrade/profitability/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        rows = response.json()["rows"]
        self.assertEqual([row["shipment"] for row in rows], [self.own_shipment.pk])

    def test_branch_restricted_user_cannot_request_other_branch_shipment(self):
        response = self._client().get(f"/api/foreigntrade/profitability/?shipment={self.other_shipment.pk}")
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertEqual(response.json()["rows"], [])
        self.assertEqual(response.json()["included_count"], 0)
