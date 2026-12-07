"""مطابقة نهائية لنشاط المبيعات: فواتير وإيصالات ومرتجع وتحصيل
أجنبي جزئي، بحيث يطابق رصيد العميل الفرعي حساب 1100، وتطابق
حسابات الإيراد والضريبة والتكلفة وفرق العملة ميزان المراجعة.

الأرقام محسوبة يدويًا:
- شراء 30×50 + ضريبة 14% = 1,710 (مخزون 1,500 + مدخلات 210)،
  وسداد المورد كاملًا.
- فاتورة محلية 10×100 + 14% = 1,140، وفاتورة 5×100 + 14% = 570.
- مرتجع وحدتين من الأولى = 228.
- إيصال محلي جزئي 700.
- فاتورة خدمة أجنبية 200$ + 14% = 228$ بسعر 40 = 9,120
  (إيراد 8,000 + ضريبة 1,120).
- تحصيل أجنبي جزئي 114$ بسعر 43 = 4,902 نقدًا؛ قيمته الدفترية
  114×40 = 4,560 وفرق عملة رابح 342.
المتبقي على العميل: محلي 1,140+570−228−700 = 782، وأجنبي
4,560، والإجمالي 5,342 = رصيد 1100.
"""

import datetime
from decimal import Decimal

from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_customer_with_opening, create_supplier_with_opening
from reports.services import partner_statement
from reports.tests_activity_scenarios import ActivityScenarioBase, YEAR
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice, sales_invoice_payment_map
from retail.costing import stock_value


class SalesFinalReconciliationTests(ActivityScenarioBase):
    def test_invoices_receipts_return_fx_partial_subsidiary_equals_gl(self):
        ctx = self.make_company(activities=("retail",), opening="100000")
        customer = create_customer_with_opening(company=ctx.company, name="عميل مطابقة", opening_balance=0)
        supplier = create_supplier_with_opening(company=ctx.company, name="مورد مطابقة", opening_balance=0)
        product = Product.objects.create(
            company=ctx.company,
            name="صنف مطابقة",
            sku="SCN-SALES-REC",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
        )
        service = Product.objects.create(
            company=ctx.company,
            name="خدمة مطابقة",
            sku="SCN-SALES-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
            is_service=True,
        )
        usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=ctx.company, currency=usd, rate_date=datetime.date(YEAR, 1, 15), rate=Decimal("40")
        )
        ExchangeRate.objects.create(
            company=ctx.company, currency=usd, rate_date=datetime.date(YEAR, 1, 25), rate=Decimal("43")
        )

        self.purchase_product(
            ctx, supplier, product, quantity="30", unit_cost="50", date=datetime.date(YEAR, 1, 5), tax_rate="14"
        )
        self.supplier_payment(ctx, supplier, "1710", datetime.date(YEAR, 1, 6))

        def local_invoice(quantity, day):
            invoice = self.post_ok(
                ctx,
                "/api/retail/invoices/",
                {
                    "branch": ctx.branch.pk,
                    "customer": customer.pk,
                    "payment_method": "CREDIT",
                    "invoice_date": f"{YEAR}-01-{day:02d}",
                    "lines": [
                        {"product": product.pk, "quantity": str(quantity), "unit_price": "100", "tax_rate": "14"}
                    ],
                },
                status=201,
            )
            self.post_sales_invoice(ctx, invoice["id"])
            return SalesInvoice.objects.get(pk=invoice["id"])

        first = local_invoice(10, 10)
        second = local_invoice(5, 12)

        sales_return = self.post_ok(
            ctx,
            "/api/retail/returns/",
            {
                "branch": ctx.branch.pk,
                "customer": customer.pk,
                "sales_invoice": first.pk,
                "return_date": f"{YEAR}-01-14",
                "lines": [
                    {
                        "product": product.pk,
                        "invoice_line": first.lines.first().pk,
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "14",
                    }
                ],
            },
            status=201,
        )
        self.post_ok(ctx, f"/api/retail/returns/{sales_return['id']}/post/")
        self.customer_receipt(ctx, customer, "700", datetime.date(YEAR, 1, 20))

        fx_invoice = SalesInvoice.objects.create(
            company=ctx.company,
            branch=ctx.branch,
            customer=customer,
            number="S-REC-FX",
            invoice_date=datetime.date(YEAR, 1, 15),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=fx_invoice,
            product=service,
            quantity=Decimal("1"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("14"),
        )
        post_sales_invoice(fx_invoice, created_by=ctx.admin)
        create_customer_receipt(
            company=ctx.company,
            branch=ctx.branch,
            customer=customer,
            treasury_account=ctx.cash,
            amount=Decimal("4902"),
            receipt_date=datetime.date(YEAR, 1, 25),
            allocations=[{"invoice": fx_invoice.pk, "amount": "4902", "amount_fc": "114"}],
            created_by=ctx.admin,
        )

        # الرصيد الفرعي بثلاث طرق = دفتر 1100.
        self.assert_money(customer_outstanding(ctx.company, customer), "5342")
        statement = partner_statement(
            ctx.company, "customer", customer, datetime.date(YEAR, 1, 1), datetime.date(YEAR, 12, 31)
        )
        self.assert_money(statement["closing_balance"], "5342")
        payment_map = sales_invoice_payment_map(ctx.company, [first, second, fx_invoice])
        remaining_total = sum(Decimal(str(row["remaining_amount"])) for row in payment_map.values())
        self.assert_money(remaining_total, "5342")
        self.assert_money(self.gl(ctx.company, "1100"), "5342")

        # الإيراد والضريبة والتكلفة وفرق العملة في الدليل والميزان.
        self.assert_money(self.gl(ctx.company, "4000"), "-9300")
        self.assert_money(self.gl(ctx.company, "2100"), "-1092")
        self.assert_money(self.gl(ctx.company, "5000"), "650")
        self.assert_money(self.gl(ctx.company, "4710"), "-342")
        rows = self.assert_trial_balance(ctx.company)
        for code, expected in (
            ("1100", "5342"),
            ("4000", "-9300"),
            ("2100", "-1092"),
            ("5000", "650"),
            ("4710", "-342"),
            ("1200", "850"),
            ("2000", "0"),
        ):
            self.assert_money(rows[code]["balance"], expected)

        stock = Stock.objects.get(company=ctx.company, branch=ctx.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("17.000"))
        self.assert_money(stock_value(ctx.company, ctx.branch, product), "850")
        self.assert_cash_matches_gl(ctx, "103892")
        self.assert_journals_balanced(ctx.company)
