"""بند ١٣ (حرج): مرتجع أجنبي ثم سداد الباقي كان يترك رصيدًا شبحيًا.

السيناريو: فاتورة 100$ بسعر 40 → إعادة تقييم 42 → تحصيل 50$ → مرتجع
25$ → تحصيل الباقي 25$. نصيب المرتجع من فروق إعادة التقييم يخرج معه
من 4720/5720، فلا يجوز أن يُحسب مرة ثانية في القيمة الدفترية للمتبقي
عند السداد الأخير. قبل الإصلاح: 1100 = −50 و4720 مدين 50، والكشف
والأعمار صفر — أي دفتر لا يطابق كشف العميل.

ونفس المعادلة في الشراء (مرآة): 200$ ثم سداد ومرتجع وسداد الباقي كان
يترك 2000 مدينًا 100 ومستحق المورّد سالبًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from reports.services import ap_aging, ar_aging, partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import create_customer_receipt, post_sales_invoice, post_sales_return
from treasury.models import TreasuryAccount

from .tests import make_company


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


DAY_0 = datetime.date(2026, 5, 4)
DAY_1 = datetime.date(2026, 5, 5)
DAY_2 = datetime.date(2026, 5, 6)


class ForeignReturnThenSettleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("42"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("43"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد تصدير", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    # ------------------------------------------------------------------
    # البيع
    # ------------------------------------------------------------------
    def _sales_invoice_100_usd(self):
        product = Product.objects.create(
            company=self.company,
            name="خدمة تصدير",
            sku="FX-RET-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-FX-GHOST",
            invoice_date=DAY_0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice, line, product

    def _sales_return_25_usd(self, invoice, line, product):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="SR-FX-GHOST",
            return_date=DAY_2,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=product,
            invoice_line=line,
            quantity=Decimal("25"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        return sales_return

    def test_sale_revalue_partial_return_then_settle_leaves_no_ghost_balance(self):
        invoice, line, product = self._sales_invoice_100_usd()
        self.assertEqual(gl(self.company, "1100"), Decimal("4000.00"))

        # إعادة تقييم 42: الذمة 4200 وغير المحقق 200 على 4720.
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("4200.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-200.00"))

        # تحصيل 50$ بسعر 43 = 2,150 نقدًا؛ الدفترية المسددة 2,100.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=DAY_2,
            allocations=[{"invoice": invoice.pk, "amount": "2150", "amount_fc": "50"}],
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("2100.00"))

        # مرتجع 25$ بقيمته الدفترية 25×42 = 1,050.
        self._sales_return_25_usd(invoice, line, product)
        self.assertEqual(gl(self.company, "1100"), Decimal("1050.00"))

        # تحصيل الباقي 25$ بسعر 43 = 1,075 نقدًا. القيمة الدفترية 1,050
        # فيُغلق 1100 تمامًا ويبقى ربح محقق 25.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1075"),
            receipt_date=DAY_2,
            allocations=[{"invoice": invoice.pk, "amount": "1075", "amount_fc": "25"}],
            created_by=self.user,
        )
        # لا رصيد شبحي: الذمة صفر، ولا غير محقق متبقٍّ، والكشف والأعمار صفر.
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0.00"))
        statement = partner_statement(self.company, "customer", self.customer, DAY_0, DAY_2)
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("0.00"))
        aging = ar_aging(self.company, DAY_2)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))

    # ------------------------------------------------------------------
    # الشراء (المرآة)
    # ------------------------------------------------------------------
    def _purchase_invoice_200_usd(self):
        product = Product.objects.create(
            company=self.company,
            name="بضاعة تصدير",
            sku="FX-RET-GOODS",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-GHOST",
            invoice_date=DAY_0,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("200"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice, line, product

    def _purchase_return_50_usd(self, invoice, line, product):
        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-FX-GHOST",
            return_date=DAY_2,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=product,
            invoice_line=line,
            quantity=Decimal("50"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(purchase_return, user=self.user)
        return purchase_return

    def test_purchase_revalue_partial_return_then_settle_leaves_no_ghost_balance(self):
        invoice, line, product = self._purchase_invoice_200_usd()
        self.assertEqual(gl(self.company, "2000"), Decimal("-8000.00"))

        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-8400.00"))

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=DAY_2,
            amount=Decimal("4200"),
            allocations=[{"invoice": invoice.pk, "amount": "4200", "amount_fc": "100"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200.00"))

        # مرتجع 50$ من المتبقي بقيمته الدفترية 50×42 = 2,100.
        self._purchase_return_50_usd(invoice, line, product)
        self.assertEqual(gl(self.company, "2000"), Decimal("-2100.00"))

        # سداد الباقي 50$ بسعر 43 = 2,150 نقدًا؛ الدفترية 2,100.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=DAY_2,
            amount=Decimal("2150"),
            allocations=[{"invoice": invoice.pk, "amount": "2150", "amount_fc": "50"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        statement = partner_statement(self.company, "supplier", self.supplier, DAY_0, DAY_2)
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("0.00"))
        aging = ap_aging(self.company, DAY_2)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))


class ForeignAutoAllocationTests(TestCase):
    """بند ١٦: تحصيل فاتورة أجنبية كاملة بلا تخصيص كان يُرفض
    «أكبر من المستحق» لأن المتبقي بالأساسي 4,000 والنقد 4,400 بسعر
    يوم التحصيل 44 — أي 100$ كاملة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("44"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل دولار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        product = Product.objects.create(
            company=self.company,
            name="خدمة دولار",
            sku="FX-AUTO-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-FX-AUTO",
            invoice_date=DAY_0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=product,
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()

    def test_full_foreign_collection_without_allocation_settles_the_invoice(self):
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4400"),
            receipt_date=DAY_2,
            allocations=None,
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        # 4,400 نقدًا مقابل قيمة دفترية 4,000 = ربح فرق عملة محقق 400.
        self.assertEqual(gl(self.company, "4710"), Decimal("-400.00"))
        self.assertEqual(self.invoice.receipt_allocations.count(), 1)
        allocation = self.invoice.receipt_allocations.first()
        self.assertEqual(allocation.amount_fc, Decimal("100.00"))


class ForeignAmountOnScreenTests(TestCase):
    """بند ١٥ (جانب الخادم): التخصيص بمبلغ أجنبي صريح يحفظ المتبقي
    الصحيح؛ وبلا المبلغ الأجنبي كان يُشتق بسعر رسمي فينحرف المتبقي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("42"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل بنك", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        product = Product.objects.create(
            company=self.company,
            name="خدمة بنك",
            sku="FX-BANK-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-FX-BANK",
            invoice_date=DAY_0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=product,
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()

    def test_explicit_foreign_amount_keeps_the_remaining_foreign_balance(self):
        # سداد فعلي 50$ بسعر بنك 43 = 2,150 نقدًا، والسعر الرسمي 42.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=DAY_1,
            allocations=[{"invoice": self.invoice.pk, "amount": "2150", "amount_fc": "50"}],
            created_by=self.user,
        )
        allocation = self.invoice.receipt_allocations.first()
        self.assertEqual(allocation.amount_fc, Decimal("50.00"))
        # المتبقي الأجنبي 50$ بالضبط (لا 51.19$ المشتقة من السعر الرسمي).
        remaining_base = self.invoice.total - self.invoice.wht_amount
        remaining_fc = self.invoice.total_fc * ((remaining_base - allocation.settled_base) / remaining_base)
        self.assertEqual(Decimal(remaining_fc).quantize(Decimal("0.01")), Decimal("50.00"))
        # الفاتورة بلا إعادة تقييم، فالمتبقي بالأساسي 2,000 (50$ × 40).
        self.assertEqual(gl(self.company, "1100"), Decimal("2000.00"))
        # الحالة العملية كاملة: سداد الجزء الباقي 50$ بسعر 43 = 2,150 يُقفل الفاتورة
        # تمامًا (قيمة دفترية 2,000 وربح محقق 150) ولا يبقى رصيد شبحي.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=DAY_1,
            allocations=[{"invoice": self.invoice.pk, "amount": "2150", "amount_fc": "50"}],
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0.00"))
        statement = partner_statement(self.company, "customer", self.customer, DAY_0, DAY_1)
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("0.00"))


class ForeignDiscountServiceReturnTests(TestCase):
    """بند ١٤ كامل: خصم مستند + بند خدمة + إعادة تقييم + مرتجع جزئي + سداد الباقي.

    الثابت: بعد إغلاق الفاتورة لا يبقى غير محقق في 5720 ولا ربح فرق
    عملة وهمي في 4710 — كل نصيب إعادة تقييم خرج مع مرتجعه أو سداده.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("42"))
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد خصم", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.goods = Product.objects.create(
            company=self.company,
            name="بضاعة خصم",
            sku="FX-DISC-GOODS",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="FIFO",
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة خصم",
            sku="FX-DISC-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )

    def test_discount_service_revaluation_partial_return_then_settlement(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-DISC",
            invoice_date=DAY_0,
            currency=self.usd,
            exchange_rate=Decimal("40"),
            discount_total=Decimal("800"),  # 20$ خصم مستند بسعر 40
        )
        goods_line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.goods, quantity=Decimal("100"), unit_cost=Decimal("1"), tax_rate=Decimal("0")
        )
        service_line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_fc, Decimal("180.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-7200.00"))

        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-7560.00"))
        self.assertEqual(gl(self.company, "5720"), Decimal("360.00"))

        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-FX-DISC",
            return_date=DAY_1,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=self.goods,
            invoice_line=goods_line,
            quantity=Decimal("50"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=self.service,
            invoice_line=service_line,
            quantity=Decimal("50"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(purchase_return, user=self.user)
        # لا ربح فرق عملة محقق من المرتجع: نصيبه من إعادة التقييم خرج من 5720.
        self.assertEqual(gl(self.company, "4710"), Decimal("0.00"))

        remaining = -gl(self.company, "2000")
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=DAY_1,
            amount=remaining,
            allocations=[
                {"invoice": invoice.pk, "amount": str(remaining), "amount_fc": str(remaining / Decimal("42"))}
            ],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "5720"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))


class ForeignServiceReturnTests(TestCase):
    """بند ١٤ — بند خدمة: مرتجع بند خدمة أجنبي بعد إعادة تقييم لا يولّد
    ربح فرق عملة وهميًا؛ نصيبه من الفرق يخرج من 5720 فقط."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("42"))
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد خدمات", opening_balance=0)

    def test_foreign_service_return_after_revaluation_releases_5720_not_4710(self):
        service = Product.objects.create(
            company=self.company,
            name="خدمة أجنبية",
            sku="FX-SVC-RET",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-SVC",
            invoice_date=DAY_0,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=service,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(gl(self.company, "2000"), Decimal("-4000.00"))

        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200.00"))
        self.assertEqual(gl(self.company, "5720"), Decimal("200.00"))

        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-FX-SVC",
            return_date=DAY_1,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=service,
            invoice_line=line,
            quantity=Decimal("50"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(purchase_return, user=self.user)
        # 50$ خدمة بقيمة دفترية 2,100 ونصيب إعادة تقييم 100: يخرج من 5720
        # (يبقى 100) ولا يدخل 4710 إطلاقًا — لا ربح وهمي.
        self.assertEqual(gl(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "5720"), Decimal("100.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-2100.00"))
