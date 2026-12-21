"""دورة الشيكات كما يعملها محاسب في السوق المصري.

شيك وارد من عميل: تسجيل (وعد بلا قيد) → تحصيل → ارتداد.
شيك صادر لمورّد: إصدار → صرف → إلغاء.
شيكات مؤجلة: لا تُحصَّل قبل تاريخ استحقاقها، ولا تلمس البنك قبل
التحصيل — واستلامها الوارد يُرَحّل «أوراق قبض» بند ٣٢ لا إيصال عميل.

الشرط في كل خطوة: لا حركة على 1010/2000 إلا عند التحصيل أو الصرف،
و1100 يُقفل عند الاستلام (1120) ثم يُغلق التحصيل ورقة القبض وحدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, cancel_cheque, clear_cheque, create_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from reports.services import ap_aging, ar_aging
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice, supplier_outstanding
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeCycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل شيكات", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد شيكات", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="CHQ-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="chq",
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-CHQ",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)

    def _ar_report(self):
        """إجمالي أعمار العملاء — لازم يساوي 1100 في الدفتر."""
        return Decimal(str(ar_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01"))

    def _ap_report(self):
        """إجمالي أعمار الموردين — لازم يساوي 2000 في الدفتر."""
        return Decimal(str(ap_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01"))

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def test_post_dated_cheque_posts_notes_receivable_without_bank(self):
        """شيك مؤجل: التسجيل يرحّل «أوراق قبض / العميل» بلا بنك — بند ٣٢.

        الشيك ورقة في الدرج لم تلمس البنك بعد، فقيد الاستلام يقفل ذمة
        العميل على حساب أوراق القبض (1120)؛ والتحصيل وحده يدخل البنك.
        """
        due = self.today + datetime.timedelta(days=30)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="123456",
            bank_name="البنك التجاري",
            amount=Decimal("300"),
            issue_date=self.today,
            due_date=due,
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        # بند ٣٢: ذمة العميل أُقفلت على أوراق القبض عند الاستلام.
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertEqual(self._gl("1120"), Decimal("300.00"))
        # التسوية تعيش على خطة الشيك، والمستحق يتحرك مع 1100 (مصدر واحد):
        # فاتورة 300 سُدّدت بشيك 300 ⇒ صفر.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
        self.assertEqual(self._ar_report(), self._gl("1100"))

        # تحصيل بتاريخ الاستحقاق (مستقبلي) مرفوض: لا قيد في فترة لم تحدث.
        with self.assertRaisesMessage(ValueError, "مستقبل"):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))

        # التحصيل الفعلي وحده يرحّل: مدين البنك / دائن العملاء.
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        # ورقة القبض أُغلقت بالتحصيل، والأعمار صفر — والتسوية على خطة
        # الشيك، فلا يتحرك المستحق الفاتوري (بند ٣٢).
        self.assertEqual(self._gl("1120"), Decimal("0.00"))
        self.assertEqual(self._ar_report(), Decimal("0.00"))
        self.assertEqual(self._ar_report(), self._gl("1100"))

    def test_due_cheque_clears_and_closes_receivable(self):
        yesterday = self.today - datetime.timedelta(days=1)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="654321",
            bank_name="البنك التجاري",
            amount=Decimal("300"),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=yesterday,
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertEqual(self._gl("1120"), Decimal("0.00"))
        self.assertEqual(self._ar_report(), Decimal("0.00"))

    def test_bounced_cheque_restores_receivable_and_bank(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="777",
            bank_name="بنك مصر",
            amount=Decimal("300"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
        )
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        # الشيك المرتجع يعيد الذمة والبنك كما كانا.
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("300.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("300.00"))
        self.assertEqual(self._ar_report(), self._gl("1100"))

    def test_issued_cheque_pays_supplier_and_cancel_before_clear(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-CHQ",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("200.00"))

        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="888",
            bank_name="البنك الأهلي",
            amount=Decimal("200"),
            issue_date=self.today,
            due_date=self.today,
            supplier=self.supplier,
            related_invoice_id=invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        # fix3-5: الشيك المستحق اليوم يُرحَّل عند الإصدار (دفعة مورد +
        # قيد وسيط)، فيصير صافي البنك صفرًا والمورد مسدَّدًا قبل التحصيل.
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": invoice.pk, "amount": "200"}],
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._gl("1010"), Decimal("-200.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        self.assertEqual(self._ap_report(), self._gl("2000"))

    def test_cancel_pending_issued_cheque_has_no_ledger_effect(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="999",
            bank_name="البنك الأهلي",
            amount=Decimal("120"),
            issue_date=self.today,
            due_date=self.today,
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        cancel_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
