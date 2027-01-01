"""عكس مرتجع مورّد (FIFO): القيمة الدفترية ترجع بالظبط مع الكمية والطبقة.

رصيد ١٠٠ × ١٠٠ = ١٠٬٠٠٠ ← مرتجع ١٠ (٩٠ / ٩٬٠٠٠) ← عكس المرتجع. الكمية
كانت ترجع للطبقة وتزيد Stock.quantity وحده، وStock.book_value يبقى ناقصًا
١٬٠٠٠ — فيبقى الرقم المرصود أقل من طبقاته ومن 1200 بعد قيد العكس، وفرق
دائم في مطابقة المخزون وتقارير القيمة الدفترية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import reverse_purchase_return
from retail.costing import receive_stock, restore_receipt_layers
from retail.models import Product, Stock, StockCostLayer

DAY = datetime.date(2026, 6, 1)


def make_company():
    company = create_company_with_setup(name="شركة عكس مرتجع مورد")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ReturnReversalBookValueTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RBV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )

    def _posted_invoice(self, quantity="100", unit_cost="100"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(DAY),
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": quantity,
                        "unit_cost": unit_cost,
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _posted_return(self, invoice, quantity="10", unit_cost="100"):
        resp = self.client.post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_invoice": invoice.pk,
                "return_date": str(DAY),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": quantity,
                        "unit_cost": unit_cost,
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

    def _stock(self):
        rows = Stock.objects.filter(company=self.company, branch=self.branch, product=self.product)
        quantity = sum((row.quantity for row in rows), Decimal("0"))
        book_value = sum((row.book_value for row in rows), Decimal("0"))
        return quantity, book_value

    def _layers(self):
        rows = StockCostLayer.objects.filter(
            company=self.company, branch=self.branch, product=self.product, quantity__gt=0
        )
        quantity = sum((row.quantity for row in rows), Decimal("0"))
        value = sum((row.quantity * row.unit_cost for row in rows), Decimal("0"))
        return quantity, value

    def _gl_inventory(self):
        lines = effective_journal_lines(self.company).filter(account__code="1200")
        return (
            sum((line.debit for line in lines), Decimal("0")) - sum((line.credit for line in lines), Decimal("0"))
        ).quantize(Decimal("0.01"))

    def test_reversal_restores_book_value_with_the_quantity(self):
        invoice = self._posted_invoice()
        self.assertEqual(self._stock(), (Decimal("100.000"), Decimal("10000.00")))

        purchase_return = self._posted_return(invoice)
        self.assertEqual(self._stock(), (Decimal("90.000"), Decimal("9000.00")))

        reverse_purchase_return(purchase_return, user=self.user)

        purchase_return.refresh_from_db()
        self.assertEqual(purchase_return.status, PurchaseReturn.Status.REVERSED)
        # الكمية والقيمة الدفترية رجعتا بالظبط زي ما كانتا قبل المرتجع.
        self.assertEqual(self._stock(), (Decimal("100.000"), Decimal("10000.00")))
        # والطبقة نفسها رجعت بكميتها وتكلفتها، وقيمة الطبقات = book_value = 1200.
        self.assertEqual(self._layers(), (Decimal("100.000"), Decimal("10000.00")))
        self.assertEqual(self._gl_inventory(), Decimal("10000.00"))

    def test_restore_into_a_missing_layer_creates_it_with_its_value(self):
        """الطبقة الأصلية اختفت: الكمية تعود كطبقة جديدة — وقيمتها معها."""
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="grn-new-layer",
            created_by=self.user,
        )
        self.assertEqual(self._stock(), (Decimal("10.000"), Decimal("1000.00")))

        restore_receipt_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="grn-new-layer",
            created_by=self.user,
            removed_layers=[{"layer_id": 10**9, "quantity": "2", "unit_cost": "100"}],
        )

        self.assertEqual(self._stock(), (Decimal("12.000"), Decimal("1200.00")))
        self.assertEqual(self._layers(), (Decimal("12.000"), Decimal("1200.00")))
