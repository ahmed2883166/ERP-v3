"""بوابة الرصيد السالب: رصيد الأستاذ حتى تاريخ الحركة في كل مسار.

مراجعة 15 ديسمبر:
- حركة خزينة مؤرخة في الماضي كانت تُفحص برصيد اليوم فتمرّ وتترك الحساب
  سالبًا في تاريخها.
- التحويل بين الخزائن كان يفحص الحقل المخزَّن (يشمل حركات مستقبلية)
  فيرفض تحويلة صحيحة أو يمرّر أخرى تجعل تاريخها سالبًا.
- الرد النقدي في مرتجع المبيعات كان يُرفض نهائيًا بدل طلب تأكيد الرصيد
  السالب كباقي مسارات الصرف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import NegativeTreasuryConfirmationRequired, get_account
from core.confirmations import reset_negative_treasury_confirmed, set_negative_treasury_confirmed
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, SalesReturnLine
from retail.services import create_customer_receipt, post_sales_invoice, post_sales_return
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import available_balance_as_of, post_treasury_transaction, post_treasury_transfer


class TreasuryBalanceGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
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

    # 1) حركة مؤرخة في الماضي تُفحص برصيد تاريخها لا برصيد اليوم.
    def test_backdated_payment_checks_balance_at_its_own_date(self):
        self._receipt("8000", self.today)
        backdated = self.today - datetime.timedelta(days=30)
        with self.assertRaises(NegativeTreasuryConfirmationRequired) as ctx:
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("8000"),
                transaction_date=backdated,
                description="صرف مؤرخ",
                created_by=self.user,
            )
        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["current_balance"], Decimal("0"))
        self.assertEqual(warning["resulting_balance"], Decimal("-8000"))
        # برصيد اليوم كان المبلغ كافيًا — وهذا هو العيب الذي أُصلح.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("8000"))
        # بالتأكيد الصريح يمرّ ويصبح الرصيد صفرًا.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("8000"),
            transaction_date=backdated,
            description="صرف مؤرخ مؤكد",
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0"))

    # 2أ) صرف بتاريخ مستقبلي مرفوض مركزيًا (قاعدة ١٨ ديسمبر) فلا يخفّض
    # الرصيد المخزَّن؛ والتحويل يبقى يفحص رصيد الأستاذ حتى تاريخه فيمرّ
    # تحويل صحيح اليوم.
    def test_future_outflow_is_refused_and_transfer_uses_today_balance(self):
        self._receipt("10000", self.today, account=self.cash)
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
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("10000"))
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
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("5000"))

    # 2ب) تحويلة مؤرخة في الماضي لا تجعل رصيد تاريخها سالبًا بلا تأكيد.
    def test_backdated_transfer_requires_confirmation(self):
        self._receipt("10000", self.today, account=self.cash)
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

    # 3) قبض بتاريخ مستقبلي مرفوض فلا يظهر في متاح اليوم ولا في متاح ذلك
    # التاريخ؛ وعكس حركة قائمة يرجّع المتاح والرصيد الدفتري كما كانا.
    def test_future_receipt_refused_and_reversal_keeps_today_available(self):
        from accounting.services import reverse_journal

        future = self.today + datetime.timedelta(days=10)
        with self.assertRaises(ValueError):
            self._receipt("5000", future)
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("0"))
        self.assertEqual(available_balance_as_of(self.cash, future), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0"))
        # عكس قبض قائم: المتاح اليوم يرجع صفرًا بعد العكس.
        txn = self._receipt("5000", self.today)
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("5000"))
        reverse_journal(txn.journal_entry, created_by=self.user)
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0"))

    # 4) حركة مستقبلية مرفوضة لا تترك أثرًا: الرصيد الدفتري والمتاح كما كانا،
    #    ولا تُنشأ حركة ولا قيد في ذلك التاريخ.
    def test_refused_future_movement_leaves_balances_untouched(self):
        self._receipt("10000", self.today)
        future = self.today + datetime.timedelta(days=7)
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind="PAYMENT",
                amount=Decimal("4000"),
                transaction_date=future,
                description="صرف مجدول",
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("10000"))
        self.assertFalse(TreasuryTransaction.objects.filter(transaction_date=future).exists())

    # 5) تخطيط الالتزامات النقدية يستخدم المتاح لا الرصيد المخزَّن.


class SalesReturnRefundGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="GATE-1", purchase_price=Decimal("100"), sale_price=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )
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
        # بلا تحصيل حقيقي صار الرد النقدي صفرًا، فما بقاش الاختبار يوصل
        # لفحص الرصيد السالب. تحصيل 1,500 على البنك (لا الصندوق) يفتح
        # السقف ويترك الصندوق عند 1,000 فيبقى اختبار التأكيد على حاله.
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
            number="SR-GATE-1",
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

    # 2ب) بوابتان للرد النقدي: (١) رد أكبر من النقد المحصَّل، (٢) صندوق سالب.
    def _cash_invoice_and_return(self, *, collected_cash, box_balance, refund_qty="12"):
        """فاتورة جديدة محصَّلة نقدًا + مرتجع نقدي، برصيد صندوق مضبوط."""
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
        if collected_cash:
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal(collected_cash),
                receipt_date=self.today,
                allocations=[{"invoice": invoice.pk, "amount": Decimal(collected_cash)}],
                created_by=self.user,
            )
        self.cash.current_balance = Decimal(box_balance)
        self.cash.save(update_fields=["current_balance"])
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            treasury_account=self.cash,
            number="SR-GATE-CASH-" + collected_cash + "-" + box_balance,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(refund_qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_cash_refund_within_collected_cash_and_covered_box_passes(self):
        """نقد محصَّل 1,500 وصندوق 1,500 ورد 1,200 ⇒ يمرّ بلا تأكيد، الصندوق 300."""
        ret = self._cash_invoice_and_return(collected_cash="1500", box_balance="1500")
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("300"))

    def test_cash_refund_covered_by_collected_but_box_goes_negative_needs_confirmation(self):
        """نقد محصَّل 1,500، وصرف 1,000 من الصندوق، ورد 1,200 ⇒ البوابة الثانية تطلب تأكيدًا.

        الرصيد بيتقرأ من الدفتر لا من ``current_balance``، فالصندوق بينزل
        بترحيل صرف حقيقي مش بتعديل حقل.
        """
        ret = self._cash_invoice_and_return(collected_cash="1500", box_balance="1500")
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("1000"),
            transaction_date=self.today,
            description="صرف نقدي",
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500"))
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertNotEqual(ret.status, SalesReturn.Status.POSTED)

    # 3) الرد النقدي يطلب تأكيد الرصيد السالب بدل الرفض النهائي.
    def test_cash_refund_requires_confirmation_instead_of_outright_refusal(self):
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
