"""بند ٥ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): `entry_date` في عكس فاتورة البيع.

قبل الإصلاح: الـView كان يقرأ `entry_date` من `request.data`، والمدقق قبله
(`SalesInvoiceReasonSerializer`) يرفضه كحقل غير معروف (400) — فلا يمكن عكس
فاتورة بتاريخ داخل شهرها لو اليوم في شهر آخر.
"""

import datetime

from django.test import TestCase

from retail.serializers import SalesInvoiceReasonSerializer, SalesInvoiceReverseSerializer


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
