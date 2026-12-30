"""RISK-011: تحصيل عميل ودفع مورّد متزامنان لا يتجاوزان المستحق."""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from contracting.tests_concurrency import run_concurrent
from partners.models import Customer, Supplier
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import (
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    SupplierAdvance,
    SupplierPayment,
)
from purchasing.services import create_supplier_payment, post_purchase_invoice, supplier_outstanding
from purchasing.tests import make_company
from retail.models import CustomerAdvance, CustomerReceipt, Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount


class PartnerConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )

    def test_concurrent_customer_collections_reject_excess(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-C",
            purchase_price=Decimal("0"),
            sale_price=Decimal("10000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="S-C-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=service, quantity=Decimal("1"), unit_price=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)

        def collect():
            return create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=Customer.objects.get(pk=customer.pk),
                treasury_account=self.cash,
                amount=Decimal("8000"),
                receipt_date=self.today,
                created_by=self.user,
            ).pk

        before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        results = run_concurrent(collect)
        # قرار ٢٥ ديسمبر: نقد استلمه المستخدم لا يُرفض، فالتحصيلان يمرّان.
        # الحماية اللي كان الرفض بيضمنها، بشكلها الجديد:
        # ١) مفيش دبل تحصيل: المستحق 10,000 يُقفل مرة واحدة، والباقي 6,000
        #    رصيد دائن للعميل (دفعة مقدمة) لا إيراد ولا تحصيل مزدوج.
        # ٢) مفيش فلوس بتضيع: مجموع الإيصالات = اللي اتقبض فعلًا (16,000).
        # ٣) مفيش رصيد سالب في الخزينة.
        self.assertEqual(sorted(kind for kind, _ in results), ["ok", "ok"], results)
        receipts = CustomerReceipt.objects.filter(customer=customer)
        self.assertEqual(receipts.count(), 2)
        self.assertEqual(sum((row.amount for row in receipts), Decimal("0")), Decimal("16000.00"))
        # الزائد 6,000 رُحّل دفعة مقدمة مستندية (2140)، فالذمة صفر لا سالبة.
        # تعديل ٢٦ ديسمبر (قرار «الدفتر هو الحكم»): المقدمة غير المستهلكة بقت
        # في عمود advance_2140، والذمة على 1100 صفر — فالمستحق 0.00 لا −6,000.
        # والمقدمة 6,000 مؤكَّدة في السطر التالي على 2140.
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("0.00"))
        advances = CustomerAdvance.objects.filter(company=self.company, customer=customer)
        self.assertEqual(sum((row.amount for row in advances), Decimal("0")), Decimal("6000.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance - before, Decimal("16000.00"))

    def test_concurrent_supplier_payments_record_the_excess_as_advance(self):
        """دفعتان متزامنتان ٨٠٠٠ على مستحق ١٠٠٠٠: تمرّان، والزائد سلفة.

        تغيير قاعدة (30/12/2026): كان حارس «المبلغ يتجاوز المستحق» يرفض
        الدفعة الأكبر من المستحق، فكان التزامن يُنتج ["err", "ok"]. القاعدة
        الآن: التخصيص على الفواتير والرصيد الافتتاحي، والفائض يُسجَّل سلفة
        عند المورّد (مدين 1190 / دائن 2000) بدل الرفض — لأن رفض الزيادة كان
        يرفض أيضًا دفعة صحيحة على مورّد عليه افتتاحي + فاتورة، ويجبر على
        مستند سلفة منفصل لأجل مبلغ صغير.
        الحماية الحقيقية التي كان الرفض يضمنها، بشكلها الجديد:
        ١) مفيش تخصيص مزدوج: مجموع التخصيصات على الفاتورة = مستحقها بالظبط.
        ٢) مفيش فلوس بتضيع: الزائد ٦٠٠٠ سلفة مستندية على 1190.
        ٣) مفيش رصيد سالب في الخزينة (اختبار الحارس تحت).
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="C-1",
            purchase_price=Decimal("10000"),
            sale_price=Decimal("12000"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="P-C-1",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_cost=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=self.user)

        def pay():
            return create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=Supplier.objects.get(pk=supplier.pk),
                treasury_account=self.cash,
                payment_date=self.today,
                amount=Decimal("8000"),
                user=self.user,
            ).pk

        before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        results = run_concurrent(pay)
        self.assertEqual(sorted(kind for kind, _ in results), ["ok", "ok"], results)
        payments = SupplierPayment.objects.filter(supplier=supplier)
        self.assertEqual(payments.count(), 2)
        # ١) مفيش تخصيص مزدوج: الفاتورة ١٠٠٠٠ اتخصّصت مرة واحدة بالظبط.
        allocated = sum((row.amount for row in PaymentAllocation.objects.filter(invoice=invoice)), Decimal("0"))
        self.assertEqual(allocated, Decimal("10000.00"))
        # ٢) الزائد ٦٠٠٠ سلفة مستندية (1190) لا رصيد دائن بلا مستند.
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("0.00"))
        advances = SupplierAdvance.objects.filter(company=self.company, supplier=supplier)
        self.assertEqual(sum((row.amount for row in advances), Decimal("0")), Decimal("6000.00"))
        # ٣) القيدان متوازنان، والخزينة نزلت بقدر المدفوع فعلًا (١٦٠٠٠).
        for entry in JournalEntry.objects.filter(company=self.company).prefetch_related("lines"):
            debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
            credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
            self.assertEqual(debit, credit, f"قيد غير متوازن {entry.number}: {debit} != {credit}")
        self.cash.refresh_from_db()
        self.assertEqual(before - self.cash.current_balance, Decimal("16000.00"))

    def test_concurrent_supplier_payments_never_overdraw_the_treasury(self):
        """تزامن لا يعمل رصيد خزينة سالبًا: كاش ٦٠٠ ودفعتان ٤٠٠ → واحدة ترفض.

        الحارس الباقي بعد تغيير قاعدة التجاوز (30/12/2026) هو رصيد الخزينة:
        الدفعة التي تُخرج الرصيد سالبًا بلا تأكيد صريح تُرفض بكود
        negative_treasury_confirmation_required. الدفعتان هنا ٤٠٠ لا ٧٠٠
        لأن ٧٠٠ وحدها أكبر من الكاش ٦٠٠، فكانت الرفض هيكون بسبب المبلغ لا
        بسبب التزامن — والتست مش هيثبت حاجة عن الترتيب.
        """
        supplier = create_supplier_with_opening(company=self.company, name="مورّد كاش", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف كاش",
            sku="C-2",
            purchase_price=Decimal("10000"),
            sale_price=Decimal("12000"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="P-C-2",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_cost=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=self.user)
        self.cash.current_balance = Decimal("600")
        self.cash.save(update_fields=["current_balance"])

        def pay():
            return create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=Supplier.objects.get(pk=supplier.pk),
                treasury_account=self.cash,
                payment_date=self.today,
                amount=Decimal("400"),
                user=self.user,
            ).pk

        results = run_concurrent(pay)
        kinds = sorted(kind for kind, _ in results)
        self.assertEqual(kinds, ["err", "ok"], results)
        message = next(value for kind, value in results if kind == "err")
        # رسالة الحارس نفسه (الرد 409 في الـAPI يحمل الكود
        # negative_treasury_confirmation_required لنفس الاستثناء).
        self.assertIn("رصيد الخزينة تحت الصفر", str(message))
        self.assertEqual(SupplierPayment.objects.filter(supplier=supplier).count(), 1)
        self.cash.refresh_from_db()
        self.assertGreaterEqual(self.cash.current_balance, Decimal("0"), "الخزينة لم تصبح سالبة")


class SalesReturnConcurrencyTests(TransactionTestCase):
    """BUG-037: مرتجعا مبيعات متزامنان على بند واحد لا يردّان أكثر مما بِيع."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-R",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )

    def _invoice(self, qty="10"):
        from retail.models import SalesInvoice, SalesInvoiceLine
        from retail.services import post_sales_invoice

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-R-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _draft_return(self, invoice, qty, number):
        from retail.models import SalesReturn, SalesReturnLine

        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=number,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.service,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def _post_two_concurrently(self, first_pk, second_pk):
        """ترحيل مرتجعين في خيطين متوازيين — يعيد [("ok"/"err", ...)]."""
        import threading

        from django.db import connection

        from retail.models import SalesReturn
        from retail.services import post_sales_return

        results = []

        def worker(pk):
            try:
                results.append(("ok", post_sales_return(SalesReturn.objects.get(pk=pk), created_by=self.user).pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(pk,)) for pk in (first_pk, second_pk)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return results

    def test_concurrent_returns_exceeding_sold_only_one_succeeds(self):
        """بِيع 10 — مرتجعان متزامنان 6 + 6: واحد ينجح والآخر يُرفض."""
        from accounting.services import effective_journal_lines
        from retail.models import SalesReturn

        invoice = self._invoice("10")
        first = self._draft_return(invoice, "6", "SR-C-1")
        second = self._draft_return(invoice, "6", "SR-C-2")
        results = self._post_two_concurrently(first.pk, second.pk)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(
            SalesReturn.objects.filter(customer=self.customer, status=SalesReturn.Status.POSTED).count(),
            1,
        )
        # المردود 6 × 100 فقط: 1100 = 1000 − 600.
        lines = effective_journal_lines(self.company).filter(account__code="1100")
        balance = sum((row.debit - row.credit for row in lines), Decimal("0"))
        self.assertEqual(balance, Decimal("400"))

    def test_sequential_second_return_over_sold_refused(self):
        from retail.models import SalesReturn
        from retail.services import post_sales_return

        invoice = self._invoice("10")
        first = self._draft_return(invoice, "6", "SR-C-1")
        second = self._draft_return(invoice, "6", "SR-C-2")
        post_sales_return(first, created_by=self.user)
        # بند خدمة: الحارس الأول هو سقف **القيمة** (كمية الخدمة قابلة للتجزئة،
        # فالمرجع قيمة البند المباع) — 6×100 + 6×100 = 1200 > 1000. رسالة
        # الكمية تخص الأصناف المخزنية، لا الخدمة.
        with self.assertRaisesMessage(ValueError, "تتجاوز قيمة البند المباع"):
            post_sales_return(second, created_by=self.user)
        self.assertEqual(
            SalesReturn.objects.filter(customer=self.customer, status=SalesReturn.Status.POSTED).count(),
            1,
        )


class ReverseSalesReturnConcurrencyTests(TransactionTestCase):
    """عكسان متزامنان لمرتجع مرحّل واحد: واحد فقط يخصم المخزون ويرد الخزينة."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        # تمويل الخزينة في الأستاذ أيضًا، وإلا رفض قيد رد المرتجع
        # لإنزاله حساب 1000 تحت الصفر رغم رصيد الخزينة التشغيلي.
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            created_by=self.user,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="REV-C-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )

    def test_concurrent_double_reverse_moves_stock_and_treasury_once(self):
        from accounting.models import JournalEntry
        from retail.costing import receive_stock
        from retail.models import SalesReturn, SalesReturnLine, Stock
        from retail.services import post_sales_return, reverse_sales_return

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="rev-concurrency-receive",
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-REV-C-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("4"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)

        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            treasury_account=self.cash,
            number="SR-REV-C-1",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        # item retail/0050: الفاتورة آجلة ولم يُحصّل منها شيء، فردّ 200 نقدًا
        # أكبر من النقد المحصَّل (صفر) — بوابة تأكيد صريح، لا منع نهائي.
        # التست يمرّر التأكيد صراحةً (كما تفعل الواجهة عبر
        # X-Confirm-Negative-Treasury) بدل أن يتعثّر على 409 ويكذّب الفحص
        # الذي جاء ليقيسه: عكسٌ متزامن مرتين. البديل — فاتورة محصَّلة — كان
        # سيغيّر مسار الخزينة الذي يقيسه التست.
        from core.confirmations import reset_negative_treasury_confirmed, set_negative_treasury_confirmed

        # بلا تأكيد: الرفض أولًا، فلا يمرّ الترحيل بصمت برد نقدي بلا سند تحصيل.
        from accounting.services import NegativeTreasuryConfirmationRequired

        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)
        token = set_negative_treasury_confirmed(True)
        try:
            post_sales_return(ret, created_by=self.user)
        finally:
            reset_negative_treasury_confirmed(token)
        # بعد المرتجع: مخزون 10 − 4 + 2 = 8، وخزينة 10000 − 200 = 9800
        # (الرد النقدي المؤكَّد خرج فعلًا من الصندوق، والعميل مدين بالباقي).
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("8"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9800"))
        ret.refresh_from_db()
        self.assertEqual(ret.refund_cash_amount, Decimal("200"))

        def reverse():
            return reverse_sales_return(SalesReturn.objects.get(pk=ret.pk), created_by=self.user).pk

        results = run_concurrent(reverse)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        # الثاني يُرفض على حالة المرتجع نفسها (قفل قبل فحص الحالة)،
        # لا بعد تنفيذ آثار ثم فشل عكس القيد.
        error = next(value for kind, value in results if kind == "err")
        self.assertIn("لا يمكن عكس مرتجع غير مرحّل", error)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.REVERSED)
        # الخصم والرد مرة واحدة فقط: مخزون 6 لا 4، وخزينة 10000 لا 10200.
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("6"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))
        self.assertEqual(JournalEntry.objects.filter(reversal_of_id=ret.journal_entry_id).count(), 1)
