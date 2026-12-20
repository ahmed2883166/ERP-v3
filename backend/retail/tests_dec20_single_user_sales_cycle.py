"""شركة بمستخدم واحد: فاتورة بيع كاملة بلا معتمِد تاني.

الإثبات المطلوب للبيع: `Company.prevent_self_approval = False` ⇒ المحاسب
الوحيد ينشئ الفاتورة ويعتمدها ويرحّلها، والقيد متوازن. (الافتراضي `True`
يقفل عليه، وده اللي بيوقف شركة بمحاسب واحد.)
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice

D = Decimal


class SingleUserSalesCycleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        create_fiscal_year(self.company, 2026)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=D("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="S1",
            purchase_price=D("50"),
            sale_price=D("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=D("100"))

    def test_one_user_can_create_approve_and_post_an_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-1",
            invoice_date=datetime.date(2026, 3, 10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D("2"),
            unit_price=D("100"),
            tax_rate=D("14"),
        )

        submit_sales_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.PENDING_APPROVAL)

        # نفس المستخدم يعتمد مستنده — مسموح لأن الشركة أوقفت المنع صراحةً.
        approve_sales_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)

        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertIsNotNone(invoice.journal_entry_id)

        entry = JournalEntry.objects.get(pk=invoice.journal_entry_id)
        debit = sum((line.debit for line in entry.lines.all()), D("0"))
        credit = sum((line.credit for line in entry.lines.all()), D("0"))
        self.assertEqual(debit, credit)
        # ذمة العميل 2 × 100 + ضريبة 14% = 228، ومصروف تكلفة المبيعات 100
        # (قيد المخزون الدوري داخل نفس القيد) = 328 إجمالي المدين.
        self.assertEqual(debit, D("328.00"))
        # التكوين لا الإجمالي وحده: إجمالي 328 بتكوين غلط (كله على 1100 بلا
        # ضريبة ولا تكلفة) كان هيعدّي على فحص الإجمالي.
        per_account = {}
        for line in entry.lines.select_related("account"):
            per_account[line.account.code] = per_account.get(line.account.code, D("0")) + (
                line.debit - line.credit
            )
        self.assertEqual(per_account.get("1100"), D("228.00"))  # ذمة العميل
        self.assertEqual(per_account.get("2100"), D("-28.00"))  # ضريبة المبيعات (دائن)
        self.assertEqual(per_account.get("5000"), D("100.00"))  # تكلفة المبيعات
