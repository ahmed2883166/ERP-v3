"""استرجاع متزامن لنفس حزمة الشركة: قفل على البصمة، لا فحص في بايثون وحده.

`_reject_repeat` بيفحص وجود سجل استرجاع سابق **قبل** المعاملة، ومفيش قيد
فريد على `fingerprint` (و`--allow-repeat` استرجاع مشروع لنفس الملف، فالقيد
الفريد كان هيرفضه). طلبان متزامنان لنفس الحزمة كانا يعدّان الفحص معًا،
وكل واحد ينشئ شركة وبيانات — تكرار كامل بلا أي خطأ.

الإصلاح: قفل استشاري حاجز على بصمة الحزمة (قاعدة الصيانة) حوالين الفحص
والاسترجاع: الثاني **ينتظر**، ثم يلاقي سجل الأول فيرفض برسالة التكرار.

التست تزامن حقيقي: خيطان على نفس الحزمة، والأول متمسّك بالقفل ثانية ونصف
قبل ما يخلص — فالثاني لازم يكون **مستني** لا داخل الفحص القديم.
"""

import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

from django.db import connections
from django.test import TransactionTestCase

from backup.company_export import export_company
from backup.company_restore import CompanyBackupError, restore_company
from core.models import Company
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


class ConcurrentSamePackageTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        manifest = export_company(self.company, Path(self._tmp.name) / "pkg.zip", password=PASSWORD)
        self.packaged = Path(self._tmp.name) / manifest["container"]["file"]
        self.before = Company.objects.count()

    def _run(self, results, key, delay=0.0, **kwargs):
        if delay:
            time.sleep(delay)
        try:
            report = restore_company(self.packaged, password=PASSWORD, target="new", **kwargs)
            results[key] = {"ok": True, "company_id": report["company_id"]}
        except CompanyBackupError as exc:
            results[key] = {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 — يُعرض في التست كفشل واضح
            results[key] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            connections.close_all()

    def test_second_parallel_restore_waits_then_is_refused(self):
        results = {}
        slow_create = mock.patch(
            "backup.company_restore._create_company",
            side_effect=lambda *a, **k: (time.sleep(1.5), _real_create(*a, **k))[1],
        )
        import backup.company_restore as module

        _real_create = module._create_company
        with slow_create:
            first = threading.Thread(target=self._run, args=(results, "first"))
            second = threading.Thread(target=self._run, args=(results, "second", 0.3))
            started = time.monotonic()
            first.start()
            second.start()
            first.join(60)
            second.join(60)
            elapsed = time.monotonic() - started

        self.assertFalse(first.is_alive(), "الخيط الأول لم ينته")
        self.assertFalse(second.is_alive(), "الخيط الثاني لم ينته")
        self.assertTrue(results["first"]["ok"], results["first"])
        self.assertFalse(results["second"]["ok"], "الاسترجاع الثاني نجح — بيانات مكررة")
        self.assertIn("استُعيدت على هذا التنصيب من قبل", results["second"]["error"])
        self.assertEqual(
            Company.objects.count(),
            self.before + 1,
            "طلب متزامن أنشأ شركة إضافية من نفس الحزمة",
        )
        self.assertGreaterEqual(elapsed, 1.5, "الثاني لم ينتظر القفل — عدّى من الفحص القديم")

    def test_allow_repeat_still_works_under_the_lock(self):
        results = {}
        first = threading.Thread(target=self._run, args=(results, "first"))
        first.start()
        first.join(60)
        self.assertTrue(results["first"]["ok"], results["first"])
        report = restore_company(self.packaged, password=PASSWORD, target="new", allow_repeat=True)
        self.assertIsNotNone(Company.objects.filter(pk=report["company_id"]).first())
