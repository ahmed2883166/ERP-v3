"""بند ١٣٢ (عالية): ملف مشترك بين صفّين كان يضيع من صفّ ثانٍ.

`export_company` كان يتخطى أي `storage_name` سبق تسجيله (`seen_files`)،
فإذا أشار صفّان إلى نفس ملف التخزين، الصف الثاني لا يدخل له سطر في بيان
الحزمة، ويأتي بعد الاستعادة بحقل يشير إلى مسار غير موجود — بيانات ناقصة
بلا أي تحذير.

الإصلاح: الملف يُكتب مرة واحدة في الحزمة (توفير)، وكل صف يشير إليه له
سطر في البيان، والاستعادة تكتب لكل صف نسخته الخاصة.
"""

import tempfile
from pathlib import Path

from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.test import TransactionTestCase

from attachments.models import Attachment
from backup.company_export import export_company
from backup.company_restore import restore_company
from partners.models import Customer
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


class SharedFileTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        customer = Customer.objects.create(company=self.company, name="عميل ملف مشترك")
        content_type = ContentType.objects.get_for_model(Customer)
        first = Attachment(
            company=self.company,
            content_type=content_type,
            object_id=customer.pk,
            original_name="عقد مشترك.txt",
        )
        first.file.save("shared.txt", ContentFile(b"shared bytes"), save=True)
        # الصف الثاني يشير إلى **نفس** ملف التخزين (نسخ مرجعي شائع).
        second = Attachment(
            company=self.company,
            content_type=content_type,
            object_id=customer.pk,
            original_name="عقد مشترك (نسخة).txt",
            file=first.file.name,
        )
        second.save()
        self.attachments = [first, second]
        self.shared_name = first.file.name

    def test_both_rows_get_an_entry_in_the_manifest(self):
        manifest = export_company(self.company, self.dir / "pkg.zip", password=PASSWORD)
        entries = [entry for entry in manifest["files"] if entry["storage_name"] == self.shared_name]
        self.assertEqual(len(entries), 2, f"صف واحد فقط سُجّل للملف المشترك: {entries}")
        self.assertEqual(manifest["counts"]["unique_files"], 1, "الملف المشترك كُتب أكثر من مرة في الحزمة")
        self.assertEqual(manifest["counts"]["files"], 2)

    def test_restore_gives_each_row_its_file(self):
        manifest = export_company(self.company, self.dir / "pkg.zip", password=PASSWORD)
        packaged = Path(self._tmp.name) / manifest["container"]["file"]
        report = restore_company(packaged, password=PASSWORD, target="new")
        restored = Attachment.objects.filter(company_id=report["company_id"]).order_by("pk")
        self.assertEqual(restored.count(), 2)
        for attachment in restored:
            self.assertTrue(attachment.file.name, "حقل ملف فارغ بعد الاستعادة")
            self.assertTrue(
                attachment.file.storage.exists(attachment.file.name),
                f"ملف الصف {attachment.pk} غير موجود بعد الاستعادة: {attachment.file.name}",
            )
