"""بندان عاليان في نسخة الشركة: ١١٢ (إصدار مختلف) و١٠٩ (العملة).

١١٢: نسخة من إصدار أحدث كانت تُستعاد «بنجاح» مع تجاهل الجداول التي لا
يعرفها هذا الإصدار (`_restore`) والحقول الغريبة (`_decode_row`) — بيانات
ناقصة وتقرير ناجح. صار المخطط يُقارن قبل أي كتابة ويُرفض الفرق.

١٠٩: عملة الشركة كانت تُقرأ من مفتاح غير موجود في الصف، فيسقط الاسترجاع
على «أول عملة في القاعدة» بصمت — كل مبالغ الشركة تتغير. صار المطابقة
بالكود من بيان النسخة، وبلا مطابقة يرفض صراحة.
"""

import json
import tempfile
import zipfile
from pathlib import Path

from django.test import TransactionTestCase

from backup import export_crypto
from backup.company_export import _manifest_checksum, export_company
from backup.company_restore import CompanyBackupError, restore_company
from core.models import Company
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


def _repack(source, dest, mutate):
    """يفك الحزمة، يمرّر تعديلًا على (manifest, entries)، ويعيد بناء zip مفتوح."""
    plain = export_crypto.decrypt_bytes(Path(source).read_bytes(), PASSWORD)
    with zipfile.ZipFile(_bytes_file(plain)) as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        entries = {name: archive.read(name) for name in archive.namelist()}
    mutate(manifest, entries)
    entries["manifest.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return Path(dest)


def _bytes_file(payload):
    import io

    return io.BytesIO(payload)


class CompanyBackupVersionAndCurrencyTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.manifest = export_company(self.company, self.dir / "pkg.zip", password=PASSWORD)
        self.packaged = self.dir / self.manifest["container"]["file"]
        self.before = Company.objects.count()

    # ------------------------------------------------------------ ١١٢

    def test_newer_version_table_is_refused_not_dropped(self):
        """جدول لا يعرفه هذا الإصدار كان يُصفّى ويُقال «ناجح»."""

        def mutate(manifest, entries):
            name = "data/demo.FutureModel.jsonl"
            payload = json.dumps({"id": 1, "company_id": 1, "label": "من إصدار أحدث"}).encode("utf-8")
            entries[name] = payload
            import hashlib

            manifest["tables"]["demo.FutureModel"] = {
                "file": name,
                "rows": 1,
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            manifest["checksum"] = _manifest_checksum(manifest)

        package = _repack(self.packaged, self.dir / "newer.zip", mutate)
        with self.assertRaises(CompanyBackupError) as caught:
            restore_company(package, password=None, target="new")
        message = str(caught.exception)
        self.assertIn("إصدار مختلف", message)
        self.assertIn("demo.FutureModel", message)
        self.assertEqual(Company.objects.count(), self.before, "أُنشئت شركة من نسخة مخططها غير مطابق")

    def test_newer_version_field_is_refused_not_dropped(self):
        """حقل لا يعرفه هذا الإصدار كان يُهمل في `_decode_row` بصمت."""

        def mutate(manifest, entries):
            name = manifest["tables"]["core.Company"]["file"]
            rows = [json.loads(line) for line in entries[name].decode("utf-8").splitlines() if line.strip()]
            rows[0]["future_field"] = "قيمة من إصدار أحدث"
            payload = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows).encode("utf-8")
            entries[name] = payload
            import hashlib

            manifest["tables"]["core.Company"]["sha256"] = hashlib.sha256(payload).hexdigest()
            manifest["checksum"] = _manifest_checksum(manifest)

        package = _repack(self.packaged, self.dir / "newer-field.zip", mutate)
        with self.assertRaises(CompanyBackupError) as caught:
            restore_company(package, password=None, target="new")
        self.assertIn("future_field", str(caught.exception))
        self.assertEqual(Company.objects.count(), self.before)

    def test_same_version_package_still_restores(self):
        """الفحص الجديد لا يرفض نسخة سليمة من نفس الإصدار."""
        report = restore_company(self.packaged, password=PASSWORD, target="new")
        self.assertIsNotNone(Company.objects.filter(pk=report["company_id"]).first())

    # ------------------------------------------------------------ ١٠٩

    def test_missing_currency_is_refused_not_replaced_by_first(self):
        """عملة غائبة كانت تُستبدل بأول عملة في القاعدة بصمت."""
        source_code = (self.manifest.get("company") or {}).get("currency")
        self.assertTrue(source_code, "البيان لا يحمل كود عملة الشركة")

        def mutate(manifest, entries):
            name = manifest["tables"]["core.Company"]["file"]
            rows = [json.loads(line) for line in entries[name].decode("utf-8").splitlines() if line.strip()]
            rows[0]["currency_id"] = 999999
            rows[0].pop("__currency_code__", None)
            payload = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows).encode("utf-8")
            entries[name] = payload
            import hashlib

            manifest["tables"]["core.Company"]["sha256"] = hashlib.sha256(payload).hexdigest()
            manifest["company"]["currency"] = "ZZZ"
            manifest["checksum"] = _manifest_checksum(manifest)

        package = _repack(self.packaged, self.dir / "bad-currency.zip", mutate)
        with self.assertRaises(CompanyBackupError) as caught:
            restore_company(package, password=None, target="new")
        self.assertIn("ZZZ", str(caught.exception))
        self.assertEqual(Company.objects.count(), self.before, "أُنشئت شركة بعملة مخمّنة")
