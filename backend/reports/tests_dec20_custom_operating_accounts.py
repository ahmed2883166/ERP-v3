"""حسابات تشغيلية مخصصة بلا أب في التدفقات غير المباشرة (بند ١٢، ٢٠ ديسمبر ٢٠٢٦).

العيب: مجموعات رأس المال العامل كانت قوائم جذور ثابتة، فحساب تشغيلي مخصص
بلا أب (مقدمة إيجار 1350: دفع 12,000 ثم إطفاء 4,000) لا يدخل أي مجموعة،
فيسقط تغيّره في «غير مصنف» ويُعلن فرقًا وهميًا بين الطريقتين.

القاعدة الآن: أي حساب **مصنَّف** CURRENT_ASSET أو CURRENT_LIABILITY ولم
يدخل مجموعة مسمّاة يدخل «أصول وخصوم تشغيلية أخرى» — عدا النقد/البنك (تغيّره
هو موضوع القائمة) و1900 بين الفروع.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from core.models import Period
from core.services import create_fiscal_year
from accounting.services import post_journal, seed_default_chart
from reports.services import cash_flow_indirect
from retail.tests import make_company
from treasury.models import TreasuryAccount


class CustomOperatingAccountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        # سنة سابقة مفتوحة: حركة الدفع المقدّم قبل الفترة.
        create_fiscal_year(self.company, self.date_from.year - 1)
        self.prior_date = self.date_from.replace(year=self.date_from.year - 1)
        # السنة السابقة مفتوحة أيضًا لترحيل حركة الافتتاح.
        self.opening_date = self.date_from
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=ChartOfAccount.objects.get(company=self.company, code="1000"),
            current_balance=Decimal("100000"),
        )
        # تمويل الصندوق قيدًا مرحّلًا (رصيد الحقل وحده لا يكفي حارس الخزينة).
        self._journal(
            self.prior_date,
            [
                {"account": "1000", "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            "FUNDING",
            source_type="opening_entry",
        )

    def _account(self, code, name, kind, statement_class=None, parent=None):
        return ChartOfAccount.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            kind=kind,
            parent=parent,
            statement_class=statement_class,
        )

    def _journal(self, entry_date, lines, source_id, source_type="manual"):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=entry_date,
            description=source_id,
            lines=lines,
            source_type=source_type,
            source_id=source_id,
        )

    def _flow(self):
        return cash_flow_indirect(self.company, self.date_from, self.date_to)

    def _group(self, report, key):
        return next((row for row in report["working_capital"] if row["key"] == key), None)

    def test_custom_current_asset_enters_working_capital(self):
        """مقدمة إيجار مخصصة بلا أب: تغيّرها في رأس المال العامل، لا في «غير مصنف»."""
        self._account("1350", "مقدمات إيجار", "asset", statement_class="CURRENT_ASSET")
        # دفعة مقدمة 12,000 في السنة السابقة (نقد مقابل أصل تشغيلي).
        self._journal(
            self.prior_date,
            [
                {"account": "1350", "debit": Decimal("12000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("12000")},
            ],
            "ADV-PAY",
        )
        # إطفاء 4,000 في الفترة (مصروف مقابل الأصل).
        self._journal(
            self.date_to,
            [
                {"account": "6000", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "1350", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            "ADV-AMORT",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertIsNotNone(group)
        # نقص الأصل 4,000 ⇒ تدفق تشغيلي موجب 4,000 (المصروف غير النقدي).
        self.assertEqual(Decimal(group["amount"]), Decimal("4000.00"))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))
        self.assertTrue(report["reconciles"])

    def test_cash_accounts_never_enter_the_group(self):
        """النقد/البنك مستبعدان: تغيّرهما هو موضوع القائمة، وإدخالهما يضاعفه."""
        self._account("1350", "مقدمات إيجار", "asset", statement_class="CURRENT_ASSET")
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            "CASH-OUT",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        # لا يوجد إلا حساب 1350 بلا حركة: المجموعة تظهر بصفر أو لا تظهر،
        # والمهم ألا يدخل 1000 فيها بأي حال.
        self.assertTrue(group is None or Decimal(group["amount"]) == Decimal("0.00"))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))

    def test_bank_code_without_treasury_account_is_excluded(self):
        """1010/1020 في CASH_CODES بلا TreasuryAccount: نقدية لا رأس مال عامل.

        الثقب السابق: المجموعة كانت تبني أكواد النقد من حسابات الخزينة وحدها،
        فحساب بنك 1020 مصنَّف CURRENT_ASSET وغير مربوط بخزينة كان يدخل
        «تشغيلية أخرى» ويُحسب مرتين (رأس مال عامل + نقدية).
        """
        self._account("1020", "البنك التجاري", "asset", statement_class="CURRENT_ASSET")
        self._journal(
            self.date_to,
            [
                {"account": "1020", "debit": Decimal("7000"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("7000")},
            ],
            "BANK-IN",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertTrue(group is None or Decimal(group["amount"]) == Decimal("0.00"))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))

    def test_interbranch_account_is_excluded(self):
        self._account("1900", "جارٍ بين الفروع", "asset", statement_class="CURRENT_ASSET")
        self._journal(
            self.date_to,
            [
                {"account": "1900", "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            "INTERBRANCH",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertTrue(group is None or Decimal(group["amount"]) == Decimal("0.00"))

    def test_derived_current_class_is_enough(self):
        """حساب أُنشئ بلا تصنيف صريح: النموذج يشتق CURRENT_ASSET فيدخل المجموعة."""
        account = self._account("1360", "مصروف مدفوع مقدمًا", "asset")
        self.assertEqual(account.statement_class, "CURRENT_ASSET")
        self._journal(
            self.date_to,
            [
                {"account": "1360", "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            "DERIVED",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertIsNotNone(group)
        # زيادة أصل تشغيلي 2,000 ⇒ استخدام نقدي سالب.
        self.assertEqual(Decimal(group["amount"]), Decimal("-2000.00"))

    def test_non_current_account_is_not_working_capital(self):
        self._account("1450", "أصل غير متداول مخصص", "asset", statement_class="NON_CURRENT_ASSET")
        self._journal(
            self.date_to,
            [
                {"account": "1450", "debit": Decimal("9000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("9000")},
            ],
            "NON-CURRENT",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertTrue(group is None or Decimal(group["amount"]) == Decimal("0.00"))

    def test_custom_current_liability_enters_as_a_positive_source(self):
        self._account("2250", "أجور مستحقة مخصصة", "liability", statement_class="CURRENT_LIABILITY")
        self._journal(
            self.date_to,
            [
                {"account": "6000", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": "2250", "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            "WAGES",
        )
        report = self._flow()
        group = self._group(report, "other_operating")
        self.assertIsNotNone(group)
        # زيادة التزام تشغيلي 1,500 ⇒ مصدر نقدي موجب.
        self.assertEqual(Decimal(group["amount"]), Decimal("1500.00"))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))
