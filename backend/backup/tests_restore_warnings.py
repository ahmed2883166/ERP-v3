"""تحذير ما بعد الاستعادة: ترقيم المستندات.

الاستعادة ترجّع البيانات (ومعها عدّادات الترقيم) لتاريخ النسخة. لو أُصدر
بعد النسخة مستند برقم 42..99، فأول مستند جديد بعد الاستعادة سيأخذ 42
مرة أخرى — ازدواج رقم في مستند محاسبي. التحذير يُقال للمستخدم، لكنه
يُقال **فقط** حين يوجد ترقيم فعلًا: تحذير دائم في كل استعادة يفقد معناه.
"""

import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, TransactionTestCase, override_settings

from backup import services
from backup.tests import _drop_scratch
from backup.tests_dec19_backup_package import FIELD_KEY, KEY_A, _license_file, _media_tree
from core.models import Sequence
from retail.models import Product
from retail.tests import make_company


class NumberingWarningTextTests(TestCase):
    """الشرط نفسه — بلا قاعدة بيانات."""

    def test_no_numbering_means_no_warning(self):
        state = {"sequences": 0, "highest": 0, "legacy_counters": 0, "legacy_highest": 0}
        self.assertIsNone(services.numbering_rollback_warning(state))

    def test_missing_state_means_no_warning(self):
        self.assertIsNone(services.numbering_rollback_warning(None))

    def test_modern_sequence_triggers_warning(self):
        state = {"sequences": 3, "highest": 41, "legacy_counters": 0, "legacy_highest": 0}
        self.assertEqual(services.numbering_rollback_warning(state), services.NUMBERING_ROLLBACK_WARNING)

    def test_legacy_company_counter_triggers_warning(self):
        state = {"sequences": 0, "highest": 0, "legacy_counters": 99, "legacy_highest": 41}
        self.assertEqual(services.numbering_rollback_warning(state), services.NUMBERING_ROLLBACK_WARNING)

    def test_warning_names_the_consequence(self):
        text = services.NUMBERING_ROLLBACK_WARNING
        self.assertIn("ترقيم المستندات", text)
        self.assertIn("يتكرر", text)


class NumberingStateTests(TestCase):
    """قراءة الحالة من قاعدة البيانات المستعادة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_company_without_documents_reports_zero(self):
        state = services.numbering_rollback_state()
        self.assertEqual(state["sequences"], 0)
        self.assertIsNone(services.numbering_rollback_warning(state))

    def test_sequence_rows_are_counted_with_highest_value(self):
        Sequence.objects.create(company=self.company, doc_type="sales_invoice", value=41)
        Sequence.objects.create(company=self.company, doc_type="purchase_invoice", value=7)
        state = services.numbering_rollback_state()
        self.assertEqual(state["sequences"], 2)
        self.assertEqual(state["highest"], 41)
        self.assertEqual(services.numbering_rollback_warning(state), services.NUMBERING_ROLLBACK_WARNING)

    def test_zero_valued_sequence_is_not_numbering(self):
        Sequence.objects.create(company=self.company, doc_type="sales_invoice", value=0)
        state = services.numbering_rollback_state()
        self.assertEqual(state["sequences"], 0)
        self.assertIsNone(services.numbering_rollback_warning(state))


@override_settings(
    BACKUP_ENCRYPTION_KEY=KEY_A,
    BACKUP_ENCRYPTION_KEY_PREVIOUS="",
    FIELD_ENCRYPTION_KEY=FIELD_KEY,
    FIELD_ENCRYPTION_KEY_SOURCE="env",
)
class NumberingWarningReachesTheRestoreResultTests(TransactionTestCase):
    """الحلقة كاملة: استعادة حقيقية على قاعدة فيها ترقيم ⇒ التحذير في الرد.

    اختبارات الشرط أعلاه تثبت «متى يُقال التحذير»؛ وهذا يثبت أنه **يوصل**:
    `_perform_restore_plain` هو من يضيفه إلى `warnings` التي يراها المستخدم.
    بلا هذا التست، يمكن أن يُحسب الشرط صحيحًا ولا يُضاف النص أبدًا — وهو
    بالظبط العيب الذي دفع لهذا الإصلاح (تحذير يُحسب ولا يُعرض).
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        # ترقيم فعلي قبل النسخة: مستندات صدرت، فعدّادها موجب.
        Sequence.objects.create(company=self.company, doc_type="sales_invoice", value=41)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.media = _media_tree(self.dir / "media")
        self.license = _license_file(self.dir)
        self.backups = self.dir / "backups"
        self.backups.mkdir()
        o = override_settings(
            MEDIA_ROOT=str(self.media),
            LICENSE_FILE=str(self.license),
            BACKUP_DIR=str(self.backups),
        )
        o.enable()
        self.addCleanup(o.disable)
        self.path = self.backups / "erp-v3-auto-backup-c1-20261219_000000_000000-abcdef01.dump"
        self.addCleanup(_drop_scratch)

    def test_restore_of_numbered_database_returns_the_numbering_warning(self):
        services.write_encrypted_backup(self.path)
        swapped = {}

        def fake_swap(target, tmp_db, prev_db):
            swapped.update(target=target, tmp_db=tmp_db, prev_db=prev_db)

        with patch.object(services, "_swap_databases", side_effect=fake_swap):
            result = services.perform_restore(self.path, actor=self.user)
        self.addCleanup(services._drop_database_quiet, swapped["tmp_db"])

        self.assertGreater(result["numbering"]["sequences"], 0)
        self.assertEqual(result["numbering"]["highest"], 41)
        self.assertIn(services.NUMBERING_ROLLBACK_WARNING, result["warnings"])
