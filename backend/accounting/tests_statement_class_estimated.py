"""تصنيف القوائم: القاعدة الموسّعة وعلامة «تصنيف تقديري — أكّده».

عيب 2026-12-20: التصنيف كان بالكود (1400/1410) وبكلمة «قرض» فقط، فأي أصل
طويل الأجل خارج 1400/1410 كان متداولًا، وأي تمويل خليجي (مرابحة، إجارة
منتهية بالتمليك، صكوك، تسهيلات، تمويل) كان خصمًا متداولًا — فتقلب نسبة
التداول. والتصنيف المستنتج من الاسم كان يُعرض كأنه حقيقة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.tests import make_company, seed_default_chart


class StatementClassEstimatedTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        seed_default_chart(self.company)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _account(self, code, name, kind):
        """حساب للاختبار بكود قد يكون موجودًا في الدليل المبدئي.

        الشجرة المبدئية بتتغير (حسابات تُضاف كل دفعة)، فالتست ما يفترضش
        إن كودًا معيّن فاضي: يمسح الموجود بالكود ده جوّا المعاملة ثم ينشئ
        حسابًا جديدًا — فمسار الاشتقاق عند الإنشاء يتحقق دايمًا.
        """
        ChartOfAccount.objects.filter(company=self.company, code=code).delete()
        return ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name, kind=kind)

    def _estimated_ids(self):
        res = self.client.get(f"/api/accounting/accounts/?company={self.company.pk}&estimated=1")
        self.assertEqual(res.status_code, 200, res.content[:300])
        return {row["id"] for row in res.json()}

    def test_murabaha_long_term_is_flagged_not_moved(self):
        """«مرابحة طويلة الأجل»: قاعدة اسم ⇒ علامة تقدير، والتصنيف القديم يبقى.

        القاطع هو الكود وحده؛ أي قاعدة اسم لا تحرّك تصنيفًا، فترقية شركة
        لا تغيّر نسبة تداولها بلا علمها.
        """
        account = self._account("2551", "مرابحة طويلة الأجل", "liability")
        self.assertEqual(account.statement_class, "CURRENT_LIABILITY")
        self.assertTrue(account.statement_class_estimated)
        self.assertIn(account.pk, self._estimated_ids())

    def test_financing_name_is_estimated_and_listed(self):
        """«تمويل» وحدها: تصنيف تقديري معلّم — والرقم لا يتحرك من الترقية.

        التصنيف يبقى كما كانت القاعدة القديمة تحسبه (متداول)، والعلامة
        وحدها هي الجديدة، فيظهر الحساب في القائمة اللي تحتاج تأكيدًا.
        """
        account = self._account("2552", "تمويل موردين", "liability")
        self.assertEqual(account.statement_class, "CURRENT_LIABILITY")
        self.assertTrue(account.statement_class_estimated)
        self.assertIn(account.pk, self._estimated_ids())

    def test_manual_classification_clears_estimated_flag(self):
        """اختيار المستخدم للتصنيف يمسح العلامة ويخرجه من قائمة التقديري."""
        account = self._account("2553", "تسهيلات بنكية", "liability")
        self.assertTrue(account.statement_class_estimated)
        res = self.client.patch(
            f"/api/accounting/accounts/{account.pk}/?company={self.company.pk}",
            {"statement_class": "CURRENT_LIABILITY"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content[:300])
        account.refresh_from_db()
        self.assertEqual(account.statement_class, "CURRENT_LIABILITY")
        self.assertFalse(account.statement_class_estimated)
        self.assertNotIn(account.pk, self._estimated_ids())

    def test_long_term_asset_name_is_estimated_not_moved(self):
        """اسم الأصل يقول «طويلة الأجل»: يُعلَّم تقديريًا، والرقم لا يتحرك.

        القاعدة الاسمية للأصول تقديرية كذلك — لو حرّكت التصنيف في الترقية
        لتغيّرت نسبة التداول بلا تنبيه ولا تأكيد.
        """
        account = self._account("1157", "تأمينات مدفوعة طويلة الأجل", "asset")
        self.assertEqual(account.statement_class, "CURRENT_ASSET")
        self.assertTrue(account.statement_class_estimated)
        self.assertIn(account.pk, self._estimated_ids())

    def test_asset_under_1400_is_non_current_definitively(self):
        """قاعدة الكود قاطعة: شجرة 1400/1410 غير متداولة بلا علامة تقدير."""
        parent = ChartOfAccount.objects.get(company=self.company, code="1400")
        child = ChartOfAccount(company=self.company, code="1409", name_ar="أثاث ومفروشات", kind="asset", parent=parent)
        child.save()
        # الحساب الفرعي يأخذ حكم شجرته: تحت 1400 ⇒ غير متداول قاطع.
        self.assertEqual(child.statement_class, "NON_CURRENT_ASSET")
        self.assertFalse(child.statement_class_estimated)


class MigrationKeepsNumbersTests(TestCase):
    """الحاكم: ترقية شركة عندها «تمويل بنكي» لا تحرّك رقمًا في ميزانيتها.

    التصنيف التقديري يُعلَّم فقط؛ والتنبيه يظهر في الميزانية نفسها حتى
    يعرف المستخدم أن فيه تصنيفًا ينتظر تأكيده.
    """

    def setUp(self):
        import datetime
        from decimal import Decimal

        from accounting.services import post_journal, seed_default_chart
        from core.models import Period
        from retail.tests import make_company

        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_to = period.end_date
        account, _ = ChartOfAccount.objects.get_or_create(
            company=self.company, code="2400", defaults={"name_ar": "تمويل بنكي", "kind": "liability"}
        )
        account.name_ar = "تمويل بنكي"
        account.kind = "liability"
        account.statement_class = "CURRENT_LIABILITY"  # تصنيف هجرة 0026
        account.statement_class_estimated = False
        account.save()
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(period.start_date.year, 1, 2),
            description="تمويل بنكي",
            lines=[
                {"account": "1000", "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": "2400", "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            source_type="opening_entry",
            source_id="FIN-2400",
        )

    def test_migration_flags_without_moving_a_number(self):
        import importlib

        from django.apps import apps as django_apps

        from reports.services import balance_sheet

        migration = importlib.import_module(
            "accounting.migrations.0027_chartofaccount_statement_class_estimated"
        )
        before = balance_sheet(self.company, self.date_to)
        migration.reclassify(django_apps, None)
        after = balance_sheet(self.company, self.date_to)

        self.assertEqual(before["liabilities"], after["liabilities"])
        self.assertEqual(before["statement_split"], after["statement_split"])
        account = ChartOfAccount.objects.get(company=self.company, code="2400")
        self.assertEqual(account.statement_class, "CURRENT_LIABILITY")
        self.assertTrue(account.statement_class_estimated)
        codes = [row["code"] for row in after["estimated_class_accounts"]]
        self.assertIn("2400", codes)
        self.assertEqual(after["estimated_class_count"], len(codes))
        names = {row["code"]: row["name_ar"] for row in after["estimated_class_accounts"]}
        self.assertEqual(names["2400"], "تمويل بنكي")

    def test_migration_flags_liability_term_name_without_moving_it(self):
        """خصم اسمه «التزامات طويلة الأجل» (0026 صنّفته متداولًا): يبقى متداولًا."""
        import importlib

        from django.apps import apps as django_apps

        from reports.services import balance_sheet

        migration = importlib.import_module(
            "accounting.migrations.0027_chartofaccount_statement_class_estimated"
        )
        liability = ChartOfAccount.objects.create(
            company=self.company, code="2556", name_ar="التزامات طويلة الأجل", kind="liability"
        )
        # ناتج قاعدة 0026 لهذا الاسم: متداول (الاسم بلا «قرض»).
        ChartOfAccount.objects.filter(pk=liability.pk).update(
            statement_class="CURRENT_LIABILITY", statement_class_estimated=False
        )
        before = balance_sheet(self.company, self.date_to)
        migration.reclassify(django_apps, None)
        after = balance_sheet(self.company, self.date_to)
        liability.refresh_from_db()
        self.assertEqual(liability.statement_class, "CURRENT_LIABILITY")
        self.assertTrue(liability.statement_class_estimated)
        self.assertEqual(before["statement_split"], after["statement_split"])
        self.assertIn("2556", [row["code"] for row in after["estimated_class_accounts"]])

    def test_migration_keeps_a_manual_classification(self):
        """حساب صنّفه المستخدم بنفسه قبل الهجرة لا يُمسّ."""
        import importlib

        from django.apps import apps as django_apps

        migration = importlib.import_module(
            "accounting.migrations.0027_chartofaccount_statement_class_estimated"
        )
        manual = ChartOfAccount.objects.create(
            company=self.company, code="2555", name_ar="مرابحة موردين", kind="liability"
        )
        # تصنيف اختاره المستخدم يخالف ناتج قاعدة 0026 (متداول) ⇒ يُترك كما هو.
        ChartOfAccount.objects.filter(pk=manual.pk).update(
            statement_class="NON_CURRENT_LIABILITY", statement_class_estimated=False
        )
        migration.reclassify(django_apps, None)
        manual.refresh_from_db()
        self.assertEqual(manual.statement_class, "NON_CURRENT_LIABILITY")
        self.assertFalse(manual.statement_class_estimated)

    def test_migration_flags_asset_name_without_moving_it(self):
        """أصل اسمه «أصول غير متداولة»: يبقى متداولًا ويُعلَّم فقط."""
        import importlib

        from django.apps import apps as django_apps

        from reports.services import balance_sheet

        migration = importlib.import_module(
            "accounting.migrations.0027_chartofaccount_statement_class_estimated"
        )
        asset = ChartOfAccount.objects.create(
            company=self.company, code="1158", name_ar="أصول غير متداولة — حصة", kind="asset"
        )
        ChartOfAccount.objects.filter(pk=asset.pk).update(
            statement_class="CURRENT_ASSET", statement_class_estimated=False
        )
        before = balance_sheet(self.company, self.date_to)
        migration.reclassify(django_apps, None)
        after = balance_sheet(self.company, self.date_to)
        asset.refresh_from_db()
        self.assertEqual(asset.statement_class, "CURRENT_ASSET")
        self.assertTrue(asset.statement_class_estimated)
        self.assertEqual(before["statement_split"], after["statement_split"])
        self.assertIn("1158", [row["code"] for row in after["estimated_class_accounts"]])
