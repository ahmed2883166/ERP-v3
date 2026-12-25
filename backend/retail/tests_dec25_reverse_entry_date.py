"""بند ٥ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): `entry_date` في عكس فاتورة البيع.

قبل الإصلاح: الـView كان يقرأ `entry_date` من `request.data`، والمدقق قبله
(`SalesInvoiceReasonSerializer`) يرفضه كحقل غير معروف (400) — فلا يمكن عكس
فاتورة بتاريخ داخل شهرها لو اليوم في شهر آخر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product
from retail.serializers import SalesInvoiceReasonSerializer, SalesInvoiceReverseSerializer
from retail.services import pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount


class SalesInvoiceReverseEntryDateTests(TestCase):
    def test_reverse_serializer_accepts_entry_date(self):
        serializer = SalesInvoiceReverseSerializer(data={"reason": "تصحيح", "entry_date": "2026-01-26"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["entry_date"], datetime.date(2026, 1, 26))

    def test_entry_date_is_optional(self):
        serializer = SalesInvoiceReverseSerializer(data={"reason": "تصحيح"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data.get("entry_date"))

    def test_reason_serializer_still_rejects_unknown_fields(self):
        # سبب الرفض القديم (400) — يُثبت أن المشكلة كانت في المدقق لا في الخدمة.
        serializer = SalesInvoiceReasonSerializer(data={"reason": "تصحيح", "entry_date": "2026-01-26"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("entry_date", serializer.errors)


class ReverseEntryDateEndToEndTests(TestCase):
    """قيد العكس نفسه بيتأرخ بالتاريخ الممرَّر — لا المدقق بس."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("500"),
            branch=self.branch,
        )
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="REV-DATE-1", sale_price=Decimal("100"), cost_method="FIFO"
        )
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
            source_type="test",
            source_id="rev-date-seed",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_reversal_journal_is_dated_on_the_passed_entry_date(self):
        # الفاتورة في نوفمبر، والنهاردة ديسمبر: العكس لازم يقع في نوفمبر
        # بتاريخ يمرره المستخدم، وإلا وقع في شهر غلط أو رُفض لأن نوفمبر مقفل.
        with self.settings(TEST_TODAY=datetime.date(2026, 11, 10)):
            session = self.client.post(
                "/api/retail/pos-sessions/",
                {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
                format="json",
            )
            self.assertEqual(session.status_code, 201, session.content)
            invoice = pos_sale(
                company=self.company,
                branch=self.branch,
                payment_method="CASH",
                treasury_account=self.cash,
                items=[{"product": self.product, "quantity": Decimal("1")}],
                created_by=self.user,
            )
        resp = self.client.post(
            f"/api/retail/invoices/{invoice.pk}/reverse/",
            {"reason": "تصحيح تاريخ", "entry_date": "2026-11-12"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        reversal = invoice.journal_entry.reversals.order_by("entry_date").first()
        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.entry_date, datetime.date(2026, 11, 12))
