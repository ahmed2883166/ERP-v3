"""بند ١٤٣ (عالية): قيود المسودة كانت تضيع من ميزان التصدير بلا تحذير.

`trial_balance` كان يحسب `entry__status="POSTED"` فقط. القيود غير المرحّلة
تُصدَّر كصفوف، لكن الميزان لا يعكسها، فالتحقق بعد الاسترجاع كان يمرّ
«ناجحًا» ولو ضاعت. صار التصدير يعدّها ويحذّر منها صراحة، والاسترجاع
يقارن عدّها.

تستات نصية/بيانية على حزمة حقيقية: تُصدَّر شركة فيها قيد مرحّل وقيد مسودة،
ثم تُسترجع ويُقارن التقرير.
"""

import json
import tempfile
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.test import TransactionTestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from backup import export_crypto
from backup.company_export import _manifest_checksum, export_company
from backup.company_restore import CompanyBackupError, restore_company
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


class DraftEntriesInTheBalanceTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        debit = ChartOfAccount.objects.filter(company=self.company, kind="asset").first()
        credit = ChartOfAccount.objects.filter(company=self.company, kind="revenue").first()
        posted = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=date(2026, 12, 1),
            description="بيع مرحّل",
            created_by=self.user,
        )
        JournalLine.objects.create(entry=posted, account=debit, debit=Decimal("1000"))
        JournalLine.objects.create(entry=posted, account=credit, credit=Decimal("1000"))
        draft = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=date(2026, 12, 2),
            description="قيد مسودة",
            status="",
            created_by=self.user,
        )
        JournalLine.objects.create(entry=draft, account=debit, debit=Decimal("250"))
        JournalLine.objects.create(entry=draft, account=credit, credit=Decimal("250"))
        manifest = export_company(self.company, self.dir / "pkg.zip", password=PASSWORD)
        self.manifest = manifest
        self.packaged = self.dir / manifest["container"]["file"]

    def test_export_counts_the_draft_entries(self):
        totals = self.manifest.get("totals") or {}
        self.assertEqual(totals.get("unposted_entries"), 1, "قيد المسودة غير معدود في الميزان")
        self.assertEqual(totals.get("unposted_lines"), 2)

    def test_export_warns_about_the_drafts(self):
        warnings = self.manifest.get("warnings") or []
        self.assertTrue(
            any("غير مرحّل" in text for text in warnings),
            f"لا تحذير من قيود غير مرحّلة في البيان: {warnings}",
        )

    def test_restore_reports_the_draft_entries_and_passes(self):
        report = restore_company(self.packaged, password=PASSWORD, target="new")
        self.assertEqual(report["totals"].get("unposted_entries"), 1)
        self.assertFalse(report.get("mismatches"), report.get("mismatches"))

    def test_restore_flags_a_package_that_lost_its_drafts(self):
        """حزمة تقول إن فيها مسودات والوجهة بلا مسودات = فرق ظاهر لا نجاح صامت."""
        plain = export_crypto.decrypt_bytes(self.packaged.read_bytes(), PASSWORD)
        source = self.dir / "plain.zip"
        source.write_bytes(plain)
        tampered = self.dir / "tampered.zip"
        with zipfile.ZipFile(source) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries["manifest.json"].decode("utf-8"))
        manifest["totals"]["unposted_entries"] = 9
        manifest["checksum"] = _manifest_checksum(manifest)
        entries["manifest.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        with zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in entries.items():
                archive.writestr(name, payload)
        with self.assertRaises(CompanyBackupError) as caught:
            restore_company(tampered, password=None, target="new")
        self.assertIn("قيود غير مرحّلة", str(caught.exception), "فرق في عدد المسودات لم يُبلَّغ")
