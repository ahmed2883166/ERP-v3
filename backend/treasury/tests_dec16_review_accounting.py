"""مراجعة 16 ديسمبر: عملة قيود المقدمات، وبوابة الرصيد على تاريخ الحركة.

أربعة بنود مؤكدة + بند الصرف المستقبلي، كلها في ملف واحد قابل للتشغيل
على main قبل الإصلاح (لا يستورد إلا واجهات قائمة) لإثبات الفشل قبل
الإصلاح والنجاح بعده.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings

from core.services import create_fiscal_year

from accounting.models import JournalLine
from accounting.services import NegativeTreasuryConfirmationRequired, get_account
from core.confirmations import reset_negative_treasury_confirmed, set_negative_treasury_confirmed
from core.services import get_or_create_currency
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from currency.models import ExchangeRate
from currency.services import invoice_revaluation_preview
from purchasing.services import (
    apply_invoice_currency_totals,
    create_supplier_advance,
    create_supplier_payment,
    post_purchase_invoice,
)
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, SalesReturnLine
from retail.services import (
    create_customer_advance,
    create_customer_receipt,
    post_sales_invoice,
    post_sales_return,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction, post_treasury_transfer


def gl_balance(company, code):
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


def fc_balance(company, code):
    """صافي العملة الأجنبية على حساب: مدين أجنبي − دائن أجنبي."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit_fc"), c=Sum("credit_fc")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class Base(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        # حدود السنة: حركات مؤرخة بعد اليوم بعشرة أيام قد تقع في السنة
        # المالية التالية — تُنشأ سنتها وإلا رُفض الترحيل بلا فترة مفتوحة.
        create_fiscal_year(self.company, self.today.year + 1)
        self.usd = get_or_create_currency("USD")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
            opening_balance=Decimal("0"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
            opening_balance=Decimal("0"),
        )

    def _receipt(self, amount, day, account=None):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account or self.cash,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=day,
            description="قبض",
            created_by=self.user,
        )


class CustomerAdvanceFxEntryTests(Base):
    """١) تخصيص مقدم عميل على فاتورة أجنبية يخفّض الذمة الأجنبية."""

    def test_customer_advance_allocation_reduces_foreign_receivable(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-FX-1", purchase_price=Decimal("10"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("50"),
            unit_cost=Decimal("10"),
            created_by=self.user,
        )
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            created_by=self.user,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(product=product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0"))
        post_sales_invoice(invoice, created_by=self.user)
        # بالجنيه: 50,000 − 20,000 = 30,000. وبالأجنبي: 1,000 − 400 = 600.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("30000"))
        self.assertEqual(fc_balance(self.company, "1100"), Decimal("600"))


class SupplierAdvanceFxEntryTests(Base):
    """١) استهلاك مقدم مورّد على فاتورة شراء أجنبية يخفّض الذمة الأجنبية."""

    def test_supplier_advance_consumption_reduces_foreign_payable(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-FX-2", purchase_price=Decimal("100"), sale_price=Decimal("200")
        )
        self._receipt("100000", self.today)
        create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            user=self.user,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0"))
        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        # بالجنيه: 50,000 − 20,000 = 30,000. وبالأجنبي: 1,000 − 400 = 600.
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-30000"))
        # الالتزام دائن، فصافي (مدين − دائن) بالعملة الأجنبية = −600.
        self.assertEqual(fc_balance(self.company, "2000"), Decimal("-600"))


class TreasuryBalanceDateTests(Base):
    """٢) حركة مؤرخة في الماضي تُفحص برصيد تاريخها."""

    def test_backdated_payment_checks_balance_at_its_own_date(self):
        self._receipt("8000", self.today)
        backdated = self.today - datetime.timedelta(days=30)
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("8000"),
                transaction_date=backdated,
                description="صرف مؤرخ",
                created_by=self.user,
            )

    def test_future_payment_is_refused_even_when_confirmed(self):
        """قاعدة ١٨ ديسمبر: التأكيد الصريح للرصيد السالب لا يفتح باب التاريخ
        المستقبلي — الرفض قبل أي ترحيل، والرصيد كما هو."""
        self._receipt("1000", self.today)
        future = self.today + datetime.timedelta(days=10)
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("5000"),
                transaction_date=future,
                description="صرف مجدول مؤكَّد",
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000"))

    def test_backdated_payment_is_not_blocked_by_todays_low_balance(self):
        """البوابة كانت تقرأ رصيد اليوم: صرف مؤرخ 30 يومًا مضت بمبلغ 5,000
        ورصيد يومه 10,000 كان يُرفض لأن رصيد اليوم 1,000."""
        self._receipt("10000", self.today - datetime.timedelta(days=40))
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("9000"),
            transaction_date=self.today - datetime.timedelta(days=20),
            description="صرف",
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000"))
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("5000"),
            transaction_date=self.today - datetime.timedelta(days=30),
            description="صرف مؤرخ سابق",
            created_by=self.user,
        )
        self.assertIsNotNone(txn.journal_entry)

    def test_future_payment_is_refused_before_the_balance_check(self):
        # الرفض سببه التاريخ نفسه، لا نقص الرصيد المتوقع في ذلك التاريخ.
        self._receipt("1000", self.today)
        future = self.today + datetime.timedelta(days=10)
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("5000"),
                transaction_date=future,
                description="صرف مجدول",
                created_by=self.user,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000"))


class TreasuryTransferBalanceTests(Base):
    """٣) التحويل يفحص رصيد الأستاذ حتى تاريخ التحويل."""

    def test_future_outflow_refused_and_transfer_uses_today_balance(self):
        self._receipt("10000", self.today)
        future = self.today + datetime.timedelta(days=5)
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("8000"),
                transaction_date=future,
                description="صرف مجدول",
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("5000"),
            transfer_date=self.today,
            description="تحويل",
            created_by=self.user,
        )
        self.assertEqual(transfer.status, "POSTED")

    def test_backdated_transfer_requires_confirmation(self):
        self._receipt("10000", self.today)
        backdated = self.today - datetime.timedelta(days=30)
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_treasury_transfer(
                company=self.company,
                from_account=self.cash,
                to_account=self.bank,
                amount=Decimal("9000"),
                transfer_date=backdated,
                description="تحويل مؤرخ",
                created_by=self.user,
            )


class SalesReturnRefundTests(Base):
    """٤) الرد النقدي في مرتجع المبيعات يطلب تأكيد الرصيد السالب."""

    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-SR-1", purchase_price=Decimal("100"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self._receipt("1000", self.today)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("20"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        self.invoice = invoice
        # item 2/S3: سقف الرد النقدي = المحصَّل فعلًا على الفاتورة الآجلة.
        # بلا تحصيل صار الرد النقدي صفرًا فما بقاش الاختبار يوصل لفحص
        # الرصيد السالب. تحصيل 1,500 على البنك (لا الصندوق) يفتح السقف
        # ويترك الصندوق عند 1,000 فيبقى اختبار التأكيد على حاله.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("1500"),
            receipt_date=self.today,
            allocations=[{"invoice": self.invoice.pk, "amount": Decimal("1500")}],
            created_by=self.user,
        )

    def _return(self, qty="12"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            treasury_account=self.cash,
            number="SR-RVW-1",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=self.invoice.lines.get(),
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_cash_refund_requires_confirmation_instead_of_refusal(self):
        ret = self._return("12")  # رد 1,200 ورصيد الصندوق 1,000
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertNotEqual(ret.status, SalesReturn.Status.POSTED)
        token = set_negative_treasury_confirmed(True)
        try:
            post_sales_return(ret, created_by=self.user)
        finally:
            reset_negative_treasury_confirmed(token)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("-200"))


class SettledReceivableRevaluationTests(Base):
    """٥) إعادة التقييم لا تُقيّم ذمة سُدّدت: 1000$/600$/55 → 2000 لا 5000."""

    def setUp(self):
        super().setUp()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("50"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-FX-3", purchase_price=Decimal("100"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self._receipt("100000", self.today)
        self.later = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.later, rate=Decimal("55"))

    def test_customer_receipt_leaves_only_the_unsettled_foreign_balance(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("30000"),
            receipt_date=self.today,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("30000"), "amount_fc": Decimal("600")}],
            created_by=self.user,
        )
        preview = invoice_revaluation_preview(self.company, self.usd, self.later)
        row = next(d for d in preview["details"] if d["invoice_id"] == invoice.pk)
        self.assertEqual(Decimal(row["remaining_fc"]), Decimal("400"))
        self.assertEqual(Decimal(row["carrying_base"]), Decimal("20000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("2000"))

    def test_supplier_payment_leaves_only_the_unsettled_foreign_payable(self):
        from purchasing.models import PurchaseInvoice

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            amount=Decimal("30000"),
            payment_date=self.today,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("30000"), "amount_fc": Decimal("600")}],
            user=self.user,
        )
        preview = invoice_revaluation_preview(self.company, self.usd, self.later)
        row = next(d for d in preview["details"] if d["invoice_id"] == invoice.pk)
        self.assertEqual(Decimal(row["remaining_fc"]), Decimal("400"))
        self.assertEqual(Decimal(row["carrying_base"]), Decimal("20000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("2000"))


class AdvanceAllocationAfterRevaluationTests(Base):
    """١) إعادة تقييم ← تخصيص مقدم ← إعادة تقييم: الفرق يتحقق وقت
    التخصيص (5710/4710) ولا يبقى محمولًا على المتبقي (5720/4720)."""

    def setUp(self):
        super().setUp()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("50"))
        self.day1 = self.today + datetime.timedelta(days=1)
        self.day2 = self.today + datetime.timedelta(days=2)
        self.day3 = self.today + datetime.timedelta(days=3)
        for day in (self.day1, self.day2, self.day3):
            ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day, rate=Decimal("55"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-FX-4", purchase_price=Decimal("100"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self._receipt("100000", self.today)

    # حارس التاريخ المستقبلي: التخصيص على day2 (بعد يومين من التشغيل).
    # تثبيت «النهاردة» بعد ذلك التاريخ كما في تست العكس المجاور.
    @override_settings(TEST_TODAY=datetime.date.today() + datetime.timedelta(days=10))
    def test_allocation_after_revaluation_realizes_its_fx_share(self):
        from currency.services import revalue_open_invoices
        from retail.models import CustomerAdvanceAllocation
        from retail.services import allocate_customer_advance, create_customer_advance

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        # إعادة تقييم أولى على 55: 1,000$ → 55,000 مقابل 50,000 = ربح 5,000 غير محقق.
        revalue_open_invoices(self.company, self.usd, self.day1, user=self.user)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("55000"))
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            created_by=self.user,
        )
        allocation = allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("20000"), allocation_date=self.day2, created_by=self.user
        )
        allocation = CustomerAdvanceAllocation.objects.get(pk=allocation.pk)
        # 400$ من 1,000$: القيمة الدفترية 20,000 + نصيبها من الفرق 2,000.
        self.assertEqual(allocation.settled_fc, Decimal("400.00"))
        self.assertEqual(allocation.settled_base, Decimal("20000.00"))
        self.assertEqual(allocation.carrying_settled, Decimal("22000.00"))
        # الفرق محقق: خسارة 2,000 (النقد 20,000 أقل من القيمة الدفترية 22,000).
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("2000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("33000"))
        # ونصيب الجزء المسدد من الربح غير المحقق انتقل إلى المحقق (4710).
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("-2000"))
        # إعادة تقييم تالية: لا فرق على المتبقي (600$ × 55 = 33,000 = الدفترية).
        rows, preview = revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)
        self.assertEqual(preview["total_difference"], "0.00")
        self.assertEqual(rows, [])
        self.assertEqual(gl_balance(self.company, "5720"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("33000"))


class AdvanceAllocationReversalTests(Base):
    """عكس التخصيص/الاستهلاك يعكس فرق العملة المحقق وإعادة التصنيف معه."""

    def setUp(self):
        super().setUp()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("50"))
        self.day1 = self.today + datetime.timedelta(days=1)
        self.day2 = self.today + datetime.timedelta(days=2)
        self.day3 = self.today + datetime.timedelta(days=3)
        for day in (self.day1, self.day2, self.day3):
            ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day, rate=Decimal("55"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="RVW-FX-5", purchase_price=Decimal("100"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self._receipt("100000", self.today)

    def _invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    # التخصيص بتاريخ +يومين من يوم التشغيل وعكسه يؤرَّخ بتاريخ التخصيص:
    # تثبيت «النهاردة» بعد ذلك التاريخ حتى لا يرفض حارس المستقبل العكس.
    @override_settings(TEST_TODAY=datetime.date.today() + datetime.timedelta(days=10))
    def test_reversing_allocation_reverts_realized_fx_and_reclass(self):
        from currency.services import revalue_open_invoices
        from retail.services import (
            allocate_customer_advance,
            create_customer_advance,
            reverse_customer_advance_allocation,
        )

        invoice = self._invoice()
        revalue_open_invoices(self.company, self.usd, self.day1, user=self.user)
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            created_by=self.user,
        )
        allocation = allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("20000"), allocation_date=self.day2, created_by=self.user
        )
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("33000"))
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        # كل الأرصدة تعود كما قبل التخصيص.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("55000"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-5000"))
        # وإعادة التخصيص تعطي نفس أرقام المرة الأولى.
        advance.refresh_from_db()
        again = allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("20000"), allocation_date=self.day2, created_by=self.user
        )
        self.assertEqual(again.carrying_settled, Decimal("22000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("33000"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("2000"))

    def test_journal_screen_rejects_reversing_consumption(self):
        """عكس قيد الاستهلاك من شاشة القيود مرفوض: يترك فرق العملة المحقق
        وإعادة التصنيف المرتبطين به، فيُعكس من شاشة الاستهلاك أو عكس
        الفاتورة وكلاهما يمر على reverse_supplier_advance_consumption."""
        from accounting.services import journal_screen_reversal_allowed
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice
        from purchasing.services import (
            apply_invoice_currency_totals,
            create_supplier_advance,
            post_purchase_invoice,
        )

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            user=self.user,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)
        consumption = invoice.advance_consumptions.get()
        self.assertFalse(journal_screen_reversal_allowed(consumption.journal_entry))

    def test_reversing_invoice_reverts_supplier_consumption_fx(self):
        from currency.services import revalue_open_invoices
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice
        from purchasing.services import (
            apply_invoice_currency_totals,
            create_supplier_advance,
            post_purchase_invoice,
            reverse_purchase_invoice,
        )

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        advance = create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=self.cash,
            amount=Decimal("20000"),
            advance_date=self.today,
            user=self.user,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        # الفاتورة تُرحّل قبل وجود المقدم، ثم تُعاد تقييمها، ثم يُستهلك
        # المقدم عليها — فينشأ فرق محقق فعلي عند الاستهلاك.
        post_purchase_invoice(invoice, user=self.user)
        revalue_open_invoices(self.company, self.usd, self.day1, user=self.user)
        from purchasing.services import consume_supplier_advances

        consume_supplier_advances(invoice, user=self.user)
        before = gl_balance(self.company, "2000")
        reverse_purchase_invoice(invoice, user=self.user)
        from accounting.models import JournalEntry

        consumption = advance.consumptions.get()
        self.assertTrue(consumption.reversed)
        # قيد فرق العملة المحقق وقيد إعادة التصنيف اتعكسوا مع الاستهلاك:
        # لا يبقى منهما قيد فعّال (الأصل يصير REVERSED وقيد العكس بديله).
        key = f"{advance.number}:{invoice.number}"
        self.assertEqual(
            JournalEntry.objects.filter(source_type="supplier_advance_consumption_fx", source_id=key)
            .exclude(status=JournalEntry.Status.REVERSED)
            .count(),
            0,
        )
        self.assertEqual(
            JournalEntry.objects.filter(
                source_type="fx_unrealized_reclass", source_id=str(consumption.journal_entry_id)
            )
            .exclude(status=JournalEntry.Status.REVERSED)
            .count(),
            0,
        )
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("0"))
        self.assertNotEqual(before, gl_balance(self.company, "2000"))
