"""دفعة إصلاح ١ — نسخ أساسي: بنود ٢٢/٢٠/٢١/٢٥/١٥ + كسر نقل الأصل.

* ٢٢: معرّفات عادية بلا FK (شيك/توزيعه/مرفق/اعتماد/مصدر قيد/ملاحظة/
  بريد/JSON طبقات) تُعاد ربطها بمفاتيح الشركة المستعادة، لا برقمها
  الأصلي الذي يشير لمستند الشركة الأصلية.
* ٢٠/٢١: مراجع عامة بهويتها (عملة بالكود ولو وُجد الرقم بعملة
  مختلفة، موديول غائب بهويته = رفض قبل أي كتابة).
* ٢٥: مسح التصفير بلا تأكيد حفظ نسخة الشركة وكلمة سرها مرفوض.
* ١٥: لقطة مرفقات ما قبل الاستعادة تُقلم، ولا تدخل النسخ التالية،
  والأصل يُنسخ لا يُنقل (فشل نسخ البديل يترك الأصل في مكانه).
"""

import hashlib
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from approvals.models import FinancialApprovalRequest
from attachments.models import Attachment
from audit.models import DocumentNote
from backup import company_graph, package, ref_identity, services
from backup.company_export import export_company
from backup.company_restore import CompanyBackupError, restore_company
from backup.services import backup_dir, confirm_reset, request_reset
from cheques.models import Cheque, ChequeAllocation
from core.models import Company, Currency
from modules.models import Module
from notifications.models import EmailLog
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine, StockCostLayer
from retail.tests import make_company

PASSWORD = "Company-Backup-Pass-123"
ADMIN_PASSWORD = "Manager-Pass-123456"


class RegistryCoverageTests(SimpleTestCase):
    def test_every_plain_id_field_in_scope_is_registered_or_exempt(self):
        handled = {
            ("accounting.JournalEntry", "source_id"),
            ("approvals.FinancialApprovalRequest", "document_id"),
            ("attachments.Attachment", "object_id"),
            ("audit.DocumentNote", "object_id"),
            ("cheques.Cheque", "related_invoice_id"),
            ("cheques.Cheque", "clearance_receipt_id"),
            ("cheques.Cheque", "medical_invoice_id"),
            ("cheques.Cheque", "clearance_payment_id"),
            ("cheques.Cheque", "post_dated_issue_payment_id"),
            ("cheques.Cheque", "related_shipment_id"),
            ("cheques.ChequeAllocation", "invoice_id"),
            ("notifications.EmailLog", "related_id"),
            ("retail.StockCostLayer", "source_id"),
            ("retail.StockLayerConsumption", "source_id"),
            ("retail.StockMovement", "source_id"),
        }
        found = set()
        for label, (model, _path) in company_graph.scoped_models().items():
            for field in ref_identity.plain_id_fields(model):
                if (label, field.name) not in ref_identity.PLAIN_ID_EXEMPT:
                    found.add((label, field.name))
        self.assertEqual(found, handled)

    def test_every_registry_label_exists(self):
        labels = (
            set(ref_identity.JOURNAL_SOURCE_MODELS.values())
            | set(ref_identity.APPROVAL_DOC_MODELS.values())
            | set(ref_identity.EMAIL_RELATED_MODELS.values())
            | set(ref_identity.RESOURCE_TYPE_MODELS.values())
            | set(ref_identity.PLAIN_ID_FIXED.values())
            | set(ref_identity.JSON_ID_KEYS.values())
            | set(ref_identity.GLOBAL_IDENTITY_FIELDS)
        )
        for label in sorted(labels):
            self.assertIsNotNone(apps.get_model(label), label)


class PlainAndGlobalRefsRestoreTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = Path(tempfile.mkdtemp(prefix="fix1-backup-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "company.zip.enc"

        self.customer = Customer.objects.create(company=self.company, name="عميل المعرّفات")
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-900",
            invoice_date="2026-12-01",
        )
        self.product = Product.objects.create(company=self.company, name="صنف")
        self.layer = StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("10"),
            layer_breakdown=[{"layer_id": self.layer.pk, "quantity": "2", "unit_cost": "10"}],
        )
        self.cheque = Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-1",
            bank_name="بنك",
            amount=Decimal("30000"),
            issue_date="2026-12-01",
            due_date="2026-12-15",
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            related_invoice_number="INV-900",
        )
        ChequeAllocation.objects.create(cheque=self.cheque, invoice_id=self.invoice.pk, amount=Decimal("30000"))
        attachment = Attachment(
            company=self.company,
            content_type=ContentType.objects.get_for_model(Customer),
            object_id=self.customer.pk,
            original_name="note.txt",
        )
        attachment.file.save("note.txt", ContentFile(b"note"), save=True)
        FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.SALES_INVOICE,
            document_id=self.invoice.pk,
            document_number="INV-900",
            requested_amount=Decimal("30000"),
            reason="خصم",
            status=FinancialApprovalRequest.Status.APPROVED,
        )
        debit = ChartOfAccount.objects.filter(company=self.company, kind="asset").first()
        credit = ChartOfAccount.objects.filter(company=self.company, kind="revenue").first()
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date="2026-12-01",
            description="بيع",
            source_type="sales_invoice",
            source_id=str(self.invoice.pk),
            created_by=self.user,
        )
        JournalLine.objects.create(entry=entry, account=debit, debit=Decimal("100"))
        JournalLine.objects.create(entry=entry, account=credit, credit=Decimal("100"))
        DocumentNote.objects.create(
            company=self.company,
            user=self.user,
            resource_type="sales_invoice",
            object_id=self.invoice.pk,
            body="ملاحظة",
        )
        EmailLog.objects.create(
            company=self.company,
            to="a@example.com",
            subject="فاتورة",
            related_type="sales_invoice",
            related_id=str(self.invoice.pk),
        )

    def test_plain_ids_remapped_to_restored_company(self):
        manifest = export_company(self.company, self.path, password=PASSWORD)
        # هوية المراجع العامة في الـmanifest، لا أرقامها وحدها.
        self.assertIn("core.Currency", manifest["global_refs"])
        currency_identity = list(manifest["global_refs"]["core.Currency"].values())[0]
        self.assertEqual(currency_identity["code"], self.company.currency.code)

        report = restore_company(self.path, target="new", password=PASSWORD)
        restored = Company.objects.get(pk=report["company_id"])
        invoice = SalesInvoice.objects.get(company=restored)
        customer = Customer.objects.get(company=restored)
        self.assertNotEqual(invoice.pk, self.invoice.pk)

        cheque = Cheque.objects.get(company=restored)
        self.assertEqual(cheque.related_invoice_id, invoice.pk)
        allocation = ChequeAllocation.objects.get(cheque=cheque)
        self.assertEqual(allocation.invoice_id, invoice.pk)
        attachment = Attachment.objects.get(company=restored)
        self.assertEqual(attachment.object_id, customer.pk)
        approval = FinancialApprovalRequest.objects.get(company=restored)
        self.assertEqual(approval.document_id, invoice.pk)
        entry = JournalEntry.objects.get(company=restored)
        self.assertEqual(entry.source_id, str(invoice.pk))
        note = DocumentNote.objects.get(company=restored)
        self.assertEqual(note.object_id, invoice.pk)
        email = EmailLog.objects.get(company=restored)
        self.assertEqual(email.related_id, str(invoice.pk))
        layer = StockCostLayer.objects.get(company=restored)
        line = SalesInvoiceLine.objects.get(invoice=invoice)
        self.assertEqual(line.layer_breakdown[0]["layer_id"], layer.pk)
        self.assertGreaterEqual(report["plain_refs"]["remapped"], 8)

    def test_currency_matched_by_code_even_when_pk_exists_as_other_currency(self):
        export_company(self.company, self.path, password=PASSWORD)
        source_code = self.company.currency.code
        # محاكاة تنصيب آخر: رقم عملة المصدر صار عملة مختلفة، وكود
        # المصدر موجود برقم جديد. الربط بالرقم كان سيغيّر العملة بصمت.
        Currency.objects.filter(pk=self.company.currency_id).update(code="ZZZ")
        Currency.objects.create(code=source_code, name_ar="عملة المصدر")
        report = restore_company(self.path, target="new", password=PASSWORD)
        restored = Company.objects.get(pk=report["company_id"])
        self.assertEqual(restored.currency.code, source_code)
        self.assertNotEqual(restored.currency_id, self.company.currency_id)

    def test_missing_global_identity_refused_before_any_write(self):
        export_company(self.company, self.path, password=PASSWORD)
        module = Module.objects.order_by("pk").first()
        Module.objects.filter(pk=module.pk).update(code="missing-module-code")
        companies_before = Company.objects.count()
        with self.assertRaises(CompanyBackupError) as ctx:
            restore_company(self.path, target="new", password=PASSWORD)
        self.assertIn("مراجع عامة", str(ctx.exception))
        self.assertEqual(Company.objects.count(), companies_before)


class ResetAcknowledgementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.addCleanup(shutil.rmtree, backup_dir() / "companies" / f"c{self.company.pk}", True)

    def test_wipe_refused_without_company_backup_acknowledgement(self):
        data = request_reset(self.user)
        self.addCleanup((backup_dir() / data["backup"]["filename"]).unlink, True)
        self.assertIsNotNone(data["company_backup"])
        with self.assertRaises(services.BackupError) as ctx:
            confirm_reset(self.user, data["token"], ADMIN_PASSWORD, self.company.name)
        self.assertIn("كلمة سر", str(ctx.exception))
        # لا مسح، والرمز لم يُحرق: التأكيد الصحيح بعده يعمل.
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())
        self.user.refresh_from_db()
        summary = confirm_reset(
            self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True
        )
        self.assertGreater(summary["total_deleted"], 0)


class PreRestoreSnapshotTests(SimpleTestCase):
    def _bundle(self, source, items):
        return SimpleNamespace(
            media_dir=str(source),
            manifest={"parts": {"media": {"items": items}}},
        )

    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return [path.name, len(data), hashlib.sha256(data).hexdigest()]

    def test_snapshot_copied_not_moved_and_pruned_and_not_rescanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "media"
            source = Path(tmp) / "bundle-media"
            root.mkdir()
            # ثلاث لقطات قديمة + ملف حي سيُستبدل.
            for stamp in ("20260101_000000-a", "20260102_000000-b", "20260103_000000-c"):
                old = root / f".pre-restore-{stamp}" / "old.txt"
                old.parent.mkdir(parents=True)
                old.write_bytes(b"old")
            (root / "doc.txt").write_bytes(b"original")
            item = self._write(source / "doc.txt", b"restored-content")

            result = services.restore_bundle_media(self._bundle(source, [item]), target=root)

            self.assertEqual((root / "doc.txt").read_bytes(), b"restored-content")
            snapshot = Path(result["snapshot_dir"])
            self.assertEqual((snapshot / "doc.txt").read_bytes(), b"original")
            # تقليم: أحدث لقطتين فقط (الجديدة + أحدث قديمة).
            snapshots = sorted(p.name for p in root.iterdir() if p.name.startswith(".pre-restore-"))
            self.assertEqual(len(snapshots), 2)
            self.assertIn(snapshot.name, snapshots)
            self.assertEqual(result["snapshot_pruned"], 2)
            # المسح للنسخة التالية لا يحمل اللقطات: لا تضخم.
            files, _notes = package.scan_media(root)
            self.assertEqual([name for name, _size in files], ["doc.txt"])

    def test_failed_replacement_copy_leaves_original_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "media"
            source = Path(tmp) / "bundle-media"
            root.mkdir()
            (root / "doc.txt").write_bytes(b"original")
            item = self._write(source / "doc.txt", b"restored-content")
            real_copy2 = shutil.copy2

            def failing_copy2(src, dst, *args, **kwargs):
                if str(src).startswith(str(source)):
                    raise OSError("قرص ممتلئ")
                return real_copy2(src, dst, *args, **kwargs)

            with patch.object(services.shutil, "copy2", side_effect=failing_copy2):
                result = services.restore_bundle_media(self._bundle(source, [item]), target=root)
            # الأصل في مكانه (كان يُنقل للقطة فيختفي من الوجهة)،
            # والخطأ مُبلَّغ لا صامت.
            self.assertEqual((root / "doc.txt").read_bytes(), b"original")
            self.assertTrue(result["errors"])
            snapshot = Path(result["snapshot_dir"])
            self.assertEqual((snapshot / "doc.txt").read_bytes(), b"original")

    def test_old_bundle_snapshots_are_ignored_not_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "media"
            source = Path(tmp) / "bundle-media"
            root.mkdir()
            (root / "doc.txt").write_bytes(b"live")
            item = self._write(source / "doc.txt", b"live")
            stale = source / ".pre-restore-20260101_000000-a" / "doc.txt"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"stale")
            stale_item = [
                ".pre-restore-20260101_000000-a/doc.txt",
                len(b"stale"),
                hashlib.sha256(b"stale").hexdigest(),
            ]
            result = services.restore_bundle_media(self._bundle(source, [item, stale_item]), target=root)
            self.assertEqual((root / "doc.txt").read_bytes(), b"live")
            self.assertEqual(result["ignored_snapshots"], 1)
            self.assertEqual(result["mismatches"], [])
            self.assertFalse((root / ".pre-restore-20260101_000000-a").exists())
