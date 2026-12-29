"""قاعدة أحمد (٢٨/١٢): «أي حاجة دخلت خزينة أو شيك لا يمكن أن تُحذف».

العيب على الكود:
- `SalesReturnViewSet` (retail/views.py:1686) كان **بلا أي حماية**: حذف
  مرتجع **مرحّل** يمرّ، و`SalesReturn.journal_entry` بـ`SET_NULL`
  (retail/models.py:1535) فيبقى القيد بلا مستند وتُحذف البنود وحركات
  المخزون — والمرتجع نفسه قد يكون ردّ نقدية من الخزينة (`treasury_account`).
- `SalesQuotationViewSet` و`SalesOrderViewSet` كذلك بلا حماية حالة.
- حذف دورة مرتبات مرحّلة كان يرمي `ProtectedError` (خطأ ٥٠٠) بدل رسالة عربية.

الإصلاح:
- `core/document_guards.py`: فحص مركزي يرفض الحذف إذا كان قيد المستند يمسّ
  حساب خزينة/بنك أو كان عليه صف حركة خزينة/شيك مرتبط.
- حماية حالة في مرتجع البيع وعرض السعر (مسودة فقط).
- `ProtectedError` في دورة المرتبات ← ٤٠٠ برسالة عربية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from core.document_guards import treasury_or_cheque_reasons
from modules.services import activate_module
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesQuotation, SalesReturn
from treasury.models import TreasuryAccount


class DraftDeletionGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        activate_module(cls.company, "retail")
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل الحذف", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="DEL-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _return(self, status=SalesReturn.Status.DRAFT, journal=None):
        return SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            return_date=datetime.date.today(),
            status=status,
            journal_entry=journal,
        )

    # ------------------------------------------------ مرتجع البيع
    def test_posted_sales_return_cannot_be_deleted(self):
        ret = self._return(status=SalesReturn.Status.POSTED)
        resp = self.client.delete(f"/api/retail/returns/{ret.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(SalesReturn.objects.filter(pk=ret.pk).exists())

    def test_draft_sales_return_can_be_deleted(self):
        ret = self._return()
        resp = self.client.delete(f"/api/retail/returns/{ret.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(SalesReturn.objects.filter(pk=ret.pk).exists())

    # ------------------------------------------------ عرض السعر
    def test_accepted_quotation_cannot_be_deleted(self):
        quotation = SalesQuotation.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            quotation_date=datetime.date.today(),
            status="ACCEPTED",
        )
        resp = self.client.delete(f"/api/retail/quotations/{quotation.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)

    # ------------------------------------------------ خزينة/بنك
    def test_journal_touching_treasury_blocks_delete(self):
        """قيد الفاتورة الذي مسّ الخزينة يمنع حذفها حتى وهي مسودة."""
        entry = JournalEntry.objects.create(
            company=self.company,
            entry_date=datetime.date.today(),
            description="حركة خزينة",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=self.cash.account, debit=Decimal("100"), credit=Decimal("0"))
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method="CREDIT",
            journal_entry=entry,
        )
        reasons = treasury_or_cheque_reasons(invoice)
        self.assertTrue(reasons, "الفحص ما التقطش قيدًا يمسّ الخزينة")
        resp = self.client.delete(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_journal_without_treasury_does_not_block(self):
        """قيد بلا سطر خزينة لا يمنع الحذف (الفحص ليس «أي قيد»)."""
        entry = JournalEntry.objects.create(
            company=self.company,
            entry_date=datetime.date.today(),
            description="قيد عادي",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(
            entry=entry, account=get_account(self.company, "1100"), debit=Decimal("100"), credit=Decimal("0")
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method="CREDIT",
            journal_entry=entry,
        )
        self.assertEqual(treasury_or_cheque_reasons(invoice), [])
