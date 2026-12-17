"""تقرير المراجعة الشامل (١٦/١٢/٢٠٢٦) — البندان ١-٢ في المشتريات.

١) مرتجع مورّد مستقل بلا فاتورة أصل بسعر حر: كان يُرحَّل بلا أي اعتماد
   فيُخفّض 2000 بما لم يُشترَ أصلًا ويُفتح 4200 إيرادًا وهميًا. صار
   يشترط اعتماد مشتريات (purchasing:approve) كمرتجع البيع المستقل.
٢) عكس فاتورة شراء عليها دفعة مخصصة: كان ينجح ويترك التخصيص معلّقًا على
   فاتورة معكوسة ويفصل 2000 عن مستحق المورد. صار يُرفض كجانب المبيعات.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.models import User
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierPayment,
)
from purchasing.services import (
    post_purchase_invoice,
    post_purchase_return,
    reverse_purchase_invoice,
)
from purchasing.tests import make_company
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


class _PurchaseBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="PR-B1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _buy(self, qty="10", unit_cost="100"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-RB-1",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return post_purchase_invoice(invoice, user=self.user)

    def _independent_return(self, qty="10", unit_cost="1000"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-RB-1",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return pr


class IndependentPurchaseReturnApprovalTests(_PurchaseBase):
    """البند ١: مرتجع مستقل بلا فاتورة بسعر حر يمر باعتماد مدير فقط."""

    def test_independent_return_requires_manager_approval(self):
        self._buy()
        pr = self._independent_return()
        roles = seed_default_roles(self.company)
        writer = User.objects.create_user(
            username="pr-writer",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(writer, roles["viewer"], self.company, self.branch)
        with self.assertRaisesMessage(ValueError, "اعتماد مدير"):
            post_purchase_return(pr, user=writer)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertIsNone(pr.journal_entry_id)
        # لا أثر: لا ذمة ولا إيراد ولا مخزون تغيّر.
        self.assertEqual(self._gl("2000"), Decimal("-1000"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("1000"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))

    def test_independent_return_without_user_is_refused(self):
        self._buy()
        pr = self._independent_return()
        with self.assertRaisesMessage(ValueError, "اعتماد مدير"):
            post_purchase_return(pr, user=None)

    def test_default_price_is_book_cost_and_no_revenue(self):
        """سعر غير محدد = التكلفة الدفترية، وبلا أي إيراد 4200."""
        self._buy()
        pr = self._independent_return(unit_cost="0")
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.POSTED)
        self.assertEqual(pr.lines.get().unit_cost, Decimal("100.0000"))
        self.assertEqual(self._gl("2000"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("0"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5100"), Decimal("0"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("0"))

    def test_small_price_difference_goes_to_price_variance_not_revenue(self):
        """فرق 10% على التكلفة: ذمة بحدود التكلفة + فرق على 5100، لا 4200."""
        self._buy()
        pr = self._independent_return(unit_cost="110")
        post_purchase_return(pr, user=self.user)
        self.assertEqual(self._gl("2000"), Decimal("100"))
        self.assertEqual(self._gl("1200"), Decimal("0"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5100"), Decimal("-100"))

    def test_price_far_above_book_cost_is_refused(self):
        """سعر 1,000 على تكلفة 100: مرفوض — لا قيد إيراد وهمي بموافقة مدير."""
        self._buy()
        pr = self._independent_return(unit_cost="1000")
        with self.assertRaisesMessage(ValueError, "بأكثر من 20%"):
            post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertEqual(self._gl("2000"), Decimal("-1000"))
        self.assertEqual(self._gl("1200"), Decimal("1000"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5100"), Decimal("0"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))


class ReverseInvoiceWithPaymentAllocationTests(_PurchaseBase):
    """البند ٢: عكس فاتورة عليها دفعة مخصصة مرفوض."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="خزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
        )

    def setUp(self):
        super().setUp()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()

    def _pay(self, invoice, amount="1000"):
        """دفعة مرحّلة بتخصيص مخزَّن — الحالة التي يفشل عكس الفاتورة عليها."""
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            number="SP-RB-1",
            payment_date=self.today,
            amount=Decimal(amount),
            status=SupplierPayment.Status.POSTED,
        )
        PaymentAllocation.objects.create(payment=payment, invoice=invoice, amount=Decimal(amount))
        return payment

    def test_reverse_refused_while_payment_allocation_exists(self):
        invoice = self._buy()
        payment = self._pay(invoice)
        with self.assertRaisesMessage(ValueError, "تخصيص"):
            reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        # القيد والتخصيص كما هما: لا قيد عكس ولا مخزون عاد.
        self.assertEqual(self._gl("2000"), Decimal("-1000"))
        self.assertEqual(self._gl("1200"), Decimal("1000"))
        self.assertEqual(PaymentAllocation.objects.filter(payment=payment, invoice=invoice).count(), 1)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))

    def test_reverse_allowed_after_allocation_removed(self):
        """رفع التخصيص (كإلغائه من شاشة الدفعة) يعيد العكس المسموح."""
        invoice = self._buy()
        payment = self._pay(invoice)
        PaymentAllocation.objects.filter(payment=payment, invoice=invoice).delete()
        payment.status = SupplierPayment.Status.REVERSED
        payment.save(update_fields=["status"])
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(self._gl("1200"), Decimal("0"))
