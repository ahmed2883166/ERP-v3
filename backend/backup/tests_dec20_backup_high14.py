"""بند ١٣١ (عالية): «تصفير الشركة» يمسح صفوف القاعدة ويترك ملفاتها على القرص.

`perform_wipe` كان يحذف الصفوف فقط. ملفات المرفقات (عقود، صور، مستندات)
تبقى في `media/attachments/<company_id>/…` بعد المسح: بيانات العميل
المرفوعة تبقى متاحة على القرص، والمساحة لا تُستعاد، والعميل يظن أنه صفّر.

الإصلاح: بعد نجاح معاملة المسح (لا قبلها) تُحذف ملفات الشركة من التخزين
ويُعاد عددها في تقرير التصفير.
"""

import tempfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.test import TransactionTestCase, override_settings

from attachments.models import Attachment
from backup import services
from core.models import Company
from retail.tests import make_company


class WipeMediaTests(TransactionTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.media = Path(self._tmp.name) / "media"
        self.media.mkdir()
        self.addCleanup(self._restore_media_setting)
        self._media_override = override_settings(MEDIA_ROOT=str(self.media))
        self._media_override.enable()

    def _restore_media_setting(self):
        self._media_override.disable()

    def _company_with_files(self, count=2):
        company, branch, user = make_company()
        # شعار الشركة: حقل ملف بلا إشارة تحذف ملفه مع الصف — يبقى بعد التصفير.
        company.logo.save("logo.png", ContentFile(b"\x89PNG logo"), save=True)
        from django.contrib.contenttypes.models import ContentType
        from partners.models import Customer

        customer = Customer.objects.create(company=company, name="عميل ملفات")
        content_type = ContentType.objects.get_for_model(Customer)
        names = []
        for index in range(count):
            attachment = Attachment(
                company=company,
                content_type=content_type,
                object_id=customer.pk,
                original_name=f"عقد-{index}.txt",
            )
            attachment.file.save(f"contract-{index}.txt", ContentFile(b"secret contract"), save=True)
            names.append(attachment.file.name)
        names.append(company.logo.name)
        return company, user, names

    def test_wipe_deletes_the_company_files_from_disk(self):
        company, admin, names = self._company_with_files()
        for name in names:
            self.assertTrue((self.media / name).is_file(), name)
        report = services.perform_wipe(company, actor=admin)
        # المرفقات تُحذف بإشارة post_delete عند حذف صفها؛ الإحصاء هنا لما
        # حذفه التصفير نفسه (الشعار وغيره) — المهم ألّا يبقى ملف.
        self.assertGreaterEqual(report["media_files_deleted"], 1)
        for name in names:
            self.assertFalse((self.media / name).exists(), f"ملف الشركة لسه على القرص بعد التصفير: {name}")

    def test_wipe_keeps_another_company_files(self):
        """ملفات شركة أخرى (أو شعارها) لا تُمس — الحذف بمعرّف الشركة."""
        from django.core.files.base import ContentFile as _ContentFile
        from django.core.files.storage import default_storage

        company, admin, names = self._company_with_files(1)
        foreign = f"attachments/{company.pk + 9999}/customer/1/foreign.txt"
        default_storage.save(foreign, _ContentFile(b"other company"))
        logo_foreign = "company-logos/other-company.png"
        default_storage.save(logo_foreign, _ContentFile(b"other logo"))
        services.perform_wipe(company, actor=admin)
        self.assertTrue(default_storage.exists(foreign), "تصفير شركة مسح ملفات شركة تانية")
        self.assertTrue(default_storage.exists(logo_foreign), "تصفير شركة مسح شعار شركة تانية")

    def test_media_failure_does_not_fail_the_wipe(self):
        """فشل حذف الملفات بعد مسح تم: يُبلَّغ في التقرير ولا يُرجع خطأ."""
        from unittest import mock

        company, admin, names = self._company_with_files(1)
        with mock.patch.object(services, "purge_company_media", side_effect=RuntimeError("تخزين مقفول")):
            report = services.perform_wipe(company, actor=admin)
        self.assertEqual(report["media_files_deleted"], 0)
        self.assertIn("تخزين مقفول", report["media_purge_error"])
        self.assertFalse(Company.objects.filter(pk=company.pk).exists(), "التصفير نفسه لم يكتمل")

    def test_report_counts_what_was_deleted(self):
        company, admin, names = self._company_with_files(3)
        report = services.perform_wipe(company, actor=admin)
        self.assertGreaterEqual(report["media_files_deleted"], 1)
        self.assertFalse(Company.objects.filter(pk=company.pk).exists())
