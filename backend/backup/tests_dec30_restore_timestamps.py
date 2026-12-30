"""الاسترجاع يحافظ على تواريخ إنشاء الصفوف (مراجعة مسار استرجاع الشركة ٣٠/١٢/٢٠٢٦).

`_insert_rows` يستخدم `bulk_create` عمدًا (يتجاوز save وإشارات النماذج)،
لكن `bulk_create` يمرّ على `pre_save` لكل حقل: أي حقل `auto_now_add`
(`created_at` في كل مستندات البرنامج) يُكتب بوقت الاسترجاع، فتُستعاد
الشركة كلها وتواريخ إنشاء عملائها وقيودها ومستنداتها = لحظة الاسترجاع.
التحقق بعد الاسترجاع يقارن الأعداد والميزان فقط، فلا يكتشف الفقد.

الإصلاح: تُقرأ قيم `auto_now_add` من صف النسخة وتُعاد بتحديث مباشر
(`bulk_update` لا يمرّ على `pre_save`) بعد الإدراج.
"""

import shutil
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from django.test import TransactionTestCase
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from backup.company_export import export_company
from backup.company_restore import _auto_add_fields, _parse_row_datetime, restore_company
from partners.models import Customer
from retail.tests import make_company

PASSWORD = "correct-horse-battery-staple"


class RestoreTimestampsTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = Path(tempfile.mkdtemp(prefix="restore-timestamps-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "company.zip.enc"
        self.old_customer_time = timezone.make_aware(datetime(2024, 5, 1, 9, 30))
        self.old_entry_time = timezone.make_aware(datetime(2024, 6, 15, 14, 5))
        self.customer = Customer.objects.create(company=self.company, name="عميل قديم")
        Customer.objects.filter(pk=self.customer.pk).update(created_at=self.old_customer_time)
        self.entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date="2024-06-15",
            description="قيد قديم",
            created_by=self.user,
        )
        JournalEntry.objects.filter(pk=self.entry.pk).update(created_at=self.old_entry_time)

    def test_created_at_survives_export_and_restore(self):
        export_company(self.company, self.path, password=PASSWORD)
        report = restore_company(self.path, target="new", password=PASSWORD)
        company_id = report["company_id"]
        customer = Customer.objects.filter(company_id=company_id, name="عميل قديم").first()
        entry = JournalEntry.objects.filter(company_id=company_id, description="قيد قديم").first()
        self.assertIsNotNone(customer)
        self.assertIsNotNone(entry)
        self.assertEqual(
            customer.created_at, self.old_customer_time, "تاريخ إنشاء العميل يُستعاد من النسخة لا وقت الاسترجاع"
        )
        self.assertEqual(entry.created_at, self.old_entry_time, "تاريخ إنشاء القيد يُستعاد من النسخة لا وقت الاسترجاع")

    def test_balance_is_still_preserved(self):
        # الحارس القديم لا يُكسر: الميزان والأعداد زي ما هي.
        debit = ChartOfAccount.objects.filter(company=self.company, kind="asset").first()
        credit = ChartOfAccount.objects.filter(company=self.company, kind="revenue").first()
        JournalLine.objects.create(entry=self.entry, account=debit, debit=Decimal("100.00"))
        JournalLine.objects.create(entry=self.entry, account=credit, credit=Decimal("100.00"))
        export_company(self.company, self.path, password=PASSWORD)
        report = restore_company(self.path, target="new", password=PASSWORD)
        self.assertEqual(report["totals"]["total_debit"], report["totals"]["total_credit"])


class AutoAddFieldHelperTests(TransactionTestCase):
    def test_detects_auto_now_add_fields(self):
        names = {field.attname for field in _auto_add_fields(Customer)}
        self.assertIn("created_at", names)

    def test_parses_iso_values(self):
        value = _parse_row_datetime("2024-05-01T09:30:00+00:00")
        self.assertIsNotNone(value)
        self.assertEqual(value.year, 2024)

    def test_blank_or_bad_values_are_none(self):
        self.assertIsNone(_parse_row_datetime(""))
        self.assertIsNone(_parse_row_datetime(None))
        self.assertIsNone(_parse_row_datetime("not-a-date"))
