"""مطابقة كشف حساب الشريك مع الدليل عند تسوية فواتير أجنبية بسعر مختلف."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


def past_today(days=30):
    """تاريخ مرجعي في الماضي بدل اليوم.

    حارس التاريخ المستقبلي يرفض أي مستند بتاريخ بعد اليوم، وهذه الوحدة تبني
    سيناريوها من اليوم + أيام (تسوية بعد يوم، إعادة تقييم بعد يومين)، فتقع
    في المستقبل. الإزاحة ثابتة فتحفظ المسافات بين التواريخ كما هي."""
    return datetime.date.today() - datetime.timedelta(days=days)



def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class FxPartnerStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = past_today()
        self.settle_day = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.settle_day, rate=Decimal("43")
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-FX",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="FX-1",
            purchase_price=Decimal("200"),
            sale_price=Decimal("300"),
            cost_method="FIFO",
        )

    def _sales_invoice(self, number, amount_fc):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal(amount_fc),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _statement(self, kind, partner, date_to):
        return partner_statement(self.company, kind, partner, self.today, date_to)

    def test_foreign_customer_settled_at_different_rate(self):
        invoice = self._sales_invoice("S-FX-1", "100")
        before = self._statement("customer", self.customer, self.today)
        self.assertEqual(before["closing_balance"], "4000.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4300"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": invoice.pk, "amount": "4300", "amount_fc": "100"}],
            created_by=self.user,
        )
        after = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-300"))

    def test_foreign_customer_partial_and_multi_invoice_one_receipt(self):
        first = self._sales_invoice("S-FX-A", "100")
        second = self._sales_invoice("S-FX-B", "50")
        # تحصيل جزئي من الأولى: 50$ بسعر 43.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": first.pk, "amount": "2150", "amount_fc": "50"}],
            created_by=self.user,
        )
        mid = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(Decimal(mid["closing_balance"]), gl(self.company, "1100"))
        self.assertEqual(mid["closing_balance"], "4000.00")
        # إيصال واحد يخصص باقي الأولى وكل الثانية.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4300"),
            receipt_date=self.settle_day,
            allocations=[
                {"invoice": first.pk, "amount": "2150", "amount_fc": "50"},
                {"invoice": second.pk, "amount": "2150", "amount_fc": "50"},
            ],
            created_by=self.user,
        )
        after = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-450"))

    def test_foreign_supplier_settled_at_different_rate_partial(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-1",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        before = self._statement("supplier", self.supplier, self.today)
        self.assertEqual(before["closing_balance"], "8000.00")
        self.assertEqual(gl(self.company, "2000"), Decimal("-8000"))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("4300"),
            allocations=[{"invoice": invoice.pk, "amount": "4300", "amount_fc": "100"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        after = self._statement("supplier", self.supplier, self.settle_day)
        self.assertEqual(after["closing_balance"], "4000.00")
        self.assertEqual(gl(self.company, "2000"), Decimal("-4000"))
        self.assertEqual(gl(self.company, "5710"), Decimal("300"))


class FxPartialSettlementCarryingTests(FxPartnerStatementTests):
    """إعادة تقييم + تسوية جزئية مخصصة: القيمة الدفترية للجزء المسدد
    بنسبة حصته من إعادة التقييم، وكشف الشريك والمستحق على الشاشة
    يطابقان الدليل بعد كل عملية لا بعد الأخيرة فقط."""

    def test_customer_revaluation_then_partial_collection_step_by_step(self):
        """فاتورة 25,000$ × 40 = 1,000,000؛ إعادة تقييم إلى 42
        (+50,000)؛ تحصيل جزئي مخصص 5,000$ نقدًا 210,000 (أصلي
        200,000 + حصة إعادة التقييم 10,000) → المتبقي 840,000."""
        from currency.services import revalue_open_invoices
        from retail.services import customer_outstanding, sales_invoice_payment_map

        invoice = self._sales_invoice("S-FX-PART", "25000")
        # 1) بعد الفاتورة.
        self.assertEqual(gl(self.company, "1100"), Decimal("1000000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("1000000.00"))
        self.assertEqual(self._statement("customer", self.customer, self.today)["closing_balance"], "1000000.00")
        # 2) بعد إعادة التقييم إلى 42.
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("42")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("1050000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("1050000.00"))
        self.assertEqual(self._statement("customer", self.customer, self.settle_day)["closing_balance"], "1050000.00")
        # 3) بعد تحصيل جزئي مخصص: نقد 210,000 = أصلي 200,000 + حصة 10,000.
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("210000"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": invoice.pk, "amount": "210000", "amount_fc": "5000"}],
            created_by=self.user,
        )
        self.assertEqual(receipt.settled_base, Decimal("200000"))
        self.assertEqual(receipt.settled_carrying, Decimal("210000"))
        self.assertEqual(gl(self.company, "1100"), Decimal("840000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("840000.00"))
        self.assertEqual(self._statement("customer", self.customer, self.settle_day)["closing_balance"], "840000.00")
        # خريطة السداد بالأصلي عمدًا (1,000,000 − 200,000): معاينة
        # إعادة التقييم والفرق المحقق يعتمدان على هذا المعنى؛
        # القيمة الدفترية 840,000 مكانها المستحق وكشف الشريك.
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("800000.00"),
        )

    def test_supplier_revaluation_then_partial_payment_step_by_step(self):
        """مرآة المورّد: فاتورة 25,000$ × 40 = 1,000,000؛ إعادة تقييم
        +50,000؛ دفعة جزئية مخصصة 5,000$ نقدًا 210,000 → 840,000."""
        from currency.services import revalue_open_invoices
        from purchasing.services import purchase_invoice_payment_map, supplier_outstanding

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-PART",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("25000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-1000000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("1000000.00"))
        self.assertEqual(self._statement("supplier", self.supplier, self.today)["closing_balance"], "1000000.00")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("42")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-1050000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("1050000.00"))
        self.assertEqual(self._statement("supplier", self.supplier, self.settle_day)["closing_balance"], "1050000.00")
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("210000"),
            allocations=[{"invoice": invoice.pk, "amount": "210000", "amount_fc": "5000"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(payment.settled_base, Decimal("200000"))
        self.assertEqual(payment.settled_carrying, Decimal("210000"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-840000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("840000.00"))
        self.assertEqual(self._statement("supplier", self.supplier, self.settle_day)["closing_balance"], "840000.00")
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("840000.00"),
        )


class FxUnallocatedPoolCarryingTests(FxPartnerStatementTests):
    """تحصيل/دفعة بلا تخصيص بعد إعادة التقييم: النقد في التجمع
    يُخصم من القيمة الدفترية كاملة، فالمستحق والأعمار وكشف الشريك
    تطابق الدليل معًا (لا توزيع متناسب يخصم فرق إعادة التقييم مرتين)."""

    def test_customer_unallocated_collection_after_revaluation(self):
        from currency.services import revalue_open_invoices
        from reports.services import ar_aging
        from retail.services import customer_outstanding

        self._sales_invoice("S-FX-POOL", "25000")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("42")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("1050000"))
        # تحصيل جزئي بلا تخصيص على فاتورة: نقد 210,000.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("210000"),
            receipt_date=self.settle_day,
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("840000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("840000.00"))
        self.assertEqual(self._statement("customer", self.customer, self.settle_day)["closing_balance"], "840000.00")
        self.assertEqual(Decimal(ar_aging(self.company, self.settle_day)["total"]), Decimal("840000.00"))
        # إكمال التحصيل بلا تخصيص أيضًا: لا يبقى فرق إعادة تقييم معلق.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("840000"),
            receipt_date=self.settle_day,
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
        self.assertEqual(self._statement("customer", self.customer, self.settle_day)["closing_balance"], "0.00")
        self.assertEqual(Decimal(ar_aging(self.company, self.settle_day)["total"]), Decimal("0.00"))

    def test_supplier_unallocated_payment_after_revaluation(self):
        from currency.services import revalue_open_invoices
        from purchasing.services import supplier_outstanding
        from reports.services import ap_aging

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-POOL",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("25000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("42")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-1050000"))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("210000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("-840000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("840000.00"))
        self.assertEqual(self._statement("supplier", self.supplier, self.settle_day)["closing_balance"], "840000.00")
        self.assertEqual(Decimal(ap_aging(self.company, self.settle_day)["total"]), Decimal("840000.00"))


class FxSupplierCarryingTests(FxPartnerStatementTests):
    def test_revalued_supplier_remaining_equals_gl_before_and_after_settlement(self):
        """فاتورة 50,000 أُعيد تقييمها إلى 55,000 ثم سُددت نقدًا 56,000:
        المستحق قبل السداد 55,000 = رصيد 2000، وبعدها صفر، والفرق 1,000 خسارة 5710."""
        from currency.services import revalue_open_invoices
        from purchasing.services import purchase_invoice_payment_map, supplier_outstanding

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-CARRY",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("125"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-50000"))
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("44")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-55000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("55000.00"))
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("55000.00"),
        )
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("56000"),
            allocations=[{"invoice": invoice.pk, "amount": "56000", "amount_fc": "1250"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        # 5710 = خسارة إعادة التقييم 5,000 + الخسارة المحققة عند السداد 1,000.
        self.assertEqual(gl(self.company, "5710"), Decimal("6000"))

    def test_bug046_revalued_supplier_statement_matches_gl_after_settlement(self):
        """BUG-046: فاتورة 50,000 أُعيد تقييمها إلى 55,000 ثم سُددت نقدًا 56,000:
        كشف المورّد يجب أن يخصم القيمة الدفترية 55,000 لا الأصلية 50,000،
        فيطابق رصيد 2000 (صفر)، وكشف فترة لاحقة يبدأ برصيد افتتاحي صفر."""
        from currency.services import revalue_open_invoices

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-BUG046",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("125"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("44")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-55000"))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("56000"),
            allocations=[{"invoice": invoice.pk, "amount": "56000", "amount_fc": "1250"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        after = self._statement("supplier", self.supplier, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(Decimal(after["closing_balance"]), -gl(self.company, "2000"))
        # كشف فترة تبدأ بعد السداد: الافتتاحي صفر لا 5,000 فرق.
        later_from = self.settle_day + datetime.timedelta(days=1)
        later_to = later_from + datetime.timedelta(days=30)
        later = partner_statement(self.company, "supplier", self.supplier, later_from, later_to)
        self.assertEqual(later["opening_balance"], "0.00")
        self.assertEqual(later["closing_balance"], "0.00")

    def test_bug046_statement_without_journal_link_uses_carrying_not_original(self):
        """BUG-046 (المسار الاحتياطي): حركة الخزينة بلا قيد مرتبط
        (الحقل nullable — بيانات قديمة/مستوردة) كانت تُسقط الكشف إلى
        settled_base الأصلي 50,000 بدل القيمة الدفترية 55,000 فيختلف
        عن 2000 بمقدار فرق إعادة التقييم. يجب أن يخصم الكشف القيمة
        الدفترية المسددة حتى بلا قيد."""
        from currency.services import revalue_open_invoices

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-BUG046B",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("125"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("44")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("56000"),
            allocations=[{"invoice": invoice.pk, "amount": "56000", "amount_fc": "1250"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        # القيد نفسه باقٍ في الدليل (رصيد 2000 صفر)، لكن رابط القيد مفقود.
        txn = payment.treasury_transaction
        txn.journal_entry = None
        txn.save(update_fields=["journal_entry"])
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        after = self._statement("supplier", self.supplier, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(Decimal(after["closing_balance"]), -gl(self.company, "2000"))

    def test_bug046_legacy_payment_without_carrying_derives_from_allocations(self):
        """BUG-046 (صفوف قديمة): دفعة أُنشئت قبل الإصلاح بلا
        settled_carrying وبلا رابط قيد يجب أن يخصم الكشف القيمة
        الدفترية 55,000 المشتقة من التخصيص + إعادة التقييم، لا
        الأصلية 50,000."""
        from currency.services import revalue_open_invoices

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-BUG046-LEGACY",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("125"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("44")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("56000"),
            allocations=[{"invoice": invoice.pk, "amount": "56000", "amount_fc": "1250"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        # محاكاة صف قديم: بلا settled_carrying وبلا رابط قيد.
        payment.settled_carrying = None
        payment.save(update_fields=["settled_carrying"])
        txn = payment.treasury_transaction
        txn.journal_entry = None
        txn.save(update_fields=["journal_entry"])
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        after = self._statement("supplier", self.supplier, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(Decimal(after["closing_balance"]), -gl(self.company, "2000"))
        later_from = self.settle_day + datetime.timedelta(days=1)
        later_to = later_from + datetime.timedelta(days=30)
        later = partner_statement(self.company, "supplier", self.supplier, later_from, later_to)
        self.assertEqual(later["opening_balance"], "0.00")

    def test_bug046_customer_receipt_without_journal_link_uses_carrying(self):
        """BUG-046 — الوجه المتماثل للعميل: فاتورة 100$ أُعيد تقييمها
        من 4,000 إلى 4,300 ثم حُصلت 4,300؛ بلا رابط قيد يجب أن يخصم
        الكشف 4,300 لا 4,000 فيطابق 1100."""
        from currency.services import revalue_open_invoices

        invoice = self._sales_invoice("S-FX-BUG046", "100")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("43")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("4300"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4300"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": invoice.pk, "amount": "4300", "amount_fc": "100"}],
            created_by=self.user,
        )
        txn = receipt.treasury_transaction
        txn.journal_entry = None
        txn.save(update_fields=["journal_entry"])
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        after = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(Decimal(after["closing_balance"]), gl(self.company, "1100"))


class FxSettlementReversalTests(FxPartnerStatementTests):
    def _assert_reclassification_reversed(self, txn, settlement_reversal):
        from accounting.models import JournalEntry

        original = JournalEntry.objects.get(
            company=self.company,
            source_type="fx_unrealized_reclass",
            source_id=str(txn.journal_entry_id),
            reversal_of__isnull=True,
        )
        self.assertEqual(original.status, JournalEntry.Status.REVERSED)
        reversal = JournalEntry.objects.get(reversal_of=original)
        self.assertEqual(reversal.entry_date, settlement_reversal.entry_date)

    def test_receipt_reversal_puts_realized_gain_back_in_unrealized(self):
        from currency.services import revalue_open_invoices
        from retail.services import reverse_customer_receipt

        invoice = self._sales_invoice("S-FX-REVERSE", "500")
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("42")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "4720"), Decimal("-1000"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("6300"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": invoice.pk, "amount": "6300", "amount_fc": "150"}],
            created_by=self.user,
        )
        self.assertEqual(gl(self.company, "4720"), Decimal("-700"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-300"))
        reversed_receipt = reverse_customer_receipt(receipt, created_by=self.user)
        self._assert_reclassification_reversed(receipt.treasury_transaction, reversed_receipt.reversal_entry)
        self.assertEqual(gl(self.company, "4720"), Decimal("-1000"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0"))
        self.assertEqual(gl(self.company, "1100"), Decimal("21000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))

    def test_supplier_payment_reversal_puts_realized_gain_back_in_unrealized(self):
        from currency.services import revalue_open_invoices
        from purchasing.services import reverse_supplier_payment

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(invoice=invoice, product=self.product, quantity=1, unit_cost=Decimal("500"))
        post_purchase_invoice(invoice, user=self.user)
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("38")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "4720"), Decimal("-1000"))
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("5700"),
            allocations=[{"invoice": invoice.pk, "amount": "5700", "amount_fc": "150"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "4720"), Decimal("-700"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-300"))
        reversed_payment = reverse_supplier_payment(payment, user=self.user)
        self._assert_reclassification_reversed(payment.treasury_transaction, reversed_payment.reversal_entry)
        self.assertEqual(gl(self.company, "4720"), Decimal("-1000"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-19000"))
