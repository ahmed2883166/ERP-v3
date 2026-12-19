"""fixes9 بنود 15/17/18 + امتداد 11 + نطاق فرع كشف الشريك/AP aging."""

import datetime
from decimal import Decimal

from accounting.services import effective_journal_lines, get_account, reverse_journal
from core.models import Branch
from core.services import create_fiscal_year
from partners.services import (
    _adjust_opening_balance,
    create_customer_with_opening,
    create_supplier_with_opening,
)
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierPayment,
)
from purchasing.services import (
    create_supplier_payment,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from reports.services import ap_aging, partner_statement
from reports.tests_tax import TaxReportBase
from retail.costing import receive_stock, stock_value
from retail.models import (
    CustomerReceipt,
    DeliveryNote,
    DeliveryNoteLine,
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockCostLayer,
)
from retail.services import (
    approve_sales_invoice,
    cancel_delivery_note,
    create_customer_receipt,
    customer_outstanding,
    post_delivery_note,
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice_and_returns,
    submit_sales_invoice,
)
from tax.services import seed_tax_codes
from treasury.models import TreasuryAccount


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((l.debit - l.credit for l in lines), Decimal("0"))


class Fixes9RestBase(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        codes = {c.code: c for c in seed_tax_codes(self.company)}
        self.code_sched = codes["VAT-5-SCHEDULE"]  # 5% غير قابلة للاسترداد

    def _product(self, sku, method="FIFO"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("200"),
            cost_method=method,
        )

    def _treasury(self, branch, balance="100000"):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=f"صندوق {branch.pk}",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal(balance),
        )

    def _sales_invoice(self, number, branch, product, qty, customer=None):
        inv = SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=customer or self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=inv, product=product, quantity=Decimal(qty), unit_price=Decimal("200"), tax_rate=Decimal("0")
        )
        submit_sales_invoice(inv, user=self.user)
        approve_sales_invoice(inv, user=self.approver)
        post_sales_invoice(inv, created_by=self.user)
        line.refresh_from_db()
        return inv, line


class OpeningScenarioTests(Fixes9RestBase):
    def test_credit_customer_and_debit_supplier_opening(self):
        cust = create_customer_with_opening(company=self.company, name="عميل دائن", opening_balance=Decimal("-3000"))
        supp = create_supplier_with_opening(company=self.company, name="مورّد مدين", opening_balance=Decimal("-2000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("-3000"))
        self.assertEqual(gl(self.company, "2000"), Decimal("2000"))
        self.assertEqual(customer_outstanding(self.company, cust), Decimal("-3000"))
        self.assertEqual(supplier_outstanding(self.company, supp), Decimal("-2000"))

    def test_partial_settlement_of_opening_then_new_invoice(self):
        cust = create_customer_with_opening(company=self.company, name="عميل افتتاحي", opening_balance=Decimal("5000"))
        cash = self._treasury(self.branch)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=cust,
            treasury_account=cash,
            amount=Decimal("2000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(customer_outstanding(self.company, cust), Decimal("3000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("3000"))
        product = self._product("OP1")
        receive_stock(
            company=self.company, branch=self.branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("50")
        )
        self._sales_invoice("INV-OP", self.branch, product, 5, customer=cust)  # 1000
        self.assertEqual(customer_outstanding(self.company, cust), Decimal("4000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))

    def test_partner_balance_vs_gl_after_adjustment_and_reversal(self):
        cust = create_customer_with_opening(company=self.company, name="عميل تعديل", opening_balance=Decimal("5000"))
        _adjust_opening_balance(
            partner=cust, kind="customer", new_opening_balance=Decimal("-1000"), reason="تصحيح", actor=self.user
        )
        cust.refresh_from_db()
        self.assertEqual(cust.opening_balance, Decimal("-1000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("-1000"))
        self.assertEqual(customer_outstanding(self.company, cust), Decimal("-1000"))
        # عكس إيصال تسوية يعيد الرصيد كما كان ويطابق الدليل.
        cust2 = create_customer_with_opening(company=self.company, name="عميل عكس", opening_balance=Decimal("4000"))
        cash = self._treasury(self.branch)
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=cust2,
            treasury_account=cash,
            amount=Decimal("1500"),
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(customer_outstanding(self.company, cust2), Decimal("2500"))
        receipt.refresh_from_db()
        reverse_journal(receipt.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(customer_outstanding(self.company, cust2), Decimal("4000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("-1000") + Decimal("4000"))


class NonRecoverableLayerTests(Fixes9RestBase):
    def _buy_direct(self, product, number):
        inv = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, number=number, invoice_date=self.today
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=inv,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.code_sched,
        )
        post_purchase_invoice(inv, user=self.user)
        return inv, line

    def _partial_return(self, inv, line, product, number):
        pret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            return_date=self.today,
            purchase_invoice=inv,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pret,
            product=product,
            invoice_line=line,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
        )
        post_purchase_return(pret, user=self.user)

    def test_fifo_direct_and_partial_return_subledger_equals_gl(self):
        product = self._product("NR-FIFO")
        inv, line = self._buy_direct(product, "PI-NR1")  # 1000 + 50 غير قابلة
        self.assertEqual(gl(self.company, "1200"), Decimal("1050"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1050"))
        self._partial_return(inv, line, product, "PR-NR1")  # 4×105
        self.assertEqual(gl(self.company, "1200"), Decimal("630"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("630"))

    def test_avg_direct_and_partial_return_subledger_equals_gl(self):
        product = self._product("NR-AVG", method="AVG")
        inv, line = self._buy_direct(product, "PI-NR2")
        self.assertEqual(gl(self.company, "1200"), Decimal("1050"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1050"))
        self._partial_return(inv, line, product, "PR-NR2")
        self.assertEqual(gl(self.company, "1200"), Decimal("630"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("630"))

    def test_grn_linked_invoice_adjusts_layer(self):
        product = self._product("NR-GRN")
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-NR",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-NR",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        self.assertEqual(gl(self.company, "1200"), Decimal("1000"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1000"))
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-NR3",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=inv,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.code_sched,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(inv, user=self.user)
        self.assertEqual(gl(self.company, "1200"), Decimal("1050"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("1050"))
        self._partial_return(inv, line, product, "PR-NR3")
        self.assertEqual(gl(self.company, "1200"), Decimal("630"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("630"))


class LayerRestorationTests(Fixes9RestBase):
    def _layers(self, product):
        return [
            (l.pk, l.quantity, l.unit_cost)
            for l in StockCostLayer.objects.filter(company=self.company, branch=self.branch, product=product).order_by(
                "id"
            )
        ]

    def _stock_two_layers(self, product):
        receive_stock(
            company=self.company, branch=self.branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("50")
        )
        receive_stock(
            company=self.company, branch=self.branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("70")
        )

    def test_partial_return_then_reverse_remainder_exact_layers(self):
        product = self._product("LR1")
        self._stock_two_layers(product)
        before = self._layers(product)
        inv, line = self._sales_invoice("INV-LR", self.branch, product, 12)
        self.assertEqual(line.cogs_amount, Decimal("640"))
        sret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=inv,
            number="SR-LR",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=sret, product=product, invoice_line=line, quantity=Decimal("5"), unit_price=Decimal("200")
        )
        post_sales_return(sret, created_by=self.user)
        reverse_sales_invoice_and_returns(inv, created_by=self.user, reason="عكس مرتبط في اختبار")
        self.assertEqual(self._layers(product), before)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("20"))

    def test_delivery_note_cancel_exact_layers(self):
        product = self._product("LR2")
        self._stock_two_layers(product)
        before = self._layers(product)
        order = SalesOrder.objects.create(
            company=self.company, branch=self.branch, customer=self.customer, number="SO-LR", order_date=self.today
        )
        ol = SalesOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("12"), unit_price=Decimal("200")
        )
        note = DeliveryNote.objects.create(
            company=self.company,
            branch=self.branch,
            sales_order=order,
            number="DN-LR",
            delivery_date=self.today,
        )
        DeliveryNoteLine.objects.create(delivery_note=note, order_line=ol, product=product, quantity=Decimal("12"))
        post_delivery_note(note, created_by=self.user)
        cancel_delivery_note(note, created_by=self.user)
        self.assertEqual(self._layers(product), before)


class BranchMismatchAndStatementTests(Fixes9RestBase):
    def test_supplier_payment_and_customer_receipt_branch_mismatch_refused(self):
        supp = create_supplier_with_opening(company=self.company, name="مورّد فرع", opening_balance=Decimal("5000"))
        cust = create_customer_with_opening(company=self.company, name="عميل فرع", opening_balance=Decimal("5000"))
        cash_b = self._treasury(self.branch_b)
        with self.assertRaises(ValueError):
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=supp,
                treasury_account=cash_b,
                payment_date=self.today,
                amount=Decimal("1000"),
                user=self.user,
            )
        with self.assertRaises(ValueError):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=cust,
                treasury_account=cash_b,
                amount=Decimal("1000"),
                receipt_date=self.today,
                created_by=self.user,
            )
        self.assertEqual(SupplierPayment.objects.filter(company=self.company).count(), 0)
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 0)
        cash_a = self._treasury(self.branch)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supp,
            treasury_account=cash_a,
            payment_date=self.today,
            amount=Decimal("1000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(SupplierPayment.objects.filter(company=self.company).count(), 1)

    def test_partner_statement_and_ap_aging_branch_reconcile(self):
        # افتتاحي بلا فرع 700 + فاتورة فرع أ 1000 + فاتورة فرع ب 2000 (مورّد)
        supp = create_supplier_with_opening(company=self.company, name="مورّد كشف", opening_balance=Decimal("700"))
        product = self._product("ST1")
        for branch, number, qty in ((self.branch, "PI-ST-A", "10"), (self.branch_b, "PI-ST-B", "20")):
            inv = PurchaseInvoice.objects.create(
                company=self.company, branch=branch, supplier=supp, number=number, invoice_date=self.today
            )
            PurchaseInvoiceLine.objects.create(
                invoice=inv, product=product, quantity=Decimal(qty), unit_cost=Decimal("100"), tax_rate=Decimal("0")
            )
            post_purchase_invoice(inv, user=self.user)
        date_from, date_to = self.today - datetime.timedelta(days=30), self.today + datetime.timedelta(days=30)
        stmt_a = partner_statement(self.company, "supplier", supp, date_from, date_to, branch=self.branch)
        stmt_b = partner_statement(self.company, "supplier", supp, date_from, date_to, branch=self.branch_b)
        stmt_all = partner_statement(self.company, "supplier", supp, date_from, date_to)
        self.assertEqual(Decimal(stmt_a["closing_balance"]), Decimal("1000"))
        self.assertEqual(Decimal(stmt_b["closing_balance"]), Decimal("2000"))
        self.assertEqual(Decimal(stmt_all["closing_balance"]), Decimal("3700"))
        self.assertEqual(
            Decimal(stmt_a["closing_balance"]) + Decimal(stmt_b["closing_balance"]) + Decimal("700"),
            Decimal(stmt_all["closing_balance"]),
        )
        aging_a = ap_aging(self.company, self.today, branch=self.branch)
        aging_b = ap_aging(self.company, self.today, branch=self.branch_b)
        aging_all = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(aging_a["total"]), Decimal("1000"))
        self.assertEqual(Decimal(aging_b["total"]), Decimal("2000"))
        self.assertEqual(Decimal(aging_all["total"]), Decimal("3700"))


class CrossCompanyReceiptTests(Fixes9RestBase):
    def test_receipt_for_other_company_customer_refused_no_journal(self):
        from accounting.models import JournalEntry
        from accounting.services import seed_default_chart
        from core.services import create_company_with_setup

        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(other)
        foreign_customer = create_customer_with_opening(
            company=other, name="عميل غريب", opening_balance=Decimal("5000")
        )
        cash = self._treasury(self.branch)
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post(
            f"/api/retail/customer-receipts/?company={self.company.pk}",
            {
                "branch": self.branch.pk,
                "customer": foreign_customer.pk,
                "treasury_account": cash.pk,
                "receipt_date": str(self.today),
                "amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        # المورّد المتماثل في خدمة الدفع.
        foreign_supplier = create_supplier_with_opening(
            company=other, name="مورّد غريب", opening_balance=Decimal("5000")
        )
        with self.assertRaises(ValueError):
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=foreign_supplier,
                treasury_account=cash,
                payment_date=self.today,
                amount=Decimal("1000"),
                user=self.user,
            )
        self.assertEqual(SupplierPayment.objects.filter(company=self.company).count(), 0)
