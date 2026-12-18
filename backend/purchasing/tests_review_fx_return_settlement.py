"""مراجعة 2026-12-13 — القسم الأول، البند 3:
سداد فاتورة شراء أجنبية بعد مرتجع وإعادة تقييم.

السيناريو المذكور في التقرير: شراء 100$ بسعر 40، مرتجع 40$، إعادة تقييم
بسعر 50، ثم سداد 60$ بسعر 50. المطلوب: رصيد 2000 ينتهي صفرًا، والخسارة
المحققة 600 بالضبط، بلا ربح وهمي ولا رصيد مقلوب — أي أن فرق العملة عند
السداد لا يحسب نصيب المرتجع مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from purchasing.tests import make_company
from retail.models import Product
from treasury.models import TreasuryAccount


class ForeignPurchaseReturnSettlementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.usd = get_or_create_currency("USD")
        cls.today = datetime.date.today()
        cls.day1 = cls.today - datetime.timedelta(days=4)
        cls.day2 = cls.today - datetime.timedelta(days=3)
        cls.day3 = cls.today - datetime.timedelta(days=2)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="FX-R",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )
        ExchangeRate.objects.create(company=cls.company, currency=cls.usd, rate_date=cls.day1, rate=Decimal("40"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()
        self.usd.refresh_from_db()

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def test_fifo_return_reversal_restores_each_split_receipt_layer(self):
        from purchasing.services import reverse_purchase_return
        from retail.costing import stock_value
        from retail.models import StockCostLayer

        self.product.cost_method = "FIFO"
        self.product.save(update_fields=["cost_method"])
        rate = Decimal("3.799670")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.day1).update(rate=rate)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=rate,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("3"), unit_cost=Decimal("10"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(invoice.total, Decimal("113.99"))
        self.assertEqual(self._gl("1200"), Decimal("113.99"))
        self.assertEqual(self._gl("2000"), Decimal("-113.99"))
        layers = StockCostLayer.objects.filter(
            company=self.company, product=self.product, source_type="purchase_invoice_line", source_id=str(line.pk)
        ).order_by("pk")
        before = list(layers.values_list("pk", "quantity", "unit_cost"))
        self.assertEqual(
            [(qty, cost) for _, qty, cost in before],
            [(Decimal("2"), Decimal("37.9967")), (Decimal("1"), Decimal("37.9966"))],
        )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("113.99"))
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.day2,
        )
        item = PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("3"),
            unit_cost=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        item.refresh_from_db()
        self.assertEqual(item.removed_cost, Decimal("113.99"))
        self.assertEqual(len(item.removed_layers), 2)
        self.assertTrue(all(qty == 0 for qty in layers.values_list("quantity", flat=True)))
        # A legacy return without allocations must not guess a split.
        PurchaseReturnLine.objects.filter(pk=item.pk).update(removed_layers=[])
        with self.assertRaisesMessage(ValueError, "المرتجع القديم لا يحفظ توزيع الكمية"):
            reverse_purchase_return(pr, user=self.user)
        self.assertTrue(all(qty == 0 for qty in layers.values_list("quantity", flat=True)))
        PurchaseReturnLine.objects.filter(pk=item.pk).update(removed_layers=item.removed_layers)
        reverse_purchase_return(pr, user=self.user)
        self.assertEqual(list(layers.values_list("pk", "quantity", "unit_cost")), before)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("113.99"))
        self.assertEqual(self._gl("1200"), Decimal("113.99"))

    def test_foreign_invoice_allocates_one_rounding_remainder_across_lines(self):
        from retail.costing import stock_value
        from retail.models import StockCostLayer

        self.product.cost_method = "FIFO"
        self.product.save(update_fields=["cost_method"])
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("3.799670"),
        )
        for _ in range(3):
            PurchaseInvoiceLine.objects.create(
                invoice=invoice,
                product=self.product,
                quantity=1,
                unit_cost=Decimal("0.01"),
            )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(invoice.total, Decimal("0.11"))
        self.assertEqual(self._gl("2000"), Decimal("-0.11"))
        self.assertEqual(self._gl("1200"), Decimal("0.11"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.11"))
        self.assertEqual(StockCostLayer.objects.filter(company=self.company, product=self.product).count(), 3)

    def test_foreign_return_can_infer_invoice_from_the_line(self):
        from purchasing.services import reverse_purchase_return

        rate = Decimal("50")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.day1).update(rate=rate)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=rate,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1000"), unit_cost=Decimal("1")
        )
        post_purchase_invoice(invoice, user=self.user)
        pr = PurchaseReturn.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, return_date=self.day2
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr, product=self.product, invoice_line=line, quantity=Decimal("400"), unit_cost=Decimal("1")
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        debit = effective_journal_lines(self.company).get(entry=pr.journal_entry, account__code="2000").debit
        self.assertEqual(debit, Decimal("20000.00"))
        self.assertEqual(self._gl("2000"), Decimal("-30000.00"))
        self.assertEqual(pr.purchase_invoice_id, invoice.pk)
        self.assertEqual(pr.journal_entry.currency_id, self.usd.pk)
        reverse_purchase_return(pr, user=self.user)
        self.assertEqual(self._gl("2000"), Decimal("-50000.00"))

    def test_full_return_uses_the_rate_on_the_original_journal(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1000"), unit_cost=Decimal("1")
        )
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day2, rate=Decimal("62"))
        PurchaseInvoice.objects.filter(pk=invoice.pk).update(exchange_rate=Decimal("62"))
        pr = PurchaseReturn.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, return_date=self.day2
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("1000"),
            unit_cost=Decimal("1"),
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertEqual(
            (pr.total, self._gl("2000"), self._gl("1200")), (Decimal("40000.00"), Decimal("0"), Decimal("0"))
        )
        self.assertEqual(self._gl("4710"), Decimal("0"))
        self.assertEqual(self._gl("5710"), Decimal("0"))

    def test_pay_after_return_and_revaluation_clears_payable(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # المستحق بالأساسي 4,000 (= 100$ × 40).
        self.assertEqual(self._gl("2000"), Decimal("-4000.00"))

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.day2,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("40"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        # المرتجع 40$ بسعر الفاتورة 40 = 1,600 مدين 2000.
        self.assertEqual(self._gl("2000"), Decimal("-2400.00"))

        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("50"))
        revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)
        # المتبقي 60$ × 50 = 3,000 → خسارة غير محققة 600.
        self.assertEqual(self._gl("2000"), Decimal("-3000.00"))

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("3000"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "3000"}],
            confirm_negative_treasury=True,
        )
        # الذمة صفر، والخسارة المحققة 600 (لا ربح وهمي ولا رصيد مقلوب).
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
        self.assertEqual(self._gl("5710"), Decimal("600.00"))
        self.assertEqual(self._gl("4710"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_unallocated_payment_after_return_and_revaluation(self):
        """سداد على مستوى المورّد بلا تخصيص (المسار اليومي): الذمة تُقفل،
        والمستحق الفرعي يطابق 2000، وفرق العملة لا يُحتسب مرتين."""
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.day2,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("40"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("50"))
        revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("3000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
