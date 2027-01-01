"""ثلاثة عيوب من مراجعة التجارة الخارجية (١٩ ديسمبر): الإيراد الصافي، الكمية المحجوزة، وسعر الصرف.

الأرقام مكتوبة صريحة: شحنة ١٠٠ وحدة بعشرة دولارات وسعر صرف ٥٠ + شحن ١٬٠٠٠
تعني تكلفة وحدة واقعة ٥١٠ جنيهًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Currency, User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return

from .models import Shipment, ShipmentCost, ShipmentLine
from .services import create_invoice_from_shipment, receive_shipment, shipment_profitability


class ReviewBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة تجارة خارجية — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="trade-review-admin",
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
            name="صنف مستورد للمراجعة",
            sku="IMP-REV-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def received_shipment(self):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة مراجعة",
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
            quantity=Decimal("100"),
            unit_price=Decimal("10"),
        )
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def posted_invoice(self, shipment, *, quantity="40", unit_price="700", discount="0"):
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": shipment.lines.get().pk, "quantity": quantity, "unit_price": unit_price}],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
            discount_total=discount,
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.admin)
        return invoice


class ProfitabilityNetRevenueTests(ReviewBase):
    """M-043: إيراد الشحنة صافي خصم الفاتورة والمرتجعات المرحّلة، لا الإجمالي."""

    def test_invoice_discount_reduces_revenue_and_profit(self):
        shipment = self.received_shipment()
        self.posted_invoice(shipment, discount="2000")

        report = shipment_profitability(shipment)

        self.assertEqual(report["revenue"], "26000.00")  # ٢٨٬٠٠٠ − خصم ٢٬٠٠٠
        self.assertEqual(report["cogs"], "20400.00")  # ٤٠ × ٥١٠
        self.assertEqual(report["gross_profit"], "5600.00")

    def test_posted_return_reverses_revenue_and_its_cost(self):
        shipment = self.received_shipment()
        invoice = self.posted_invoice(shipment, discount="2000")
        # مرتجع ٢٥٪ من قيمة الفاتورة قبل الضريبة: ٦٬٥٠٠ من ٢٦٬٠٠٠ — ١٠ وحدات
        # بسعر ٦٥٠، وتكلفتها الفعلية ١٠ × ٥١٠ = ٥٬١٠٠ من بند المرتجع.
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date(2026, 12, 20),
            status=SalesReturn.Status.DRAFT,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("10"),
            unit_price=Decimal("650"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.admin)

        report = shipment_profitability(shipment)

        self.assertEqual(report["returns"], "6500.00")
        self.assertEqual(report["revenue"], "19500.00")
        self.assertEqual(report["cogs"], "15300.00")  # ٢٠٬٤٠٠ − تكلفة المرتجع ٥٬١٠٠
        self.assertEqual(report["gross_profit"], "4200.00")

    def test_reversed_return_does_not_touch_revenue(self):
        shipment = self.received_shipment()
        invoice = self.posted_invoice(shipment)
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date(2026, 12, 20),
            status=SalesReturn.Status.REVERSED,
            subtotal=Decimal("7000"),
            discount_total=Decimal("0"),
        )

        report = shipment_profitability(shipment)

        self.assertEqual(report["returns"], "0.00")
        self.assertEqual(report["revenue"], "28000.00")


class CancelledInvoiceReleasesQuantityTests(ReviewBase):
    """M-044: فاتورة بيع ملغاة لا تحجز كمية الشحنة للأبد."""

    def test_cancelled_invoice_returns_its_quantity(self):
        shipment = self.received_shipment()
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": shipment.lines.get().pk, "quantity": "40", "unit_price": "700"}],
            actor=self.admin,
            customer=self.customer,
        )
        line = shipment.lines.get()
        self.assertEqual(line.remaining_quantity, Decimal("60"))  # المسودة تحجز

        invoice.status = SalesInvoice.Status.CANCELLED
        invoice.save(update_fields=["status"])

        line = ShipmentLine.objects.get(pk=line.pk)
        self.assertEqual(line.remaining_quantity, Decimal("100"))
        self.assertEqual(line.sold_quantity, Decimal("0"))

    def test_full_quantity_can_be_invoiced_again_after_cancellation(self):
        shipment = self.received_shipment()
        line = shipment.lines.get()
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": line.pk, "quantity": "40", "unit_price": "700"}],
            actor=self.admin,
            customer=self.customer,
        )
        invoice.status = SalesInvoice.Status.CANCELLED
        invoice.save(update_fields=["status"])

        second = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[{"shipment_line": line.pk, "quantity": "100", "unit_price": "700"}],
            actor=self.admin,
            customer=self.customer,
        )

        self.assertEqual(second.subtotal, Decimal("70000.00"))


class ForeignCurrencyRateTests(ReviewBase):
    """M-045: شحنة بعملة أجنبية لا تُقيَّم ١:١ بصمت."""

    def test_foreign_currency_without_rate_is_refused(self):
        usd = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار", "name_en": "Dollar"})[0]

        response = self.client.post(
            "/api/foreigntrade/shipments/",
            {"company": self.company.pk, "reference": "شحنة دولار بلا سعر صرف", "currency": usd.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("exchange_rate", response.json())

    def test_foreign_currency_with_explicit_rate_is_accepted(self):
        usd = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار", "name_en": "Dollar"})[0]

        response = self.client.post(
            "/api/foreigntrade/shipments/",
            {"company": self.company.pk, "reference": "شحنة دولار بسعر صرف", "currency": usd.pk, "exchange_rate": "50"},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content)
