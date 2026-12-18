from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import ChartOfAccount
from accounting.services import get_account
from partners.services import create_customer_with_opening
from printing.documents import build_sales_invoice
from retail.costing import receive_stock
from retail.models import PosSession, Product, ProductBatch, SalesInvoice, SalesReturn, SalesReturnLine, StockCostLayer
from retail.services import (
    _invoice_commercial_amount_shares,
    compute_return_totals,
    pos_sale,
    post_sales_return,
    preview_pos_sale,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse

D = Decimal


class PosFEFOSplitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
        )
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.wh = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="A", name="مخزن البيع")
        cls.other_wh = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن آخر")
        cls.today = timezone.localdate()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف متتبع",
            sku="FEFO",
            tracking_mode=Product.TrackingMode.BATCH,
            cost_method="FIFO",
            purchase_price=D("0.10"),
            sale_price=D("0.03"),
            tax_rate=D("14"),
        )

    def _batch(self, label, qty, days, *, cost="0.10", warehouse=None, tagged=True):
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=label,
            quantity=D(qty),
            expiry_date=None if days is None else self.today + timedelta(days=days),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse or self.wh,
            product=self.product,
            quantity=D(qty),
            unit_cost=D(cost),
            source_type="test",
            source_id=label,
            batch=batch if tagged else None,
        )
        return batch

    def _items(self, qty="2", **values):
        return [{"product": self.product.pk, "quantity": qty, **values}]

    def _sale(self, items, **kwargs):
        values = {"payment_method": "CASH", "treasury_account": self.cash, **kwargs}
        return pos_sale(
            company=self.company,
            branch=self.branch,
            created_by=self.user,
            customer=self.customer,
            items=items,
            warehouse=self.wh,
            **values,
        )

    def _return(self, invoice, rows):
        r = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
            treasury_account=self.cash,
        )
        for original, qty, attrs in rows:
            SalesReturnLine.objects.create(
                sales_return=r,
                product=original.product,
                invoice_line=original,
                quantity=D(qty),
                unit_price=original.unit_price,
                tax_rate=original.tax_rate,
                **attrs,
            )
        return post_sales_return(r, created_by=self.user)

    def test_valid_layers_only_fefo_and_print_one_commercial_line(self):
        self._batch("EXPIRED", "5", -1)
        self._batch("OTHER-WH", "5", 0, warehouse=self.other_wh)
        later = self._batch("LATER", "1", 5, cost="0.20")
        earlier = self._batch("EARLIER", "1", 2, cost="0.10")
        self._batch("NO-EXPIRY", "5", None)
        items = self._items()
        preview = preview_pos_sale(company=self.company, customer=self.customer, items=items)
        invoice = self._sale(
            items,
            payment_method="MIXED",
            payments=[
                {"method": "CASH", "treasury_account": self.cash, "amount": D("0.03")},
                {"method": "BANK", "treasury_account": self.bank, "amount": D("0.04")},
            ],
        )
        self.assertEqual(D(preview["total"]), invoice.total)
        self.assertEqual(invoice.tax_total, D("0.01"))
        self.assertEqual(invoice.total, D("0.07"))
        self.assertEqual(
            list(invoice.lines.order_by("pk").values_list("batch_id", "cogs_amount")),
            [(earlier.pk, D("0.10")), (later.pk, D("0.20"))],
        )
        self.assertEqual(len(build_sales_invoice(invoice, self.company, "normal")["rows"]), 1)
        self.assertEqual(StockCostLayer.objects.get(batch__batch_number="OTHER-WH").quantity, D("5"))

    def test_refuses_unproven_warehouse_quantity_without_posting(self):
        batch = self._batch("LEGACY", "5", 1, tagged=False)
        with self.assertRaisesRegex(ValueError, "المثبتة"):
            self._sale(self._items())
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, D("5"))
        self.assertEqual(self._sale(self._items(batch=batch.pk)).lines.get().batch_id, batch.pk)

    def test_historic_batch_and_paid_price_tax_on_multiple_partial_returns(self):
        first = self._batch("B1", "1", 1)
        second = self._batch("B2", "1", 2)
        invoice = self._sale(self._items())
        a, b = invoice.lines.order_by("pk")
        ret1 = self._return(invoice, [(a, "0.5", {})])
        ret2 = self._return(invoice, [(a, "0.5", {}), (b, "1", {})])
        self.assertEqual(ret1.total + ret2.total, invoice.total)
        self.assertEqual(ret1.tax_total + ret2.tax_total, invoice.tax_total)
        self.assertEqual(ret1.lines.get().batch_id, first.pk)
        self.assertEqual(set(ret2.lines.values_list("batch_id", flat=True)), {first.pk, second.pk})
        self.assertTrue(all(row.unit_price == D("0.03") for ret in [ret1, ret2] for row in ret.lines.all()))
        with self.assertRaises(ValueError):
            self._return(invoice, [(a, "0.1", {})])

    def test_mixed_rates_line_discount_document_discount_and_override_permissions(self):
        self._batch("B1", "1", 1)
        self._batch("B2", "1", 2)
        product_b = Product.objects.create(
            company=self.company,
            name="بلا تتبع",
            sku="NORMAL",
            sale_price=D("0.25"),
            tax_rate=D("5"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.wh,
            product=product_b,
            quantity=D("2"),
            unit_cost=D("0.10"),
            source_type="test",
            source_id="normal",
        )
        items = self._items(discount_amount="0.01") + [{"product": product_b.pk, "quantity": 1}]
        with self.assertRaisesRegex(ValueError, "صلاحية"):
            self._sale(items)
        preview = preview_pos_sale(
            company=self.company,
            customer=self.customer,
            items=items,
            can_override_price=True,
            invoice_discount=D("0.03"),
        )
        invoice = self._sale(items, can_override_price=True, invoice_discount=D("0.03"))
        self.assertEqual(invoice.total, D(preview["total"]))
        self.assertEqual(invoice.tax_total, D(preview["tax_total"]))
        self.assertEqual(invoice.discount_total, D("0.03"))
        split = invoice.lines.filter(product=self.product)
        self.assertEqual(sum(line.discount_amount for line in split), D("0.01"))
        shares = _invoice_commercial_amount_shares(invoice)
        self.assertEqual(sum(discount for discount, _ in shares.values()), invoice.discount_total_fc)
        self.assertEqual(sum(tax for _, tax in shares.values()), invoice.tax_total_fc)

    def test_linked_return_books_updated_slice_net_to_its_own_revenue_account(self):
        self._batch("B1", "1", 1)
        self._batch("B2", "1", 2)
        other_revenue = ChartOfAccount.objects.create(
            company=self.company,
            code="4777",
            name_ar="إيراد الصنف الآخر",
            kind=ChartOfAccount.Kind.REVENUE,
        )
        other = Product.objects.create(
            company=self.company,
            name="صنف ثانٍ",
            sku="OTHER",
            sale_price=D("0.05"),
            tax_rate=D("0"),
            revenue_account=other_revenue,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.wh,
            product=other,
            quantity=D("1"),
            unit_cost=D("0.10"),
            source_type="test",
            source_id="other-revenue",
        )
        invoice = self._sale(
            self._items(discount_amount="0.02") + [{"product": other.pk, "quantity": 1}],
            can_override_price=True,
        )
        split = invoice.lines.filter(product=self.product).order_by("pk").first()
        regular = invoice.lines.get(product=other)
        returned = self._return(invoice, [(split, "1", {}), (regular, "1", {})])
        self.assertEqual(returned.subtotal, D("0.07"))
        self.assertEqual(returned.journal_entry.lines.get(account__code="4000").debit, D("0.02"))
        self.assertEqual(returned.journal_entry.lines.get(account=other_revenue).debit, D("0.05"))

    def test_return_totals_persist_and_do_not_repeat_discount_on_same_objects(self):
        self.product.sale_price = D("1.00")
        self.product.save(update_fields=["sale_price"])
        self._batch("B1", "1", 1)
        self._batch("B2", "1", 2)
        invoice = self._sale(self._items(discount_amount="0.20"), invoice_discount=D("0.20"), can_override_price=True)
        sold = invoice.lines.order_by("pk").first()
        returned = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
            treasury_account=self.cash,
        )
        line = SalesReturnLine.objects.create(
            sales_return=returned,
            invoice_line=sold,
            product=self.product,
            quantity=D("1"),
            unit_price=sold.unit_price,
            tax_rate=sold.tax_rate,
            discount_amount=D("0.10"),
        )
        same_lines = [line]
        for _ in range(2):
            compute_return_totals(returned, lines=same_lines)
            self.assertEqual((returned.subtotal, returned.tax_total, returned.total), (D("0.70"), D("0.10"), D("0.80")))
            self.assertEqual(
                (line.line_total, line.pos_expected_net, line.discount_amount), (D("0.70"), D("0.80"), D("0.10"))
            )
            stored = SalesReturnLine.objects.get(pk=line.pk)
            self.assertEqual(
                (stored.line_total, stored.pos_tax_amount, stored.discount_amount, stored.tax_rate),
                (D("0.70"), D("0.11"), D("0.10"), D("14")),
            )
