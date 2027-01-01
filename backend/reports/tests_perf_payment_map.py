"""خريطة السداد: التحميل المسبق يعطي نفس نتيجة الحساب عميلًا بعميل."""

from decimal import Decimal

from django.test import TestCase

from core.test_support import open_rollover_periods
from core.services import create_company_with_setup
from partners.models import Customer
from reports.services import ar_aging
from retail.models import (
    CustomerReceipt,
    Product,
    ReceiptAllocation,
    SalesInvoice,
    SalesInvoiceLine,
    SalesPayment,
    SalesReturn,
    SalesReturnLine,
)
from retail.services import (
    _payment_map_prefetch,
    compute_invoice_totals,
    sales_invoice_payment_map,
)
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class PaymentMapPrefetchEquivalenceTests(TestCase):
    """نفس مدخلات خريطة السداد: المسار القديم (استعلامات لكل عميل)
    مقابل المسار المحمّل مسبقًا — لا فرق في أي فاتورة."""

    def setUp(self):
        from accounting.services import get_account, post_journal, seed_default_chart

        self.company = create_company_with_setup(name="شركة خريطة السداد", currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        Warehouse.objects.create(company=self.company, branch=self.branch, code="MAIN", name="رئيسي", is_default=True)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.customers = [
            Customer.objects.create(company=self.company, name=f"عميل {i}", opening_balance=Decimal("0"))
            for i in range(3)
        ]
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="PM-1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        self.invoices = []
        for index, customer in enumerate(self.customers):
            for k in range(2):
                invoice = SalesInvoice.objects.create(
                    company=self.company,
                    branch=self.branch,
                    customer=customer,
                    number=f"PM-{index}-{k}",
                    invoice_date=f"2026-03-0{k + 1}",
                    due_date=f"2026-04-0{k + 1}",
                    status=SalesInvoice.Status.POSTED,
                    currency=self.company.currency,
                    exchange_rate=Decimal("1"),
                    payment_method=SalesInvoice.PaymentMethod.CREDIT,
                )
                SalesInvoiceLine.objects.create(
                    invoice=invoice, product=self.product, quantity=Decimal("1"), unit_price=Decimal("1000")
                )
                compute_invoice_totals(invoice)
                invoice.save()
                invoice.refresh_from_db()
                self.invoices.append(invoice)

        first = self.invoices[0]
        SalesPayment.objects.create(invoice=first, amount=Decimal("300"), treasury_account=self.cash)
        # إيصال مخصص لفاتورة محددة.
        receipt = CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=first.customer,
            number="PM-RCP-1",
            amount=Decimal("200"),
            receipt_date="2026-03-10",
            treasury_account=self.cash,
        )
        ReceiptAllocation.objects.create(receipt=receipt, invoice=first, amount=Decimal("200"))
        # إيصال غير مخصص: تجمع FIFO.
        CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.invoices[2].customer,
            number="PM-RCP-2",
            amount=Decimal("150"),
            receipt_date="2026-03-11",
            treasury_account=self.cash,
        )
        # مرتجع مرتبط بفاتورة، ومرتجع آجل بلا فاتورة.
        linked = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.invoices[1].customer,
            number="PM-RET-1",
            return_date="2026-03-12",
            status=SalesReturn.Status.POSTED,
            sales_invoice=self.invoices[1],
        )
        SalesReturnLine.objects.create(
            sales_return=linked,
            invoice_line=self.invoices[1].lines.first(),
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
        )
        post_journal(
            company=self.company,
            entry_date="2026-03-12",
            description="قيد مرتجع",
            lines=[
                {"account": "4100", "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type="sales_return",
            source_id=str(linked.pk),
        )
        linked.journal_entry = self.company.journal_entries.order_by("-id").first()
        linked.save(update_fields=["journal_entry"])
        unlinked = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.invoices[4].customer,
            number="PM-RET-2",
            return_date="2026-03-13",
            status=SalesReturn.Status.POSTED,
        )
        post_journal(
            company=self.company,
            entry_date="2026-03-13",
            description="قيد مرتجع بلا فاتورة",
            lines=[
                {"account": "4100", "debit": Decimal("70"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("70")},
            ],
            source_type="sales_return",
            source_id=str(unlinked.pk),
        )
        unlinked.journal_entry = self.company.journal_entries.order_by("-id").first()
        unlinked.save(update_fields=["journal_entry"])

    def _compare(self, as_of_date=None, branch=None):
        plain = sales_invoice_payment_map(self.company, self.invoices, as_of_date=as_of_date, branch=branch)
        prefetched = _payment_map_prefetch(
            self.company,
            {inv.customer_id for inv in self.invoices},
            as_of_date=as_of_date,
            branch=branch,
        )
        batched = sales_invoice_payment_map(
            self.company, self.invoices, as_of_date=as_of_date, branch=branch, prefetched=prefetched
        )
        self.assertEqual(set(plain), set(batched))
        for invoice_id, expected in plain.items():
            self.assertEqual(batched[invoice_id], expected, f"invoice {invoice_id}")
        return plain

    def test_prefetch_matches_the_per_customer_path(self):
        plain = self._compare()
        # الحالات متنوعة فعلًا: مدفوع جزئيًا/مخصص/تجمع FIFO.
        statuses = {row["payment_status"] for row in plain.values()}
        self.assertGreaterEqual(len(statuses), 2)

    def test_prefetch_matches_with_as_of_date_and_branch(self):
        self._compare(as_of_date=__import__("datetime").date(2026, 3, 10), branch=self.branch)

    def test_ar_aging_uses_the_batched_map_and_stays_correct(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            report = ar_aging(self.company, __import__("datetime").date(2026, 12, 31))
        # قبل التجميع: ~٥ استعلامات لكل عميل؛ الآن عدد ثابت لا يكبر مع العملاء.
        # 27 = 25 + استعلاما خطاف خصم المطالبة الثابتان (بانيان للخريطة)،
        # ولا يزيدان مع عدد العملاء أو الفواتير. +1 لاستعلام تطبيق عربون حجز
        # العربية (مصدر ذمة ثابت، لا يتبع عدد العملاء ولا الفواتير).
        # 29 = 28 + استعلام ثابت واحد لصفوف مقاصة مبادلة العربيات (بند ٥٤).
        # 31 = 29 + استعلامين ثابتين من إصلاحي ٢٦ ديسمبر: مبلغ الإيصال الذي
        # صار دفعة مقدمة 2140 (يُستبعد من المجمع فلا يُخصم مرتين)، ومقدمات
        # 2140 القائمة لكل عميل (عمود advance_2140). الاثنان مجمّعان لكل
        # الشركة مرة واحدة — لا يتبعان عدد العملاء ولا الفواتير، وهو ما
        # يحميه اختبار AgingQueryCountTests (٤٠ عميلًا بنفس العدد).
        # 32 = 31 + استعلام واحد ثابت لتسويات الشيكات (٢٧ ديسمبر): الشيك
        # سداد بقيد مباشر بلا إيصال، فأُدخل في خريطة حالة السداد من مصدره
        # الواحد (`_post_dated_received_settlements`) مرة لكل الشركة، لا
        # لكل عميل — وAgingQueryCountTests يحمي بقاءه ثابتًا.
        # 33 = 32 + استعلام واحد لحسابي المراقبة (بند ٤): الربط يُقرأ مرة
        # واحدة لكل تقرير (control_account_codes) لا لكل عميل.
        # 34 = 33 + استعلام واحد ثابت لخريطة الإيصالات الفعّالة حتى تاريخ
        # (٣١ ديسمبر): الإيصال المعكوس بعد التاريخ كان قائمًا فيه، فيُقرأ
        # بقلبات سلسلة العكس مرة لكل الشركة — لا يتبع عدد العملاء ولا
        # الفواتير، وAgingQueryCountTests يحمي بقاءه ثابتًا.
        self.assertLessEqual(len(ctx.captured_queries), 34, len(ctx.captured_queries))
        self.assertIn("buckets", report)
        self.assertEqual(len(report["customers"]), 3)


class AgingQueryCountTests(TestCase):
    """عدد استعلامات تقرير الأعمار لا يكبر مع عدد العملاء."""

    def test_query_count_does_not_grow_with_customers(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from core.services import create_company_with_setup
        from retail.models import Product, SalesInvoice, SalesInvoiceLine
        from retail.services import compute_invoice_totals

        company = create_company_with_setup(name="شركة أعمار كثيرة", currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        branch = company.branches.filter(is_main=True).first()
        product = Product.objects.create(
            company=company, name="صنف", sku="AG-1", purchase_price=Decimal("10"), sale_price=Decimal("100")
        )
        customers = Customer.objects.bulk_create(
            [Customer(company=company, name=f"عميل {i}", opening_balance=Decimal("0")) for i in range(40)]
        )
        for index, customer in enumerate(customers):
            invoice = SalesInvoice.objects.create(
                company=company,
                branch=branch,
                customer=customer,
                number=f"AG-{index}",
                invoice_date="2026-02-01",
                due_date="2026-03-01",
                status=SalesInvoice.Status.POSTED,
                currency=company.currency,
                exchange_rate=Decimal("1"),
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
            )
            SalesInvoiceLine.objects.create(
                invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal("500")
            )
            compute_invoice_totals(invoice)
            invoice.save()
        with CaptureQueriesContext(connection) as ctx:
            report = ar_aging(company, __import__("datetime").date(2026, 12, 31))
        self.assertEqual(len(report["customers"]), 40)
        # قبل التجميع كان العدد ~٥ استعلامات لكل عميل (٤٠ عميلًا = ٢٠٠+).
        # 31 = 30 + استعلام واحد لحسابي المراقبة (بند ٤): الربط يُقرأ مرة
        # واحدة لكل تقرير، فالثابت لا يكبر مع عدد العملاء.
        self.assertLessEqual(len(ctx.captured_queries), 31, len(ctx.captured_queries))
