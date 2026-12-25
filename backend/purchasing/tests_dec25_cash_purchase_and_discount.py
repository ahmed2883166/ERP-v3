"""الشراء النقدي + خصم البند + تقسيم الضريبة على فاتورة مخصومة (بند ٢٥ ديسمبر).

ثلاثة أشياء كانت ناقصة أو غلط على main:
١) شراء نقدي: لا حقل ولا مسار — كل فاتورة ذمة تُقفل بدفعة يدوية منفصلة.
٢) خصم المورّد على فاتورة مرتبطة بإذن استلام كان يخرج القيد غير متوازن:
   فرق السعر لم يكن يخصم الخصم، فيزيد المدين على الدائن بمقدار الخصم.
٣) تقسيم الضريبة إلى قابل/غير قابل للاسترداد كان يُحسب قبل الخصم،
   فيزيد غير القابل ويصير القابل سالبًا (أو يُرسمل على المخزون أكثر من
   الضريبة المُرحّلة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierAdvanceConsumption,
    SupplierPayment,
)
from purchasing.services import (
    create_supplier_advance,
    post_purchase_invoice,
    post_purchase_return,
    reverse_purchase_invoice,
    supplier_outstanding,
)
from purchasing.tests import make_approver, make_company
from retail.models import Product
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), D("0"))


class PurchaseBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد نقدي", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=D("0"),
        )

        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="C25-1",
            purchase_price=D("100"),
            sale_price=D("150"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()
        # الرصيد يأتي من قيد قبض فعلي: حارس الرصيد السالب يقرأ رصيد الدفتر
        # لحساب 1000 لا حقل current_balance، فتمويل الحقل وحده لا يكفي.
        post_treasury_transaction(
            company=cls.company,
            treasury_account=cls.cash,
            kind="RECEIPT",
            amount=D("20000"),
            transaction_date=cls.today,
            description="تمويل الصندوق لاختبارات الشراء النقدي",
            created_by=cls.user,
        )
        cls._seq = 0

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice(self, *, quantity="10", unit_cost="100", tax_rate="0", line_discount=None, **extra):
        type(self)._seq += 1
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-C25-{type(self)._seq}",
            invoice_date=self.today,
            **extra,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D(quantity),
            unit_cost=D(unit_cost),
            tax_rate=D(tax_rate),
            **({"discount_amount": D(line_discount)} if line_discount is not None else {}),
        )
        return invoice


class CashPurchaseTests(PurchaseBase):
    def test_cash_purchase_pays_the_supplier_in_the_same_posting(self):
        invoice = self._invoice(payment_method=PurchaseInvoice.PaymentMethod.CASH, treasury_account=self.cash)
        post_purchase_invoice(invoice, user=self.user)

        # الذمة أُقفلت بالكامل: لا مستحق على المورّد من هذه الفاتورة.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), D("0.00"))
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
        # النقد خرج فعلًا من الخزينة، وحركة الخزينة مربوطة بدفعة المورّد.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("19000.00"))
        payment = SupplierPayment.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertEqual(payment.amount, D("1000.00"))
        self.assertEqual(payment.payment_date, self.today)

    def test_cash_purchase_without_treasury_is_refused_with_no_effect(self):
        invoice = self._invoice(payment_method=PurchaseInvoice.PaymentMethod.CASH)
        with self.assertRaisesMessage(ValueError, "خزينة"):
            post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertIsNone(invoice.journal_entry_id)
        self.assertEqual(gl(self.company, "1200"), D("0.00"))
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
        self.assertFalse(SupplierPayment.objects.filter(company=self.company, supplier=self.supplier).exists())

    def test_cash_invoice_cannot_be_reversed_before_its_payment(self):
        invoice = self._invoice(payment_method=PurchaseInvoice.PaymentMethod.CASH, treasury_account=self.cash)
        post_purchase_invoice(invoice, user=self.user)
        with self.assertRaisesMessage(ValueError, "الفاتورة عليها دفعة"):
            reverse_purchase_invoice(invoice, user=self.user)

    def test_credit_invoice_keeps_the_payable(self):
        invoice = self._invoice()
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), D("1000.00"))
        self.assertFalse(SupplierPayment.objects.filter(company=self.company, supplier=self.supplier).exists())


class LineDiscountTests(PurchaseBase):
    def test_line_discount_is_taxed_on_the_net(self):
        invoice = self._invoice(tax_rate="14", line_discount="100")
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        # subtotal = صافي البنود بعد خصم البند وقبل خصم المستند.
        self.assertEqual(invoice.subtotal, D("900.00"))
        self.assertEqual(invoice.tax_total, D("126.00"))
        self.assertEqual(invoice.total, D("1026.00"))
        # المخزون دخل بصافي البند بعد خصمه، والضريبة على الأساس الصحيح.
        self.assertEqual(gl(self.company, "1200"), D("900.00"))
        self.assertEqual(gl(self.company, "2100"), D("126.00"))
        self.assertEqual(gl(self.company, "2000"), D("-1026.00"))

    def test_document_and_line_discount_do_not_double_count(self):
        invoice = self._invoice(tax_rate="14", line_discount="50", discount_amount=D("100"))
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        # صافي البنود 950، خصم المستند 100 ⇒ الأساس 850، ضريبة 119.
        self.assertEqual(invoice.tax_total, D("119.00"))
        self.assertEqual(invoice.total, D("969.00"))
        self.assertEqual(gl(self.company, "1200"), D("850.00"))
        self.assertEqual(gl(self.company, "2000"), D("-969.00"))
        line = invoice.lines.get()
        self.assertEqual(line.doc_discount_share, D("100.00"))

    def test_non_recoverable_tax_splits_on_the_discounted_base(self):
        code = TaxCode.objects.create(
            company=self.company,
            code="SCH5",
            name="ضريبة جدول ٥٪",
            rate=D("5"),
            category=TaxCode.Category.SCHEDULE,
            is_recoverable=False,
        )
        invoice = self._invoice(tax_rate="5", line_discount="100")
        invoice.lines.update(tax_code=code)
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        # الأساس 900 ⇒ ضريبة 45، كلها غير قابلة ⇒ تُرسمل على المخزون.
        self.assertEqual(invoice.tax_total, D("45.00"))
        self.assertEqual(gl(self.company, "2100"), D("0.00"))
        self.assertEqual(gl(self.company, "1200"), D("945.00"))
        self.assertEqual(gl(self.company, "2000"), D("-945.00"))


class GrnInvoiceDiscountTests(PurchaseBase):
    """فاتورة على إذن استلام + خصم مورّد: القيد كان يخرج غير متوازن."""

    def _order_and_grn(self, qty="10", unit_cost="100"):
        from purchasing.services import post_goods_receipt

        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-C25-{qty}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = order.lines.create(product=self.product, quantity=D(qty), unit_cost=D(unit_cost), tax_rate=D("0"))
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-C25-{qty}",
            receipt_date=self.today,
            status=GoodsReceiptNote.Status.DRAFT,
        )
        grl = grn.lines.create(
            purchase_order_line=pol, product=self.product, received_quantity=D(qty), unit_cost=D(unit_cost)
        )
        post_goods_receipt(grn, user=self.user)
        return order, grn, pol, grl

    def test_invoice_with_discount_on_a_receipt_posts_balanced(self):
        order, grn, pol, grl = self._order_and_grn()
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-C25-GRN",
            invoice_date=self.today,
            discount_amount=D("50"),
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=D("10"),
            unit_cost=D("100"),
            tax_rate=D("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total, D("950.00"))
        # إذن الاستلام قيّد 1000 على 2020؛ الفاتورة تخفضه وتحمّل الخصم
        # على فرق السعر (5100) بالسالب، والذمة 950 فقط.
        self.assertEqual(gl(self.company, "2020"), D("0.00"))
        self.assertEqual(gl(self.company, "5100"), D("-50.00"))
        self.assertEqual(gl(self.company, "2000"), D("-950.00"))
        entry = JournalEntry.objects.get(pk=invoice.journal_entry_id)
        debit = sum((line.debit for line in entry.lines.all()), D("0"))
        credit = sum((line.credit for line in entry.lines.all()), D("0"))
        self.assertEqual(debit, credit)


class PurchaseReturnDiscountShareTests(PurchaseBase):
    def test_returns_take_the_discount_share_without_leftover(self):
        invoice = self._invoice(quantity="10", unit_cost="100", tax_rate="14", discount_amount=D("100"))
        post_purchase_invoice(invoice, user=self.user)
        line = invoice.lines.get()

        def do_return(quantity, number):
            pr = PurchaseReturn.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                purchase_invoice=invoice,
                number=number,
                return_date=self.today,
            )
            PurchaseReturnLine.objects.create(
                purchase_return=pr,
                product=self.product,
                invoice_line=line,
                quantity=D(quantity),
                unit_cost=D("100"),
                tax_rate=D("14"),
            )
            post_purchase_return(pr, user=self.user)
            pr.refresh_from_db()
            return pr

        first = do_return("4", "PR-C25-1")
        second = do_return("6", "PR-C25-2")
        # الفاتورة 1026: مرتجع 4 يأخذ 40 من الخصم (360 + 50.40 ضريبة)،
        # ومرتجع 6 يأخذ الباقي 60 بالضبط (540 + 75.60).
        self.assertEqual(first.subtotal, D("400.00"))
        self.assertEqual(first.total, D("410.40"))
        self.assertEqual(second.subtotal, D("600.00"))
        self.assertEqual(second.total, D("615.60"))
        self.assertEqual(first.total + second.total, invoice.total)
        self.assertEqual(gl(self.company, "2000"), D("0.00"))


class LineDiscountReturnTests(PurchaseBase):
    """خصم بند + مرتجع كامل: لا أثر متبقٍّ على الذمة ولا فرق سعر وهمي.

    الخصم كان يُحسب مرتين — مرة في صافي بند المرتجع ومرة في خصم المستند —
    فيبقى على 2000 أثر ويظهر فرق سعر على 5100 وضريبة مدخلات ناقصة.
    """

    def test_full_return_of_a_line_discounted_invoice_clears_everything(self):
        invoice = self._invoice(quantity="10", unit_cost="100", tax_rate="14", line_discount="100")
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total, D("1026.00"))
        line = invoice.lines.get()

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-LD-1",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=D("10"),
            unit_cost=D("100"),
            tax_rate=D("14"),
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()

        # نصيب المرتجع من خصم بند الفاتورة محفوظ على بند المرتجع.
        self.assertEqual(pr.lines.get().discount_amount, D("100.00"))
        self.assertEqual(pr.subtotal, D("900.00"))
        self.assertEqual(pr.total, D("1026.00"))
        # المرتجع الكامل يمحو أثر الفاتورة بالكامل: لا ذمة، لا ضريبة مدخلات
        # معلّقة، لا فرق سعر وهمي، ولا مخزون.
        for code in ("2000", "2100", "5100", "4200", "5200", "1200"):
            self.assertEqual(gl(self.company, code), D("0.00"), code)


class LegacyInvoiceDiscountTests(PurchaseBase):
    """فاتورة أُرحّلت قبل هجرة purchasing/0032: حقلّا الخصم صفر رغم خصم المستند.

    الترحيل القديم كان يحفظ خصم المستند على رأس الفاتورة فقط، فبندها يقرأ
    صفرًا. المرتجع حينها يقارن طبقة المخزون (سُجّلت بالصافي ٩٠) بسعر البند
    قبل الخصم (١٠٠) فيسجّل فرق سعر وهميًا، بينما إجماليات المرتجع في نفس
    الوقت تأخذ الخصم بنسبة المستند — مخزون وذمة لا يتفقان في نفس القيد.
    """

    def test_old_invoice_return_derives_the_document_discount_share(self):
        invoice = self._invoice(quantity="10", unit_cost="100", tax_rate="14", discount_amount=D("100"))
        post_purchase_invoice(invoice, user=self.user)
        line = invoice.lines.get()
        # الترحيل الحالي يحفظ نصيب البند (٤٠ من ١٠٠) — نؤكده ثم نُفرّغه
        # لمحاكاة بند رُحّل قبل الهجرة.
        self.assertEqual(line.doc_discount_share, D("100.00"))
        PurchaseInvoiceLine.objects.filter(pk=line.pk).update(discount_amount=D("0"), doc_discount_share=D("0"))
        line.refresh_from_db()

        def variance():
            return sum((gl(self.company, code) for code in ("4200", "5200", "5100")), D("0"))

        stock_before = gl(self.company, "1200")
        variance_before = variance()
        payable_before = gl(self.company, "2000")
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-LEGACY-1",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=D("4"),
            unit_cost=D("100"),
            tax_rate=D("14"),
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        # الإجماليات: صافي ٤٠٠ − ٤٠ نصيب الخصم + ٥٠٫٤٠ ضريبة = ٤١٠٫٤٠
        self.assertEqual(pr.subtotal, D("400.00"))
        self.assertEqual(pr.total, D("410.40"))
        # المخزون يخرج بتكلفته الصافية (٤ × ٩٠) بلا فرق سعر وهمي،
        # والذمة تُخفَّض بنفس الإجمالي.
        self.assertEqual(pr.lines.get().removed_cost, D("360.00"))
        self.assertEqual(gl(self.company, "1200") - stock_before, D("-360.00"))
        self.assertEqual(variance() - variance_before, D("0.00"))
        self.assertEqual(gl(self.company, "2000") - payable_before, D("410.40"))


class FutureDocumentDateTests(PurchaseBase):
    def test_supplier_payment_in_the_future_is_refused(self):
        from purchasing.services import create_supplier_payment

        future = self.today + datetime.timedelta(days=30)
        # create_supplier_payment ترحّل الدفعة فورًا، فالحارس يرمي وقت الإنشاء.
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                amount=D("100"),
                payment_date=future,
                user=self.user,
            )
        self.assertFalse(SupplierPayment.objects.filter(company=self.company, supplier=self.supplier).exists())

    def test_supplier_advance_in_the_future_is_refused(self):
        future = self.today + datetime.timedelta(days=30)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            create_supplier_advance(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                amount=D("100"),
                advance_date=future,
                user=self.user,
            )


class CashPurchaseWithAdvanceTests(PurchaseBase):
    """سلفة متاحة على المورّد + فاتورة نقدية: السلفة تُستهلك والنقد يكمّل الباقي.

    السلفة فلوس اتدفعت للمورّد قبل الفاتورة، فدفع الإجمالي نقدًا كمان يعني
    دفعها مرتين. كان المبلغ المحسوب للإجمالي فيتجاوز التخصيص المتبقي وترفض
    الدفعة فترجع الفاتورة كلها.
    """

    def _advance(self, amount="1000"):
        create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=D(amount),
            user=self.user,
        )

    def test_advance_is_consumed_and_cash_pays_only_the_remainder(self):
        self._advance("1000")
        invoice = self._invoice(
            quantity="20",
            unit_cost="100",
            payment_method=PurchaseInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        post_purchase_invoice(invoice, user=self.user)

        # السلفة استُهلكت على الفاتورة، والنقد دفع الباقي فقط (2000 − 1000).
        consumption = SupplierAdvanceConsumption.objects.get(invoice=invoice)
        self.assertEqual(consumption.amount, D("1000.00"))
        payment = SupplierPayment.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(payment.amount, D("1000.00"))
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        # الذمة أُقفلت بالكامل: لا مستحق متبقٍ على المورّد.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), D("0.00"))
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
        # الخزينة: 20,000 تمويل − 1,000 سلفة − 1,000 نقد = 18,000.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("18000.00"))

    def test_advance_covering_the_whole_invoice_posts_without_cash_payment(self):
        self._advance("1000")
        invoice = self._invoice(
            quantity="5",
            unit_cost="100",
            payment_method=PurchaseInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        post_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        # لا دفعة نقدية: السلفة غطّت الفاتورة كلها.
        self.assertFalse(SupplierPayment.objects.filter(company=self.company, supplier=self.supplier).exists())
        consumption = SupplierAdvanceConsumption.objects.get(invoice=invoice)
        self.assertEqual(consumption.amount, D("500.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), D("0.00"))
        # الخزينة: 20,000 − 1,000 سلفة فقط.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("19000.00"))

    def test_cash_purchase_without_advance_still_pays_in_full(self):
        invoice = self._invoice(
            quantity="20",
            unit_cost="100",
            payment_method=PurchaseInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        post_purchase_invoice(invoice, user=self.user)
        payment = SupplierPayment.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(payment.amount, D("2000.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), D("0.00"))
