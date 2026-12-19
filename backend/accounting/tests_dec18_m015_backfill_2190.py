import importlib

from django.test import TestCase
from django.apps import apps

from accounting.models import ChartOfAccount
from core.services import create_company_with_setup


class BackfillReceiptAccount2190Tests(TestCase):
    def test_backfill_creates_missing_account_for_old_company(self):
        c = create_company_with_setup(name="شركة قديمة بلا 2190", currency_code="EGP", country="EG")
        ChartOfAccount.objects.filter(company=c, code="2190").delete()
        self.assertFalse(ChartOfAccount.objects.filter(company=c, code="2190").exists())
        mig = importlib.import_module("accounting.migrations.0025_backfill_unclassified_receipt_account_2190")
        mig.backfill(apps, None)
        acc = ChartOfAccount.objects.get(company=c, code="2190")
        self.assertEqual(acc.name_ar, "قبض غير مصنّف — التزام")
        self.assertEqual(acc.kind, "liability")
